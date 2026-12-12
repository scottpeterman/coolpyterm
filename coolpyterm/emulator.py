"""pyte screen with alt-screen support, a QPainter renderer, and key mapping."""
from __future__ import annotations

import codecs
import re
import sys

import pyte
from pyte.graphics import FG_BG_256
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QImage, QPainter

DECCKM = 1 << 5          # pyte stores private modes shifted left by 5
ALT_SCREEN_MODES = {47, 1047, 1049}

_NAMES = ["black", "red", "green", "brown", "blue", "magenta", "cyan", "white"]
COLOR_INDEX = {n: i for i, n in enumerate(_NAMES)}
COLOR_INDEX.update({"bright" + n: i + 8 for i, n in enumerate(_NAMES)})
COLOR_INDEX["bfightmagenta"] = 13   # typo in pyte.graphics.BG_AIXTERM
COLOR_INDEX["yellow"] = 3
COLOR_INDEX["brightyellow"] = 11


class TermScreen(pyte.HistoryScreen):
    """HistoryScreen + alternate screen buffer + process-input callback.

    Scrollback is a read-only viewport over history.top + buffer. pyte's
    prev_page/next_page are not used: they shuffle lines through the live
    buffer, so any output snapped the view back and scroll regions leaked
    into history.

    Lines get a global number G that never changes while the line exists:
    screen row y is G = pushed + y, history.top[i] is G = pushed - len(top) + i.
    Selections are kept in G so they stay on their text while output scrolls.
    """

    def __init__(self, columns: int, lines: int, history: int = 3000):
        self.palette_override: dict[int, tuple[int, int, int]] = {}   # OSC 4
        self._last_char = ""
        self._alt_saved = None
        self.pushed = 0                # lines ever pushed into history.top
        self.view_offset = 0           # lines scrolled back from live (0 = live)
        super().__init__(columns, lines, history=history, ratio=0.5)
        self.respond = None            # callable(str) for DA/DSR replies
        self.title = ""

    def reset(self) -> None:
        super().reset()
        self.palette_override.clear()
        self._last_char = ""
        self.view_offset = 0

    # --- scrollback
    def _push_history(self, line) -> None:
        self.history.top.append(line)
        self.pushed += 1
        if self.view_offset:
            # Hold the view on the same text while output arrives underneath.
            self.view_offset = min(self.view_offset + 1, len(self.history.top))

    def index(self) -> None:
        # xterm rule: only lines leaving a scroll region that starts at the top
        # of the primary screen go to scrollback (not vim/less/tmux regions,
        # not the alternate screen).
        top, bottom = self.margins or (0, self.lines - 1)
        if self.cursor.y == bottom and top == 0 and self._alt_saved is None:
            self._push_history(self.buffer[top])
        pyte.Screen.index(self)

    def reverse_index(self) -> None:
        pyte.Screen.reverse_index(self)    # no bottom-history paging queue

    def erase_in_display(self, how: int = 0, *args, **kwargs) -> None:
        super().erase_in_display(how, *args, **kwargs)
        if how == 3:                       # clear scrollback (`clear`, Cmd+K)
            self.view_offset = 0

    @property
    def history_len(self) -> int:
        return len(self.history.top)

    @property
    def view_base(self) -> int:
        """G of the top row of the viewport."""
        return self.pushed - self.view_offset

    def scroll_view(self, delta: int) -> bool:
        """Positive = back into history. Returns True if the view moved."""
        if self._alt_saved is not None:
            return False
        new = max(0, min(self.view_offset + delta, len(self.history.top)))
        if new == self.view_offset:
            return False
        self.view_offset = new
        return True

    def scroll_to(self, offset: int) -> bool:
        return self.scroll_view(offset - self.view_offset)

    def line_at(self, g: int):
        """Line for global line number g (blank if it fell out of history)."""
        if g >= self.pushed:
            return self.buffer[g - self.pushed]
        i = g - (self.pushed - len(self.history.top))
        return self.history.top[i] if 0 <= i else _BLANK_LINE

    def view_line(self, y: int):
        return self.line_at(self.view_base + y)

    def draw(self, data: str) -> None:
        super().draw(data)
        if data:
            self._last_char = data[-1]

    # --- CSI sequences pyte doesn't implement (ncurses uses these via terminfo)
    def repeat_last(self, count=None, *args, **kwargs):        # REP  CSI n b
        if self._last_char and not kwargs.get("private"):
            self.draw(self._last_char * max(1, min(count or 1, 4096)))

    def _region(self):
        if self.margins:
            return self.margins.top, self.margins.bottom
        return 0, self.lines - 1

    def scroll_up(self, count=None, *args, **kwargs):          # SU   CSI n S
        if kwargs.get("private") or args:
            return
        top, bottom = self._region()
        y = self.cursor.y
        self.cursor.y = bottom
        for _ in range(min(count or 1, bottom - top + 1)):
            self.index()
        self.cursor.y = y

    def scroll_down(self, count=None, *args, **kwargs):        # SD   CSI n T
        if kwargs.get("private") or args:      # CSI ... T with >1 param is mouse tracking
            return
        top, bottom = self._region()
        y = self.cursor.y
        self.cursor.y = top
        for _ in range(min(count or 1, bottom - top + 1)):
            self.reverse_index()
        self.cursor.y = y

    def cursor_back_tab(self, count=None, *args, **kwargs):    # CBT  CSI n Z
        x = self.cursor.x
        for _ in range(count or 1):
            prev = [t for t in self.tabstops if t < x]
            x = max(prev) if prev else 0
        self.cursor.x = x

    def cursor_forward_tab(self, count=None, *args, **kwargs):  # CHT  CSI n I
        for _ in range(count or 1):
            self.tab()

    def write_process_input(self, data: str) -> None:
        if self.respond:
            self.respond(data)

    def set_title(self, param: str) -> None:
        self.title = param

    def select_graphic_rendition(self, *attrs, private=False, **kwargs):
        # CSI > ... m (xterm modifyOtherKeys etc.) is not SGR; ignore it.
        if private:
            return
        attrs = list(attrs) or [0]
        seg: list[int] = []
        i = 0
        while i < len(attrs):
            a = attrs[i]
            if a in (38, 48) and i + 2 < len(attrs) and attrs[i + 1] == 5:
                # Keep the 256-colour *index* ("iN") so OSC 4 palette changes apply.
                # pyte would flatten it to a hex string and lose the index.
                if seg:
                    super().select_graphic_rendition(*seg)
                    seg = []
                key = "fg" if a == 38 else "bg"
                self.cursor.attrs = self.cursor.attrs._replace(**{key: f"i{attrs[i + 2] % 256}"})
                i += 3
                continue
            if a in (38, 48) and i + 1 < len(attrs) and attrs[i + 1] == 2:
                seg.extend(attrs[i:i + 5])
                i += 5
                continue
            seg.append(a)
            i += 1
        if seg:
            super().select_graphic_rendition(*seg)

    def set_palette(self, spec: str) -> None:
        """OSC 4 ; idx ; colour [; idx ; colour ...]"""
        parts = spec.split(";")
        for idx_s, col in zip(parts[0::2], parts[1::2]):
            rgb = _parse_color(col)
            if idx_s.isdigit() and rgb is not None and int(idx_s) < 256:
                self.palette_override[int(idx_s)] = rgb
        self.dirty.update(range(self.lines))

    def reset_palette(self, spec: str) -> None:
        """OSC 104 [; idx ...]"""
        if not spec:
            self.palette_override.clear()
        for idx_s in spec.split(";"):
            if idx_s.isdigit():
                self.palette_override.pop(int(idx_s), None)
        self.dirty.update(range(self.lines))

    def set_mode(self, *modes, **kwargs):
        if kwargs.get("private") and ALT_SCREEN_MODES.intersection(modes):
            if self._alt_saved is None:
                if 1049 in modes:
                    self.save_cursor()
                self.view_offset = 0
                self._alt_saved = {y: dict(line) for y, line in self.buffer.items()}
                self.buffer.clear()
                self.dirty.update(range(self.lines))
            modes = tuple(m for m in modes if m not in ALT_SCREEN_MODES)
            if not modes:
                return
        super().set_mode(*modes, **kwargs)

    def reset_mode(self, *modes, **kwargs):
        if kwargs.get("private") and ALT_SCREEN_MODES.intersection(modes):
            if self._alt_saved is not None:
                self.buffer.clear()
                for y, line in self._alt_saved.items():
                    if y < self.lines:
                        self.buffer[y].update({x: c for x, c in line.items() if x < self.columns})
                self._alt_saved = None
                if 1049 in modes:
                    self.restore_cursor()
                self.dirty.update(range(self.lines))
            modes = tuple(m for m in modes if m not in ALT_SCREEN_MODES)
            if not modes:
                return
        super().reset_mode(*modes, **kwargs)

    def resize(self, lines=None, columns=None):
        """Shrinking keeps the cursor row: lines above scroll into history
        instead of pyte's default of deleting from the top of the screen."""
        lines = lines or self.lines
        columns = columns or self.columns
        self.view_offset = 0
        if lines < self.lines and self._alt_saved is None:
            excess = self.cursor.y - (lines - 1)
            if excess > 0:
                for y in range(excess):
                    self._push_history(self.buffer[y])
                shifted = {y - excess: self.buffer[y] for y in range(excess, self.lines) if y in self.buffer}
                self.buffer.clear()
                self.buffer.update(shifted)
                self.cursor.y -= excess
            for y in [y for y in self.buffer if y >= lines]:
                del self.buffer[y]
            self.lines = lines
        super().resize(lines, columns)
        self.set_margins()
        self.cursor.y = min(self.cursor.y, self.lines - 1)
        self.dirty.update(range(self.lines))

    @property
    def app_cursor(self) -> bool:
        return DECCKM in self.mode

    @property
    def in_alt_screen(self) -> bool:
        return self._alt_saved is not None

    @property
    def scrolled_back(self) -> bool:
        return self.view_offset > 0


