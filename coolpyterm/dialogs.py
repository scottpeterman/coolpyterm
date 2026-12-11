"""Session editor, session manager, and effects dialog."""
from __future__ import annotations

import copy

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSlider,
    QSpinBox, QVBoxLayout, QWidget,
)

from .config import DEFAULT_EFFECTS, EFFECT_LABELS, THEMES, Session, default_shell


class SessionEditor(QDialog):
    def __init__(self, session: Session | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Session")
        self.session = copy.deepcopy(session) if session else Session()

        self.name = QLineEdit(self.session.name)
        self.kind = QComboBox()
        self.kind.addItem("SSH", "ssh")
        self.kind.addItem("Local shell", "local")
        self.kind.setCurrentIndex(0 if self.session.kind == "ssh" else 1)
        self.host = QLineEdit(self.session.host)
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(int(self.session.port or 22))
        self.user = QLineEdit(self.session.username)
        self.key = QLineEdit(self.session.key_file)
        self.key.setPlaceholderText("default: ~/.ssh/id_* keys")
        browse = QPushButton("…")
        browse.setFixedWidth(32)
        browse.clicked.connect(self._browse_key)
        key_row = QWidget()
        kl = QHBoxLayout(key_row)
        kl.setContentsMargins(0, 0, 0, 0)
        kl.addWidget(self.key)
        kl.addWidget(browse)
        self.use_pw = QCheckBox("Password auth (prompted, never saved)")
        self.use_pw.setChecked(self.session.use_password)
        self.command = QLineEdit(self.session.command)
        self.term = QLineEdit(self.session.term)
        self.theme = QComboBox()
        self.theme.addItem("(global)", "")
        for k, t in THEMES.items():
            self.theme.addItem(t["label"], k)
        idx = self.theme.findData(self.session.theme)
        self.theme.setCurrentIndex(max(0, idx))

        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("Type", self.kind)
        self._ssh_rows = []
        for label, w in (("Host", self.host), ("Port", self.port), ("Username", self.user),
                         ("Key file", key_row), ("", self.use_pw)):
            form.addRow(label, w)
            self._ssh_rows.append(w)
        self.cmd_label = QLabel()
        form.addRow(self.cmd_label, self.command)
        form.addRow("TERM", self.term)
        form.addRow("Theme", self.theme)
        self._form = form

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(bb)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        self._kind_changed()
        self.resize(460, self.sizeHint().height())

    def _browse_key(self):
        from pathlib import Path
        f, _ = QFileDialog.getOpenFileName(self, "Private key", str(Path.home() / ".ssh"))
        if f:
            self.key.setText(f)

    def _kind_changed(self):
        ssh = self.kind.currentData() == "ssh"
        for w in self._ssh_rows:
            w.setVisible(ssh)
            lbl = self._form.labelForField(w)
            if lbl:
                lbl.setVisible(ssh)
        self.cmd_label.setText("Remote command" if ssh else "Shell command")
        self.command.setPlaceholderText("(interactive shell)" if ssh else default_shell())

    def _accept(self):
        s = self.session
        s.name = self.name.text().strip() or "Unnamed"
        s.kind = self.kind.currentData()
        s.host = self.host.text().strip()
        s.port = self.port.value()
        s.username = self.user.text().strip()
        s.key_file = self.key.text().strip()
        s.use_password = self.use_pw.isChecked()
        s.command = self.command.text().strip()
        s.term = self.term.text().strip() or "xterm-256color"
        s.theme = self.theme.currentData()
        if s.kind == "ssh" and not s.host:
            QMessageBox.warning(self, "Session", "Host is required for SSH sessions.")
            return
        self.accept()


class SessionManager(QDialog):
    """List of saved sessions with add/edit/duplicate/delete/connect."""

    def __init__(self, sessions: list[Session], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Sessions")
        self.sessions = sessions
        self.chosen: Session | None = None

        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda _: self._connect())
        btns = QVBoxLayout()
        for text, fn in (("Connect", self._connect), ("New…", self._new), ("Edit…", self._edit),
                         ("Duplicate", self._dup), ("Delete", self._delete),
                         ("Move up", lambda: self._move(-1)), ("Move down", lambda: self._move(1))):
            b = QPushButton(text)
            b.clicked.connect(fn)
            btns.addWidget(b)
        btns.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        btns.addWidget(close)
        lay = QHBoxLayout(self)
        lay.addWidget(self.list, 1)
        lay.addLayout(btns)
        self.resize(560, 360)
        self._refresh()

    def _refresh(self, select: int = 0):
        self.list.clear()
        for s in self.sessions:
            it = QListWidgetItem(f"{s.name}    —    {s.describe()}")
            self.list.addItem(it)
        if self.sessions:
            self.list.setCurrentRow(min(max(select, 0), len(self.sessions) - 1))

    def _cur(self) -> int:
        return self.list.currentRow()

    def _connect(self):
        i = self._cur()
        if 0 <= i < len(self.sessions):
            self.chosen = self.sessions[i]
            self.accept()

    def _new(self):
        d = SessionEditor(None, self)
        if d.exec():
            self.sessions.append(d.session)
            self._refresh(len(self.sessions) - 1)

    def _edit(self):
        i = self._cur()
        if 0 <= i < len(self.sessions):
            d = SessionEditor(self.sessions[i], self)
            if d.exec():
                self.sessions[i] = d.session
                self._refresh(i)

    def _dup(self):
        import uuid
        i = self._cur()
        if 0 <= i < len(self.sessions):
            s = copy.deepcopy(self.sessions[i])
            s.id = uuid.uuid4().hex
            s.name += " (copy)"
            self.sessions.insert(i + 1, s)
            self._refresh(i + 1)

    def _delete(self):
        i = self._cur()
        if 0 <= i < len(self.sessions):
            if QMessageBox.question(self, "Delete", f"Delete '{self.sessions[i].name}'?") == \
                    QMessageBox.StandardButton.Yes:
                del self.sessions[i]
                self._refresh(i)

    def _move(self, d: int):
        i = self._cur()
        j = i + d
        if 0 <= i < len(self.sessions) and 0 <= j < len(self.sessions):
            self.sessions[i], self.sessions[j] = self.sessions[j], self.sessions[i]
            self._refresh(j)


class EffectsDialog(QDialog):
    """Live sliders for the CRT shader parameters."""
    changed = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("CRT Effects")
        self.settings = settings
        self._orig = dict(settings.effects)
        self._sliders = {}
        form = QFormLayout()
        for key, label in EFFECT_LABELS.items():
            sl = QSlider(Qt.Orientation.Horizontal)
            sl.setRange(0, 100)
            sl.setValue(int(settings.effects.get(key, DEFAULT_EFFECTS[key])))
            val = QLabel(str(sl.value()))
            val.setFixedWidth(28)
            sl.valueChanged.connect(lambda v, k=key, lb=val: self._set(k, v, lb))
            row = QWidget()
            rl = QHBoxLayout(row)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.addWidget(sl, 1)
            rl.addWidget(val)
            form.addRow(label, row)
            self._sliders[key] = sl
        reset = QPushButton("Defaults")
        reset.clicked.connect(self._defaults)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.addButton(reset, QDialogButtonBox.ButtonRole.ResetRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self._cancel)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(bb)
        self.resize(420, self.sizeHint().height())

    def _set(self, key, v, label):
        self.settings.effects[key] = v
        label.setText(str(v))
        self.changed.emit()

    def _defaults(self):
        for k, sl in self._sliders.items():
            sl.setValue(DEFAULT_EFFECTS[k])

    def _cancel(self):
        self.settings.effects.clear()
        self.settings.effects.update(self._orig)
        self.changed.emit()
        self.reject()
