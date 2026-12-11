"""Paths, themes, effect defaults, and JSON persistence for settings and sessions."""
from __future__ import annotations

import json
import os
import sys
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path


def config_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    d = base / "coolpyterm"
    d.mkdir(parents=True, exist_ok=True)
    return d


SETTINGS_FILE = "settings.json"
SESSIONS_FILE = "sessions.json"


# --------------------------------------------------------------------------
# Themes
#
# mono=True themes: the terminal is rendered in greyscale intensity and the
# shader maps intensity onto the phosphor colour (amber/green/white).
# mono=False themes: the rendered colours pass straight through the shader.
# --------------------------------------------------------------------------

XTERM_16 = [
    (0, 0, 0), (205, 0, 0), (0, 205, 0), (205, 205, 0),
    (0, 0, 238), (205, 0, 205), (0, 205, 205), (229, 229, 229),
    (127, 127, 127), (255, 0, 0), (0, 255, 0), (255, 255, 0),
    (92, 92, 255), (255, 0, 255), (0, 255, 255), (255, 255, 255),
]

# IBM CGA/EGA text-mode palette (note "brown" at index 6, not dark yellow)
CGA_16 = [
    (0, 0, 0), (170, 0, 0), (0, 170, 0), (170, 85, 0),
    (0, 0, 170), (170, 0, 170), (0, 170, 170), (170, 170, 170),
    (85, 85, 85), (255, 85, 85), (85, 255, 85), (255, 255, 85),
    (85, 85, 255), (255, 85, 255), (85, 255, 255), (255, 255, 255),
]

THEMES: dict[str, dict] = {
    "amber": {
        "label": "Amber (P3)",
        "mono": True,
        "font": (1.00, 0.68, 0.10),
        "bg": (0.035, 0.018, 0.0),
        "palette": XTERM_16,
        "default_fg": (190, 190, 190),
        "default_bg": (0, 0, 0),
    },
    "green": {
        "label": "Green (P1)",
        "mono": True,
        "font": (0.25, 1.00, 0.35),
        "bg": (0.0, 0.035, 0.012),
        "palette": XTERM_16,
        "default_fg": (190, 190, 190),
        "default_bg": (0, 0, 0),
    },
    "white": {
        "label": "Paper White (P4)",
        "mono": True,
        "font": (0.86, 0.90, 1.00),
        "bg": (0.02, 0.02, 0.03),
        "palette": XTERM_16,
        "default_fg": (190, 190, 190),
        "default_bg": (0, 0, 0),
    },
    "dos_black": {
        "label": "DOS (black)",
        "mono": False,
        "font": (1.0, 1.0, 1.0),
        "bg": (0.0, 0.0, 0.0),
        "palette": CGA_16,
        "default_fg": CGA_16[7],
        "default_bg": CGA_16[0],
    },
    "dos_blue": {
        "label": "DOS (blue)",
        "mono": False,
        "font": (1.0, 1.0, 1.0),
        "bg": (0.0, 0.0, 0.0),
        "palette": CGA_16,
        "default_fg": CGA_16[15],
        "default_bg": CGA_16[4],
    },
}

# Slider scales were widened in 0.1.2 so 100 is heavy; defaults keep the old look.
DEFAULT_EFFECTS = {
    "curvature": 30,
    "scanlines": 40,
    "bloom": 25,
    "persistence": 30,
    "noise": 4,
    "flicker": 12,
    "jitter": 8,
    "mask": 15,
    "brightness": 20,
    "contrast": 50,
}

EFFECT_LABELS = {
    "curvature": "Screen curvature",
    "scanlines": "Scanlines",
    "bloom": "Bloom / glow",
    "persistence": "Phosphor persistence",
    "noise": "Static noise",
    "flicker": "Flicker",
    "jitter": "Horizontal sync jitter",
    "mask": "RGB shadow mask",
    "brightness": "Brightness (black level)",
    "contrast": "Contrast",
}


def _load_json(name: str, default):
    p = config_dir() / name
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save_json(name: str, data) -> None:
    p = config_dir() / name
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, p)


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------

@dataclass
class Settings:
    theme: str = "amber"
    font_family: str = ""          # "" -> system fixed font
    font_px: int = 18              # logical pixels
    effects_enabled: bool = True
    effects: dict = field(default_factory=lambda: dict(DEFAULT_EFFECTS))
    scrollback: int = 3000
    window_geometry: str = ""      # base64 QByteArray

    @classmethod
    def load(cls) -> "Settings":
        raw = _load_json(SETTINGS_FILE, {})
        s = cls()
        for k, v in raw.items():
            if hasattr(s, k):
                setattr(s, k, v)
        merged = dict(DEFAULT_EFFECTS)
        merged.update({k: v for k, v in s.effects.items() if k in DEFAULT_EFFECTS})
        s.effects = merged
        if s.theme not in THEMES:
            s.theme = "amber"
        return s

    def save(self) -> None:
        _save_json(SETTINGS_FILE, asdict(self))


# --------------------------------------------------------------------------
# Sessions
# --------------------------------------------------------------------------

@dataclass
class Session:
    name: str = "New session"
    kind: str = "ssh"              # "ssh" | "local"
    host: str = ""
    port: int = 22
    username: str = ""
    key_file: str = ""             # empty -> ~/.ssh default keys
    use_password: bool = False     # prompt for password instead of key auth
    command: str = ""              # local: shell command; ssh: optional remote command
    term: str = "xterm-256color"
    theme: str = ""                # "" -> global theme
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def describe(self) -> str:
        if self.kind == "local":
            return f"local: {self.command or default_shell()}"
        user = f"{self.username}@" if self.username else ""
        port = f":{self.port}" if self.port != 22 else ""
        return f"ssh {user}{self.host}{port}"


def default_shell() -> str:
    if sys.platform == "win32":
        return "powershell.exe"
    return os.environ.get("SHELL", "/bin/bash")


def load_sessions() -> list[Session]:
    raw = _load_json(SESSIONS_FILE, [])
    out = []
    fields_ = set(Session.__dataclass_fields__)
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict):
            out.append(Session(**{k: v for k, v in item.items() if k in fields_}))
    return out


def save_sessions(sessions: list[Session]) -> None:
    _save_json(SESSIONS_FILE, [asdict(s) for s in sessions])