class _BlankLine(dict):
    def __missing__(self, key):
        return pyte.screens.Char(" ")


_BLANK_LINE = _BlankLine()


def _parse_color(spec: str):
    spec = spec.strip()
    m = re.fullmatch(r"rgb:([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})", spec)
    if m:
        return tuple(int(int(h, 16) * 255 / ((1 << (4 * len(h))) - 1)) for h in m.groups())
    m = re.fullmatch(r"#([0-9a-fA-F]{6})", spec)
    if m:
        h = m.group(1)
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    return None


class _SafeListener:
    """Wraps the screen so one unsupported/odd sequence can't raise inside
    pyte's parser generator (which kills it and drops the rest of the chunk)."""

    def __init__(self, screen):
        self._screen = screen

    def __getattr__(self, name):
        fn = getattr(self._screen, name)
        if not callable(fn):
            return fn

        def safe(*a, **kw):
            try:
                return fn(*a, **kw)
            except Exception:  # noqa: BLE001
                return None
        return safe


class TermStream(pyte.Stream):
    csi = dict(pyte.Stream.csi)
    csi.update({"b": "repeat_last", "S": "scroll_up", "T": "scroll_down",
                "Z": "cursor_back_tab", "I": "cursor_forward_tab"})


_OSC_PALETTE = re.compile(r"\x1b\](4|104)(?:;([^\x07\x1b]*))?(?:\x07|\x1b\\)")


