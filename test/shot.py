import os, sys
os.environ["XDG_CONFIG_HOME"] = "/tmp/phcfg"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from coolpyterm.crt import set_default_gl_format
from coolpyterm.app import MainWindow
set_default_gl_format()
app = QApplication([])
w = MainWindow(); w.resize(1000, 640); w.show(); w.new_local()
t = w._cur()
steps = []
def type_(s): t._send(s.encode())
def shot(name):
    img = t.grabFramebuffer(); img.save(f"/tmp/{name}.png"); print("saved", name, img.size(), "grid", t.screen.columns, t.screen.lines, flush=True)
seq = [
 (800, lambda: type_("export PS1='C:\\\\> '; clear; printf '\\e[1mCOOLPYTERM\\e[0m terminal\\n'; ls -la /etc | head -12; printf '\\e[31mred \\e[32mgreen \\e[34mblue \\e[33;1myellow\\e[0m \\e[7m reverse \\e[0m\\n'\r")),
 (1500, lambda: shot("amber")),
 (100, lambda: w.set_theme("green")), (600, lambda: shot("green")),
 (100, lambda: w.set_theme("dos_blue")), (600, lambda: shot("dos_blue")),
 (100, lambda: w.set_theme("dos_black")), (600, lambda: shot("dos_black")),
 (100, lambda: (w.fx_action.setChecked(False), w.toggle_fx())), (600, lambda: shot("nofx")),
 (100, lambda: (w.fx_action.setChecked(True), w.toggle_fx(), w.set_theme("amber"), type_("vi /tmp/x.txt\r"))), (1500, lambda: shot("vi")),
 (100, lambda: type_("\x1b:q!\r")), (800, lambda: shot("after_vi")),
 (100, lambda: app.quit()),
]
acc = 0
for d, fn in seq:
    acc += d; QTimer.singleShot(acc, fn)
app.exec()
