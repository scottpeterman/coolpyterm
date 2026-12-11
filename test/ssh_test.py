import os, sys
os.environ["XDG_CONFIG_HOME"] = "/tmp/phcfg"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from coolpyterm.crt import set_default_gl_format
from coolpyterm.app import MainWindow
from coolpyterm.config import Session
set_default_gl_format()
app = QApplication([])
w = MainWindow(); w.resize(1000, 640); w.show()
w.open_session(Session(name="lo", kind="ssh", host="127.0.0.1", port=2222, username="root"))
t = w._cur()
def shot(n):
    t.grabFramebuffer().save(f"/tmp/{n}.png"); print("\n".join(l.rstrip() for l in t.screen.display if l.strip()), flush=True)
QTimer.singleShot(2500, lambda: t._send(b"echo SSH_OK $COLUMNS x $LINES; stty size; w.set_theme\r"))
QTimer.singleShot(2600, lambda: w.set_theme("green"))
QTimer.singleShot(3000, lambda: w.resize(800, 500))
QTimer.singleShot(3800, lambda: t._send(b"stty size\r"))
QTimer.singleShot(4600, lambda: shot("ssh"))
QTimer.singleShot(4800, app.quit)
app.exec()