class Feeder:
    """Incremental UTF-8 decoder feeding a pyte Stream, plus OSC 4/104 palette handling."""

    def __init__(self, screen: TermScreen):
        self.screen = screen
        self.stream = TermStream(_SafeListener(screen))
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._held = ""

    def feed(self, data) -> None:
        if isinstance(data, (bytes, bytearray)):
            data = self.decoder.decode(bytes(data))
        data = self._held + data
        self._held = ""
        if not data:
            return
        # Hold back an OSC that was split across reads so the regex sees it whole.
        start = data.rfind("\x1b]")
        if start != -1 and "\x07" not in data[start:] and "\x1b\\" not in data[start:] \
                and len(data) - start < 8192:
            self._held, data = data[start:], data[:start]
        elif data.endswith("\x1b"):
            self._held, data = "\x1b", data[:-1]
        if "\x1b]" in data:
            def osc(m):
                if m.group(1) == "4":
                    self.screen.set_palette(m.group(2) or "")
                else:
                    self.screen.reset_palette(m.group(2) or "")
                return ""
            data = _OSC_PALETTE.sub(osc, data)
        if data:
            try:
                self.stream.feed(data)
            except Exception:  # noqa: BLE001
                self.stream._initialize_parser()


def pick_font(family: str, px: int) -> QFont:
    if family:
        f = QFont(family)
    else:
        f = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    f.setStyleHint(QFont.StyleHint.Monospace)
    f.setFixedPitch(True)
    f.setPixelSize(max(6, px))
    f.setKerning(False)
    f.setHintingPreference(QFont.HintingPreference.PreferFullHinting)
    return f


