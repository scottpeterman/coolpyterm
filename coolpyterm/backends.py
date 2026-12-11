"""Terminal backends: SSH (paramiko), POSIX pty, Windows ConPTY (pywinpty).

Every backend is a QObject emitting:
    data(bytes)      output from the remote/process
    closed(str)      session ended, with a reason
    status(str)      informational text to show in-terminal
    auth_failed()    SSH only: key auth failed, a password is needed
"""
from __future__ import annotations

import os
import shlex
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from .config import Session, default_shell


class Backend(QObject):
    data = Signal(bytes)
    closed = Signal(str)
    status = Signal(str)
    auth_failed = Signal()

    def start(self, cols: int, rows: int) -> None: ...
    def write(self, data: bytes) -> None: ...
    def resize(self, cols: int, rows: int) -> None: ...
    def close(self) -> None: ...


# --------------------------------------------------------------------------
# SSH
# --------------------------------------------------------------------------

class _LoggingPolicy:
    """Accept unknown host keys, add them to our own known_hosts, report fingerprint."""

    def __init__(self, backend: "SSHBackend", known_hosts: Path):
        self.backend = backend
        self.known_hosts = known_hosts

    def missing_host_key(self, client, hostname, key):
        import paramiko
        fp = key.fingerprint if hasattr(key, "fingerprint") else key.get_fingerprint().hex()
        self.backend.status.emit(f"New host key for {hostname}: {key.get_name()} {fp} (saved)")
        client.get_host_keys().add(hostname, key.get_name(), key)
        try:
            hk = paramiko.HostKeys()
            if self.known_hosts.exists():
                hk.load(str(self.known_hosts))
            hk.add(hostname, key.get_name(), key)
            hk.save(str(self.known_hosts))
        except Exception as e:  # noqa: BLE001
            self.backend.status.emit(f"Could not save host key: {e}")


class SSHBackend(Backend):
    def __init__(self, session: Session, password: str | None = None):
        super().__init__()
        self.session = session
        self.password = password
        self.client = None
        self.chan = None
        self._stop = threading.Event()
        self._size = (80, 24)

    def start(self, cols: int, rows: int) -> None:
        self._size = (cols, rows)
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        import paramiko
        from .config import config_dir

        s = self.session
        known = config_dir() / "known_hosts"
        client = paramiko.SSHClient()
        try:
            client.load_system_host_keys()
        except Exception:  # noqa: BLE001
            pass
        if known.exists():
            try:
                client.load_host_keys(str(known))
            except Exception:  # noqa: BLE001
                pass
        client.set_missing_host_key_policy(_LoggingPolicy(self, known))

        kwargs = dict(
            hostname=s.host, port=int(s.port or 22), username=s.username or None,
            allow_agent=False, timeout=15, banner_timeout=20, auth_timeout=20,
        )
        if self.password is not None:
            kwargs.update(password=self.password, look_for_keys=False)
        elif s.key_file:
            kwargs.update(key_filename=os.path.expanduser(s.key_file), look_for_keys=False)
        else:
            kwargs.update(look_for_keys=True)

        self.status.emit(f"Connecting to {s.describe()} ...")
        try:
            client.connect(**kwargs)
        except paramiko.AuthenticationException:
            client.close()
            if self.password is None:
                self.auth_failed.emit()
                return
            self.closed.emit("Authentication failed")
            return
        except Exception as e:  # noqa: BLE001
            client.close()
            self.closed.emit(f"Connection failed: {e}")
            return

        self.client = client
        transport = client.get_transport()
        transport.set_keepalive(30)
        try:
            chan = transport.open_session()
            cols, rows = self._size
            chan.get_pty(term=s.term or "xterm-256color", width=cols, height=rows)
            if s.command:
                chan.exec_command(s.command)
            else:
                chan.invoke_shell()
        except Exception as e:  # noqa: BLE001
            self.closed.emit(f"Channel failed: {e}")
            client.close()
            return
        self.chan = chan
        self.status.emit("")

        while not self._stop.is_set():
            try:
                buf = chan.recv(65536)
            except Exception as e:  # noqa: BLE001
                self.closed.emit(f"Read error: {e}")
                break
            if not buf:
                code = chan.recv_exit_status() if chan.exit_status_ready() else None
                self.closed.emit("Connection closed" + (f" (exit {code})" if code is not None else ""))
                break
            self.data.emit(bytes(buf))
        self._cleanup()

    def write(self, data: bytes) -> None:
        if self.chan is not None and not self.chan.closed:
            try:
                self.chan.sendall(data)
            except Exception:  # noqa: BLE001
                pass

    def resize(self, cols: int, rows: int) -> None:
        self._size = (cols, rows)
        if self.chan is not None and not self.chan.closed:
            try:
                self.chan.resize_pty(width=cols, height=rows)
            except Exception:  # noqa: BLE001
                pass

    def _cleanup(self) -> None:
        try:
            if self.chan is not None:
                self.chan.close()
            if self.client is not None:
                self.client.close()
        except Exception:  # noqa: BLE001
            pass

    def close(self) -> None:
        self._stop.set()
        self._cleanup()


