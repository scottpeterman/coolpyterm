"""Main window: tabs of CRT terminals, session menu, themes, effects."""
from __future__ import annotations

import sys

from PySide6.QtCore import QByteArray, QEvent, Qt
from PySide6.QtGui import QAction, QActionGroup, QFont, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QFontDialog, QMainWindow, QMessageBox, QTabWidget,
)

from . import __version__
from .config import THEMES, Session, Settings, load_sessions, save_sessions
from .crt import CRTTerminal, set_default_gl_format
from .dialogs import EffectsDialog, SessionEditor, SessionManager

MOD = "Ctrl+Shift"   # Qt maps Ctrl to Cmd on macOS automatically


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = Settings.load()
        self.sessions = load_sessions()
        self.setWindowTitle("CoolPyTerm")
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self._focus_current)
        self.setCentralWidget(self.tabs)
        self.setContentsMargins(0, 0, 0, 0)
        self.tabs.setContentsMargins(0, 0, 0, 0)
        self._chrome_before_fs = True
        self._in_fs = False
        self.setStyleSheet("QMainWindow { background: #000; } QTabWidget::pane { border: 0; }")
        self._build_menus()
        if self.settings.window_geometry:
            self.restoreGeometry(QByteArray.fromBase64(self.settings.window_geometry.encode()))
        else:
            self.resize(1100, 760)

    # ---------------------------------------------------------------- menus
    def _act(self, menu, text, slot, shortcut=None, checkable=False):
        a = QAction(text, self)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
            a.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        a.setCheckable(checkable)
        a.triggered.connect(slot)
        menu.addAction(a)
        # Also attach to the window: actions that live only in a hidden menu bar
        # lose their shortcuts on Linux, which made "hide menu" a one-way trip.
        self.addAction(a)
        return a

    def _build_menus(self):
        mb = self.menuBar()
        m = mb.addMenu("&Session")
        self._act(m, "New Local Shell", self.new_local, f"{MOD}+T")
        self._act(m, "Quick Connect…", self.quick_connect, f"{MOD}+N")
        self._act(m, "Session Manager…", self.manage_sessions, f"{MOD}+O")
        self.saved_menu = m.addMenu("Saved Sessions")
        self.saved_menu.aboutToShow.connect(self._fill_saved_menu)
        m.addSeparator()
        self._act(m, "Save Current Tab as Session…", self.save_current)
        self._act(m, "Duplicate Tab", self.duplicate_tab, f"{MOD}+D")
        self._act(m, "Close Tab", lambda: self.close_tab(self.tabs.currentIndex()), f"{MOD}+W")
        m.addSeparator()
        self._act(m, "Quit", self.close, "Ctrl+Q")

        e = mb.addMenu("&Edit")
        self._act(e, "Copy", lambda: self._cur() and self._cur().copy_selection())
        self._act(e, "Paste", lambda: self._cur() and self._cur().paste())

        v = mb.addMenu("&View")
        tm = v.addMenu("Theme")
        grp = QActionGroup(self)
        self._theme_actions = {}
        for i, (key, t) in enumerate(THEMES.items(), start=1):
            a = self._act(tm, t["label"], lambda _=False, k=key: self.set_theme(k),
                          f"{MOD}+{i}", checkable=True)
            a.setChecked(key == self.settings.theme)
            grp.addAction(a)
            self._theme_actions[key] = a
        self.fx_action = self._act(v, "CRT Effects Enabled", self.toggle_fx, f"{MOD}+E", checkable=True)
        self.fx_action.setChecked(self.settings.effects_enabled)
        self._act(v, "CRT Effects…", self.edit_effects)
        v.addSeparator()
        self._act(v, "Font…", self.choose_font)
        self._act(v, "Bigger Font", lambda: self.font_step(1), f"{MOD}+=")
        self._act(v, "Smaller Font", lambda: self.font_step(-1), f"{MOD}+-")
        v.addSeparator()
        self._act(v, "Hide Menu and Tabs", self.toggle_chrome, f"{MOD}+M")
        fs = self._act(v, "Full Screen", self.toggle_fullscreen, "F11")
        fs.setShortcuts([QKeySequence("F11"), QKeySequence(f"{MOD}+F")])
        self._act(v, "Next Tab", lambda: self._cycle_tab(1), "Ctrl+PgDown")
        self._act(v, "Previous Tab", lambda: self._cycle_tab(-1), "Ctrl+PgUp")

        h = mb.addMenu("&Help")
        self._act(h, "About CoolPyTerm", self.about)
        self._act(h, "About Qt", QApplication.aboutQt)

    def _fill_saved_menu(self):
        self.saved_menu.clear()
        if not self.sessions:
            a = self.saved_menu.addAction("(none)")
            a.setEnabled(False)
            return
        for s in self.sessions:
            a = self.saved_menu.addAction(s.name)
            a.setToolTip(s.describe())
            a.triggered.connect(lambda _=False, ss=s: self.open_session(ss))

    # ------------------------------------------------------------- sessions
    def _cur(self) -> CRTTerminal | None:
        w = self.tabs.currentWidget()
        return w if isinstance(w, CRTTerminal) else None

    def open_session(self, session: Session):
        term = CRTTerminal(session, self.settings)
        idx = self.tabs.addTab(term, session.name)
        self.tabs.setTabToolTip(idx, session.describe())
        term.title_changed.connect(lambda t, w=term: self._retitle(w, t))
        self.tabs.setCurrentIndex(idx)
        term.setFocus()

    def _retitle(self, term, title):
        i = self.tabs.indexOf(term)
        if i >= 0:
            label = title.strip() or term.session.name
            self.tabs.setTabText(i, label[:40])
            if term is self._cur():
                self.setWindowTitle(f"{label} — CoolPyTerm")

    def new_local(self):
        self.open_session(Session(name="local", kind="local"))

    def quick_connect(self):
        d = SessionEditor(Session(name="", kind="ssh"), self)
        d.setWindowTitle("Quick Connect")
        if d.exec():
            s = d.session
            if not s.name or s.name == "Unnamed":
                s.name = s.host or "local"
            self.open_session(s)

    def manage_sessions(self):
        d = SessionManager(self.sessions, self)
        d.exec()
        save_sessions(self.sessions)
        if d.chosen:
            self.open_session(d.chosen)

    def save_current(self):
        t = self._cur()
        if not t:
            return
        d = SessionEditor(t.session, self)
        d.setWindowTitle("Save Session")
        if d.exec():
            for i, s in enumerate(self.sessions):
                if s.id == d.session.id:
                    self.sessions[i] = d.session
                    break
            else:
                self.sessions.append(d.session)
            save_sessions(self.sessions)

    def duplicate_tab(self):
        t = self._cur()
        if t:
            self.open_session(t.session)

    def close_tab(self, idx: int):
        w = self.tabs.widget(idx)
        if w is None:
            return
        if isinstance(w, CRTTerminal):
            w.close_session()
        self.tabs.removeTab(idx)
        w.deleteLater()
        if self.tabs.count() == 0:
            self.close()

    def _focus_current(self, _):
        t = self._cur()
        if t:
            t.setFocus()
            self.setWindowTitle(f"{self.tabs.tabText(self.tabs.currentIndex())} — CoolPyTerm")

    # ----------------------------------------------------------- appearance
    def _all_terms(self):
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            if isinstance(w, CRTTerminal):
                yield w

    def _reapply(self):
        for t in self._all_terms():
            t.apply_appearance()
        self.settings.save()

    def set_theme(self, key: str):
        self.settings.theme = key
        self._reapply()

    def toggle_fx(self):
        self.settings.effects_enabled = self.fx_action.isChecked()
        self._reapply()

    def edit_effects(self):
        d = EffectsDialog(self.settings, self)
        d.changed.connect(self._reapply)
        d.exec()
        self._reapply()

    def choose_font(self):
        cur = QFont(self.settings.font_family) if self.settings.font_family else QFont("monospace")
        cur.setPixelSize(self.settings.font_px)
        ok, font = QFontDialog.getFont(cur, self, "Terminal Font",
                                       QFontDialog.FontDialogOption.MonospacedFonts)
        # PySide6 returns (ok, font) in 6.x
        if isinstance(ok, QFont):
            ok, font = font, ok
        if ok:
            self.settings.font_family = font.family()
            px = font.pixelSize() if font.pixelSize() > 0 else round(font.pointSizeF() * 96 / 72)
            self.settings.font_px = max(8, px)
            self._reapply()

    def font_step(self, d: int):
        self.settings.font_px = max(8, min(72, self.settings.font_px + d * 2))
        self._reapply()

    def _cycle_tab(self, d: int):
        n = self.tabs.count()
        if n > 1:
            self.tabs.setCurrentIndex((self.tabs.currentIndex() + d) % n)

    def _set_chrome(self, vis: bool):
        self.menuBar().setVisible(vis)
        self.tabs.tabBar().setVisible(vis)

    def toggle_chrome(self):
        self._set_chrome(not self.menuBar().isVisible())

    def toggle_fullscreen(self):
        """True full screen: no window frame, menu bar or tab bar.
        Chrome is handled in changeEvent, so WM-driven full screen (ChromeOS
        full-screen key, macOS green button, GNOME/KDE shortcuts) behaves the same."""
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.WindowStateChange:
            fs = bool(self.windowState() & Qt.WindowState.WindowFullScreen)
            if fs and not self._in_fs:
                self._in_fs = True
                self._chrome_before_fs = self.menuBar().isVisible()
                self._set_chrome(False)
            elif not fs and self._in_fs:
                self._in_fs = False
                self._set_chrome(self._chrome_before_fs)
            t = self._cur()
            if t:
                t.setFocus()

    def about(self):
        QMessageBox.about(self, "About CoolPyTerm",
                          f"<b>CoolPyTerm {__version__}</b><br>"
                          "Retro CRT terminal with SSH and local shells.<br>"
                          "<a href=\"https://github.com/scottpeterman/coolpyterm\">github.com/scottpeterman/coolpyterm</a><br>"
                          "PySide6 · pyte · paramiko · OpenGL 3.3")

    # ---------------------------------------------------------------- close
    def closeEvent(self, e):
        for t in list(self._all_terms()):
            t.close_session()
        self.settings.window_geometry = bytes(self.saveGeometry().toBase64()).decode()
        self.settings.save()
        save_sessions(self.sessions)
        super().closeEvent(e)


def main(argv=None) -> int:
    argv = sys.argv if argv is None else argv
    set_default_gl_format()
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(argv)
    app.setApplicationName("CoolPyTerm")
    app.setOrganizationName("coolpyterm")
    w = MainWindow()
    w.show()
    # CLI: coolpyterm [session-name | user@host[:port]]
    target = argv[1] if len(argv) > 1 else ""
    if target:
        match = next((s for s in w.sessions if s.name == target), None)
        if match is None:
            user, _, hostport = target.rpartition("@")
            host, _, port = hostport.partition(":")
            match = Session(name=host, kind="ssh", host=host, username=user,
                            port=int(port) if port.isdigit() else 22)
        w.open_session(match)
    else:
        w.new_local()
    return app.exec()
