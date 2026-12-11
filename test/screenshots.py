"""Regenerate docs/screenshots/*.png (run under xvfb-run). Needs angband + htop installed."""
import os, sys, shutil, tempfile
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
OUT = os.path.join(ROOT, "docs", "screenshots")
os.makedirs(OUT, exist_ok=True)
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from coolpyterm.crt import set_default_gl_format
from coolpyterm.app import MainWindow
from coolpyterm.config import Session, DEFAULT_EFFECTS

set_default_gl_format()
app = QApplication([])
w = MainWindow(); w.resize(1100, 720); w.show()
plan = []
def at(ms, fn): plan.append((ms, fn))
def fx(**kw):
    w.settings.effects.clear(); w.settings.effects.update(DEFAULT_EFFECTS); w.settings.effects.update(kw); w._reapply()
def snap(name): w._cur().grabFramebuffer().save(os.path.join(OUT, name + ".png")); print("saved", name, flush=True)
def send(s): w._cur()._send(s.encode())
def opn(sess): w.open_session(sess)

shutil.rmtree(os.path.expanduser("~/.angband"), ignore_errors=True)
# 1. angband title, amber, black level up
at(0, lambda: (w.set_theme("amber"), fx(brightness=60, contrast=78, bloom=40, scanlines=45),
               opn(Session(name="angband", kind="local", command="/usr/games/angband -mgcu -n")))),
at(2500, lambda: snap("amber_angband_title"))
# 2. angband town, DOS black (create a character with defaults)
t = 2600
for k in ["\r"] * 8 + ["y", "Bob\r", "\r", "y", "\r", "\r"]:
    at(t, lambda k=k: send(k)); t += 450
at(t + 600, lambda: send("\x1b"))
at(t + 900, lambda: (w.set_theme("dos_black"), fx()))
at(t + 1700, lambda: snap("dos_black_angband_town"))
# 3. DOS blue shell
t += 1900
at(t, lambda: (w.set_theme("dos_blue"), fx(), opn(Session(name="shell", kind="local", command="/bin/bash --norc"))))
at(t + 900, lambda: send("PS1='C:\\\\> '; clear; printf '\\e[1;33mCoolPyTerm\\e[0m - DOS blue\\n\\n'; ls -la /usr/share | head -16\r"))
at(t + 2200, lambda: snap("dos_blue_shell"))
# 4. green htop
t += 2400
at(t, lambda: (w.set_theme("green"), fx(brightness=30, contrast=65), opn(Session(name="htop", kind="local", command="htop -F python"))))
at(t + 2500, lambda: snap("green_htop"))
at(t + 2700, app.quit)
for ms, fn in plan: QTimer.singleShot(ms, fn)
app.exec()