# --------------------------------------------------------------------------
# POSIX pty
# --------------------------------------------------------------------------

class PosixPtyBackend(Backend):
    def __init__(self, session: Session):
        super().__init__()
        self.session = session
        self.pid = None
        self.fd = None
        self._stop = threading.Event()

    def start(self, cols: int, rows: int) -> None:
        import pty

        argv = shlex.split(self.session.command) if self.session.command else [default_shell()]
        env = dict(os.environ)
        env["TERM"] = self.session.term or "xterm-256color"
        env["COLORTERM"] = "truecolor"
        env.pop("TERM_PROGRAM", None)
        env["COLUMNS"], env["LINES"] = str(cols), str(rows)

        pid, fd = pty.fork()
        if pid == 0:  # child
            try:
                os.chdir(os.path.expanduser("~"))
                os.execvpe(argv[0], argv, env)
            except Exception as e:  # noqa: BLE001
                os.write(2, f"exec failed: {e}\n".encode())
            os._exit(127)
        self.pid, self.fd = pid, fd
        self.resize(cols, rows)
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self) -> None:
        while not self._stop.is_set():
            try:
                buf = os.read(self.fd, 65536)
            except OSError:
                buf = b""
            if not buf:
                break
            self.data.emit(buf)
        code = None
        try:
            _, st = os.waitpid(self.pid, 0)
            code = os.waitstatus_to_exitcode(st)
        except ChildProcessError:
            pass
        if not self._stop.is_set():
            self.closed.emit("Process exited" + (f" ({code})" if code is not None else ""))

    def write(self, data: bytes) -> None:
        if self.fd is None:
            return
        view = memoryview(data)
        while view:
            try:
                n = os.write(self.fd, view)
            except BlockingIOError:
                continue
            except OSError:
                return
            view = view[n:]

    def resize(self, cols: int, rows: int) -> None:
        if self.fd is None:
            return
        import fcntl
        import struct
        import termios
        try:
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        except OSError:
            pass

    def close(self) -> None:
        self._stop.set()
        if self.pid:
            import signal
            try:
                os.kill(self.pid, signal.SIGHUP)
            except ProcessLookupError:
                pass
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None


# --------------------------------------------------------------------------
# Windows ConPTY via pywinpty
# --------------------------------------------------------------------------

class WinPtyBackend(Backend):
    def __init__(self, session: Session):
        super().__init__()
        self.session = session
        self.proc = None
        self._stop = threading.Event()

    def start(self, cols: int, rows: int) -> None:
        from winpty import PtyProcess

        cmd = self.session.command or default_shell()
        env = dict(os.environ)
        env["TERM"] = self.session.term or "xterm-256color"
        try:
            self.proc = PtyProcess.spawn(cmd, dimensions=(rows, cols), env=env,
                                         cwd=os.path.expanduser("~"))
        except Exception as e:  # noqa: BLE001
            self.closed.emit(f"Spawn failed: {e}")
            return
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self) -> None:
        while not self._stop.is_set():
            try:
                buf = self.proc.read(65536)
            except EOFError:
                break
            except Exception:  # noqa: BLE001
                break
            if buf:
                self.data.emit(buf.encode("utf-8", "replace") if isinstance(buf, str) else buf)
            elif not self.proc.isalive():
                break
        if not self._stop.is_set():
            code = getattr(self.proc, "exitstatus", None)
            self.closed.emit("Process exited" + (f" ({code})" if code is not None else ""))

    def write(self, data: bytes) -> None:
        if self.proc is not None and self.proc.isalive():
            try:
                self.proc.write(data.decode("utf-8", "replace"))
            except Exception:  # noqa: BLE001
                pass

    def resize(self, cols: int, rows: int) -> None:
        if self.proc is not None and self.proc.isalive():
            try:
                self.proc.setwinsize(rows, cols)
            except Exception:  # noqa: BLE001
                pass

    def close(self) -> None:
        self._stop.set()
        if self.proc is not None:
            try:
                self.proc.terminate(force=True)
            except Exception:  # noqa: BLE001
                pass


def make_backend(session: Session, password: str | None = None) -> Backend:
    if session.kind == "ssh":
        return SSHBackend(session, password)
    if sys.platform == "win32":
        return WinPtyBackend(session)
    return PosixPtyBackend(session)