class Renderer:
    """Paints a pyte screen into a QImage in physical pixels."""

    def __init__(self):
        self.font = QFont()
        self.bold_font = QFont()
        self.cell_w = 10.0
        self.cell_h = 20.0
        self.ascent = 16.0
        self.palette = []
        self.default_fg = QColor(190, 190, 190)
        self.default_bg = QColor(0, 0, 0)
        self.mono = True

    def configure(self, family: str, px_physical: int, theme: dict) -> None:
        self.font = pick_font(family, px_physical)
        self.bold_font = QFont(self.font)
        self.bold_font.setBold(True)
        fm = QFontMetricsF(self.font)
        self.cell_w = fm.horizontalAdvance("M")
        self.cell_h = float(int(fm.height() + 0.999))
        self.ascent = fm.ascent()
        self.mono = theme["mono"]
        self.palette = [QColor(*c) for c in theme["palette"]]
        self.default_fg = QColor(*theme["default_fg"])
        self.default_bg = QColor(*theme["default_bg"])
        self._ovr: dict = {}
        self._cache: dict = {}

    def _index_color(self, idx: int) -> QColor:
        if idx in self._ovr:
            return QColor(*self._ovr[idx])
        if idx < 16:
            return self.palette[idx]
        return QColor("#" + FG_BG_256[idx])

    def _mono(self, c: QColor, is_fg: bool) -> QColor:
        # Mono phosphor: true luminance for backgrounds (keeps dithered art and
        # colour-block UIs faithful); foregrounds get a floor so dark-blue text
        # on black stays readable.
        y = 0.299 * c.redF() + 0.587 * c.greenF() + 0.114 * c.blueF()
        if is_fg and y > 0.02:
            y = 0.28 + 0.72 * y
        v = int(round(255 * y))
        return QColor(v, v, v)

    def _color(self, name: str, is_fg: bool, bold: bool) -> QColor:
        key = (name, is_fg, bold)
        c = self._cache.get(key)
        if c is not None:
            return c
        c = self._resolve(name, is_fg, bold)
        self._cache[key] = c
        return c

    def _resolve(self, name: str, is_fg: bool, bold: bool) -> QColor:
        if name == "default":
            if is_fg and bold and self.mono:
                return QColor(255, 255, 255)
            if is_fg and bold:
                return self.palette[15] if self.default_fg == self.palette[7] else self.default_fg
            return self.default_fg if is_fg else self.default_bg
        if name[:1] == "i" and name[1:].isdigit():
            c = self._index_color(int(name[1:]))
        else:
            idx = COLOR_INDEX.get(name)
            if idx is not None:
                if is_fg and bold and idx < 8:
                    idx += 8                 # DOS-style bold == bright
                c = self._index_color(idx)
            else:
                c = QColor("#" + name)
                if not c.isValid():
                    return self.default_fg if is_fg else self.default_bg
        return self._mono(c, is_fg) if self.mono else c

    def grid_for(self, width: int, height: int, margin_x: int, margin_y: int) -> tuple[int, int]:
        cols = max(10, int((width - 2 * margin_x) // self.cell_w))
        rows = max(4, int((height - 2 * margin_y) // self.cell_h))
        return cols, rows

    def render(self, img: QImage, screen: TermScreen, origin: tuple[int, int],
               cursor_on: bool, selection=None) -> None:
        bg_fill = self.default_bg
        if screen.palette_override != self._ovr:
            self._ovr = dict(screen.palette_override)
            self._cache.clear()
        img.fill(QColor(0, 0, 0) if self.mono else bg_fill)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        ox, oy = origin
        cw, ch = self.cell_w, self.cell_h
        cols, rows = screen.columns, screen.lines

        # Fill the terminal area with the default background (matters for DOS blue)
        p.fillRect(QRectF(ox, oy, cols * cw, rows * ch), self.default_bg)

        reverse_screen = (pyte.modes.DECSCNM in screen.mode)
        cur_x, cur_y = screen.cursor.x, screen.cursor.y
        show_cursor = cursor_on and not screen.cursor.hidden and not screen.scrolled_back
        sel = _normalize_selection(selection)

        for y in range(rows):
            line = screen.view_line(y)
            x = 0
            top = oy + y * ch
            while x < cols:
                c = line[x]
                fg = self._color(c.fg, True, c.bold)
                bg = self._color(c.bg, False, False)
                rev = c.reverse ^ reverse_screen
                if sel and _in_selection(sel, x, y):
                    rev = not rev
                if show_cursor and x == cur_x and y == cur_y:
                    rev = not rev
                if rev:
                    fg, bg = bg, fg
                # Collect a run of identical attributes
                run_chars = [c.data]
                x2 = x + 1
                while x2 < cols:
                    n = line[x2]
                    if (n.fg, n.bg, n.bold, n.reverse, n.underscore, n.italics,
                            n.strikethrough) != (c.fg, c.bg, c.bold, c.reverse, c.underscore,
                                                 c.italics, c.strikethrough):
                        break
                    if sel and _in_selection(sel, x2, y) != _in_selection(sel, x, y):
                        break
                    if show_cursor and y == cur_y and (x2 == cur_x or x == cur_x):
                        break
                    run_chars.append(n.data)
                    x2 += 1
                left = ox + x * cw
                width = (x2 - x) * cw
                if bg != self.default_bg or rev:
                    p.fillRect(QRectF(left, top, width, ch), bg)
                text = "".join(run_chars)
                if text.strip():
                    font = self.bold_font if c.bold else self.font
                    if c.italics:
                        font = QFont(font)
                        font.setItalic(True)
                    p.setFont(font)
                    p.setPen(fg)
                    # Draw per cell so wide chars and fallback glyphs stay on grid
                    for i, ch_ in enumerate(run_chars):
                        if ch_ and ch_ != " ":
                            p.drawText(QPointF(left + i * cw, top + self.ascent), ch_)
                if c.underscore:
                    p.fillRect(QRectF(left, top + ch - max(1.0, ch / 14), width, max(1.0, ch / 14)), fg)
                if c.strikethrough:
                    p.fillRect(QRectF(left, top + ch / 2, width, max(1.0, ch / 14)), fg)
                x = x2
        if screen.scrolled_back:
            self._draw_scroll_indicator(p, screen, ox, oy)
        p.end()

    def _draw_scroll_indicator(self, p: QPainter, screen: TermScreen, ox: float, oy: float) -> None:
        """Drawn into the text image, so it gets the same phosphor, bloom,
        curvature and scanlines as the terminal. Only shown while scrolled back."""
        cw, ch = self.cell_w, self.cell_h
        cols, rows = screen.columns, screen.lines
        fg = self.default_fg if not self.mono else QColor(220, 220, 220)
        bg = self.default_bg if not self.mono else QColor(0, 0, 0)

        # tmux copy-mode style position tag, reverse video, top-right cells
        tag = f"[{screen.view_offset}/{screen.history_len}]"
        n = min(len(tag), cols)
        tag = tag[-n:]
        left = ox + (cols - n) * cw
        p.fillRect(QRectF(left, oy, n * cw, ch), fg)
        p.setFont(self.font)
        p.setPen(bg)
        for i, c in enumerate(tag):
            p.drawText(QPointF(left + i * cw, oy + self.ascent), c)

        # Thin rail in the right margin: dim track, bright thumb
        gap = max(2.0, cw * 0.35)
        bar_w = max(2.0, cw * 0.3)
        x = ox + cols * cw + gap
        if x + bar_w > p.device().width():
            return
        track_h = rows * ch
        total = screen.history_len + rows
        thumb_h = max(ch, track_h * rows / total)
        thumb_y = oy + (track_h - thumb_h) * (screen.history_len - screen.view_offset) / max(1, screen.history_len)
        track = QColor(fg)
        track.setAlphaF(0.18)
        p.fillRect(QRectF(x, oy, bar_w, track_h), track)
        p.fillRect(QRectF(x, thumb_y, bar_w, thumb_h), fg)

    def cell_at(self, px: float, py: float, origin, screen: TermScreen):
        x = int((px - origin[0]) // self.cell_w)
        y = int((py - origin[1]) // self.cell_h)
        return (min(max(x, 0), screen.columns - 1), min(max(y, 0), screen.lines - 1))


def _normalize_selection(sel):
    if not sel:
        return None
    (x1, y1), (x2, y2) = sel
    if (y1, x1) > (y2, x2):
        x1, y1, x2, y2 = x2, y2, x1, y1
    return (x1, y1, x2, y2)


def _in_selection(sel, x, y) -> bool:
    x1, y1, x2, y2 = sel
    if y < y1 or y > y2:
        return False
    if y1 == y2:
        return x1 <= x <= x2
    if y == y1:
        return x >= x1
    if y == y2:
        return x <= x2
    return True


def selection_text(screen: TermScreen, sel) -> str:
    """sel is in global line numbers (see TermScreen)."""
    sel = _normalize_selection(sel)
    if not sel:
        return ""
    x1, y1, x2, y2 = sel
    out = []
    for y in range(y1, y2 + 1):
        line = screen.line_at(y)
        a = x1 if y == y1 else 0
        b = x2 if y == y2 else screen.columns - 1
        out.append("".join(line[x].data for x in range(a, b + 1)).rstrip())
    return "\n".join(out)


# --------------------------------------------------------------------------
# Keyboard
# --------------------------------------------------------------------------

K = Qt.Key
_SPECIAL = {
    K.Key_Return: "\r", K.Key_Enter: "\r", K.Key_Tab: "\t", K.Key_Backtab: "\x1b[Z",
    K.Key_Backspace: "\x7f", K.Key_Escape: "\x1b",
    K.Key_Insert: "\x1b[2~", K.Key_Delete: "\x1b[3~",
    K.Key_PageUp: "\x1b[5~", K.Key_PageDown: "\x1b[6~",
    K.Key_F1: "\x1bOP", K.Key_F2: "\x1bOQ", K.Key_F3: "\x1bOR", K.Key_F4: "\x1bOS",
    K.Key_F5: "\x1b[15~", K.Key_F6: "\x1b[17~", K.Key_F7: "\x1b[18~", K.Key_F8: "\x1b[19~",
    K.Key_F9: "\x1b[20~", K.Key_F10: "\x1b[21~", K.Key_F11: "\x1b[23~", K.Key_F12: "\x1b[24~",
}
_CURSOR = {K.Key_Up: "A", K.Key_Down: "B", K.Key_Right: "C", K.Key_Left: "D",
           K.Key_Home: "H", K.Key_End: "F"}

IS_MAC = sys.platform == "darwin"
# On macOS Qt reports the Control key as MetaModifier and Command as ControlModifier.
CTRL = Qt.KeyboardModifier.MetaModifier if IS_MAC else Qt.KeyboardModifier.ControlModifier


def key_to_bytes(event, app_cursor: bool) -> str | None:
    key = event.key()
    mods = event.modifiers()
    ctrl = bool(mods & CTRL)
    alt = bool(mods & Qt.KeyboardModifier.AltModifier)
    shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)

    if key in _CURSOR:
        mod_code = 1 + (1 if shift else 0) + (2 if alt else 0) + (4 if ctrl else 0)
        if mod_code > 1:
            return f"\x1b[1;{mod_code}{_CURSOR[key]}"
        return ("\x1bO" if app_cursor else "\x1b[") + _CURSOR[key]
    if key in _SPECIAL:
        s = _SPECIAL[key]
        if key == K.Key_Backspace and ctrl:
            s = "\x08"
        return ("\x1b" + s) if alt and key not in (K.Key_Escape,) else s

    if ctrl:
        if K.Key_A <= key <= K.Key_Z:
            s = chr(key - K.Key_A + 1)
        else:
            s = {K.Key_Space: "\x00", K.Key_At: "\x00", K.Key_2: "\x00",
                 K.Key_BracketLeft: "\x1b", K.Key_3: "\x1b",
                 K.Key_Backslash: "\x1c", K.Key_4: "\x1c",
                 K.Key_BracketRight: "\x1d", K.Key_5: "\x1d",
                 K.Key_AsciiCircum: "\x1e", K.Key_6: "\x1e",
                 K.Key_Underscore: "\x1f", K.Key_Minus: "\x1f", K.Key_7: "\x1f",
                 K.Key_Slash: "\x1f", K.Key_Question: "\x7f", K.Key_8: "\x7f"}.get(key)
            if s is None:
                return None
        return ("\x1b" + s) if alt else s

    text = event.text()
    if not text:
        return None
    if alt and not IS_MAC:
        return "\x1b" + text
    return text
