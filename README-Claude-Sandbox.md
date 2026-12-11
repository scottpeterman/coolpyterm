# Claude sandbox notes

- Install: `pip install --break-system-packages PySide6 PyOpenGL pyte paramiko==4.0.0 pyflakes`
- The Qt xcb plugin needs `libxcb-cursor0` (`apt-get install -y libxcb-cursor0`).
- GL runs headless under Xvfb with Mesa llvmpipe (GL 4.5 core): `xvfb-run -a -s "-screen 0 1280x800x24" python3 test/shot.py`
- Screenshots: `CRTTerminal.grabFramebuffer().save(path)` after the frame timer has run (~500 ms).
- Point `XDG_CONFIG_HOME` at a temp dir so tests don't touch real sessions.
- SSH test target: `/usr/sbin/sshd -f /dev/null -o Port=2222 -o HostKey=/tmp/sshd/hk -o PermitRootLogin=yes -o ListenAddress=127.0.0.1` (generate hk with ssh-keygen and add a key to /root/.ssh/authorized_keys)
- `pywinpty` can't be tested here, so the Windows backend is untested in the sandbox.
- Dialogs and key mapping smoke-test fine with `QT_QPA_PLATFORM=offscreen`, but GL needs Xvfb.
- Emulation diff harness (no GL): `apt-get install -y caca-utils angband tmux`, then record a program's raw output at a fixed size and replay it into both TermScreen and tmux:
  - `python3 test/record.py /tmp/ang.bin 100 30 13 '[[1,"\r"],[5.5,"y"]]' /usr/games/angband -mgcu -n`
  - `python3 test/compare.py /tmp/ang.bin 100 30`
  - The second arg list is `[[seconds, keys], ...]` sent during recording. tmux doesn't implement CHT (CSI I), so ignore diffs from that.
- Regenerate README screenshots: `apt-get install -y angband htop`, then `xvfb-run -a -s "-screen 0 1280x800x24" python3 test/screenshots.py` (writes docs/screenshots/). The README references them by raw.githubusercontent.com URL so they render on PyPI.
- Release check: `python3 -m build` then `python3 -m twine check dist/*`
