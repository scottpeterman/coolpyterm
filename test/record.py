"""Run a program in a pty at a fixed size, send scripted keys, record raw output bytes."""
import os, pty, sys, time, select, struct, fcntl, termios, json
out, cols, rows, dur = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4])
keys = json.loads(sys.argv[5]); argv = sys.argv[6:]
pid, fd = pty.fork()
if pid == 0:
    os.environ.update(TERM="xterm-256color", COLUMNS=str(cols), LINES=str(rows))
    os.execvp(argv[0], argv)
fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
buf = bytearray(); t0 = time.time(); ki = 0
while time.time() - t0 < dur:
    while ki < len(keys) and time.time() - t0 >= keys[ki][0]:
        os.write(fd, keys[ki][1].encode()); ki += 1
    r, _, _ = select.select([fd], [], [], 0.05)
    if r:
        try: buf += os.read(fd, 65536)
        except OSError: break
open(out, "wb").write(buf)
try: os.kill(pid, 9)
except Exception: pass
print(out, len(buf), "bytes")
