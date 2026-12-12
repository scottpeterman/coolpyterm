"""QOpenGLWidget terminal with a CRT post-processing pipeline.

Pipeline per frame (all textures stored top-row-first, i.e. image space):
  text   : QImage of the terminal (RGBA8), re-uploaded only when dirty
  pass 1 : accum[n] = max(text, accum[n-1] * decay)       -> phosphor persistence
           mipmaps generated on accum[n]                   -> cheap bloom source
  pass 2 : curvature, bloom (mip taps), mono tint, scanlines, shadow mask,
           noise, flicker, sync jitter, vignette            -> default framebuffer
"""
from __future__ import annotations

import math
import time

from OpenGL import GL
from PySide6.QtCore import QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QImage, QSurfaceFormat
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from .backends import Backend, make_backend
from .config import THEMES, Session, Settings
from .emulator import Feeder, Renderer, TermScreen, key_to_bytes, selection_text, IS_MAC

VERT = """#version 330 core
out vec2 v_uv;
void main() {
    vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
    v_uv = p;
    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}
"""

PERSIST_FRAG = """#version 330 core
uniform sampler2D u_text;
uniform sampler2D u_prev;
uniform float u_decay;
out vec4 frag;
void main() {
    ivec2 p = ivec2(gl_FragCoord.xy);
    vec3 cur = texelFetch(u_text, p, 0).rgb;
    vec3 prev = texelFetch(u_prev, p, 0).rgb * u_decay;
    frag = vec4(max(cur, prev), 1.0);
}
"""

CRT_FRAG = """#version 330 core
in vec2 v_uv;
out vec4 frag;
uniform sampler2D u_accum;
uniform vec2  u_res;
uniform float u_time;
uniform float u_dpr;
uniform float u_curv, u_scan, u_bloom, u_noise, u_flicker, u_jitter, u_mask, u_bright, u_contrast;
uniform int   u_mono;
uniform int   u_fx;
uniform vec3  u_font, u_bg;

float hash(vec2 p) {
    p = fract(p * vec2(123.34, 456.21));
    p += dot(p, p + 45.32);
    return fract(p.x * p.y);
}

vec2 distort(vec2 uv) {
    vec2 cc = uv - 0.5;
    float d = dot(cc, cc) * u_curv;
    return uv + cc * (1.0 + d) * d;
}

vec3 tint(vec3 c) {
    if (u_mono == 1) {
        float l = dot(c, vec3(0.299, 0.587, 0.114));
        return u_bg + u_font * l;
    }
    return c;
}

void main() {
    vec2 uv = vec2(v_uv.x, 1.0 - v_uv.y);   // image space, y down
    if (u_fx == 0) {
        frag = vec4(tint(texture(u_accum, uv).rgb), 1.0);
        return;
    }
    uv = distort(uv);
    float line = floor(uv.y * u_res.y / max(u_dpr, 1.0));
    float tear_y = fract(u_time * 0.11) * 1.3 - 0.15;
    float tear = exp(-pow((uv.y - tear_y) * 18.0, 2.0));
    float jit = (hash(vec2(line, floor(u_time * 24.0))) - 0.5) * (0.4 + 3.0 * tear)
              + tear * sin(uv.y * 90.0 + u_time * 9.0) * 0.6;
    uv.x += jit * u_jitter * 14.0 * u_dpr / u_res.x;

    if (uv.x < 0.0 || uv.x > 1.0 || uv.y < 0.0 || uv.y > 1.0) {
        vec2 cuv = clamp(uv, 0.0, 1.0);
        float dist = length((uv - cuv) * u_res / u_res.y);
        vec3 glow = tint(textureLod(u_accum, cuv, 6.0).rgb) * u_bloom * 0.7;
        frag = vec4(glow * exp(-dist * 60.0), 1.0);
        return;
    }

    vec3 c = texture(u_accum, uv).rgb;
    vec3 b = textureLod(u_accum, uv, 2.0).rgb * 0.45
           + textureLod(u_accum, uv, 3.5).rgb * 0.35
           + textureLod(u_accum, uv, 5.0).rgb * 0.30;
    c += b * u_bloom * 2.6;
    // CRT knobs: contrast = gain on the signal, brightness = black-level lift.
    // The lift lights the whole raster in the phosphor colour (amber background),
    // and goes in before scanlines/mask/noise so those texture it like real glass.
    vec3 col = tint(c) * (0.3 + 1.6 * u_contrast);
    col += (u_mono == 1 ? u_font : vec3(0.85)) * u_bright * u_bright * 0.45;

    // scanlines: period ~3 physical px per logical px
    float period = 3.0 * max(u_dpr, 1.0);
    float s = 0.5 + 0.5 * cos(uv.y * u_res.y * 6.2831853 / period);
    col *= mix(1.0, 0.12 + 0.88 * s, u_scan) * (1.0 + 0.45 * u_scan);

    // aperture-grille style mask
    int m = int(mod(gl_FragCoord.x, 3.0));
    vec3 mask = vec3(0.65);
    mask[m] = 1.0;
    col *= mix(vec3(1.0), mask * 1.2, u_mask);

    // static + flicker
    float n = hash(uv * u_res + fract(u_time) * 97.0) - 0.5;
    col += (u_mono == 1 ? u_font : vec3(1.0)) * n * u_noise * 0.7;
    col *= 1.0 - u_flicker * 0.45 * hash(vec2(floor(u_time * 30.0), 1.7));
    float bar_y = fract(u_time * 0.07) * 1.6 - 0.3;
    col *= 1.0 + u_flicker * 0.45 * exp(-pow((uv.y - bar_y) * 7.0, 2.0));

    // vignette
    float v = 16.0 * uv.x * uv.y * (1.0 - uv.x) * (1.0 - uv.y);
    col *= pow(clamp(v, 0.0, 1.0), 0.20);

    frag = vec4(max(col, 0.0), 1.0);
}
"""


CURV_MAX = 0.55


def set_default_gl_format() -> None:
    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setSwapInterval(1)
    fmt.setDepthBufferSize(0)
    fmt.setStencilBufferSize(0)
    QSurfaceFormat.setDefaultFormat(fmt)


def _compile(src: str, kind) -> int:
    sh = GL.glCreateShader(kind)
    GL.glShaderSource(sh, src)
    GL.glCompileShader(sh)
    if not GL.glGetShaderiv(sh, GL.GL_COMPILE_STATUS):
        log = GL.glGetShaderInfoLog(sh)
        raise RuntimeError(f"shader compile failed: {log!r}")
    return sh


def _program(vs: str, fs: str) -> int:
    v, f = _compile(vs, GL.GL_VERTEX_SHADER), _compile(fs, GL.GL_FRAGMENT_SHADER)
    prog = GL.glCreateProgram()
    GL.glAttachShader(prog, v)
    GL.glAttachShader(prog, f)
    GL.glLinkProgram(prog)
    if not GL.glGetProgramiv(prog, GL.GL_LINK_STATUS):
        raise RuntimeError(f"program link failed: {GL.glGetProgramInfoLog(prog)!r}")
    GL.glDeleteShader(v)
    GL.glDeleteShader(f)
    return prog


class CRTTerminal(QOpenGLWidget):
    title_changed = Signal(str)
    session_ended = Signal(str)

    def __init__(self, session: Session, settings: Settings, parent=None):
        super().__init__(parent)
        self.session = session
        self.settings = settings
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)
        self.setMouseTracking(True)      # needed to un-hide the cursor on move
        self.setMinimumSize(320, 200)

        self.renderer = Renderer()
        self.screen = TermScreen(80, 24, history=settings.scrollback)
        self.screen.respond = lambda s: self._send(s.encode())
        self.feeder = Feeder(self.screen)
        self.backend: Backend | None = None
        self.alive = False
        self._started = False
        self._dirty = True
        self._img: QImage | None = None
        self._origin = (0, 0)
        self._sel_anchor = None
        self._selection = None
        self._last_title = ""
        self._t0 = time.monotonic()
        self._last_frame = self._t0
        self._cursor_on = True
        self._gl_ready = False
        self._fbo = [0, 0]
        self._acc = [0, 0]
        self._ping = 0
        self._tex_size = (0, 0)
        self._wheel_acc = 0.0
        self._dpr = 0.0

        self._frame_timer = QTimer(self)
        self._frame_timer.timeout.connect(self._tick)
        self._frame_timer.start(16)
        self._blink = QTimer(self)
        self._blink.timeout.connect(self._toggle_cursor)
        self._blink.start(530)
        self.apply_appearance()

    # ------------------------------------------------------------------ setup
    @property
    def theme(self) -> dict:
        name = self.session.theme or self.settings.theme
        return THEMES.get(name, THEMES["amber"])

    def apply_appearance(self) -> None:
        dpr = self.devicePixelRatioF()
        self._dpr = dpr
        self.renderer.configure(self.settings.font_family,
                                round(self.settings.font_px * dpr), self.theme)
        self._relayout()
        self._dirty = True
        self.update()

    def _margins(self, w: int, h: int) -> tuple[int, int]:
        curv = self.settings.effects["curvature"] / 100.0 if self.settings.effects_enabled else 0
        f = 0.025 + 0.05 * curv
        return int(w * f), int(h * f)

    def _phys_size(self) -> tuple[int, int]:
        # Same rounding as Qt's own framebuffer (QSize * qreal rounds), so the
        # viewport matches it exactly at fractional scales like 1.25.
        dpr = self.devicePixelRatioF()
        return max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr))

    def _sync_dpr(self) -> None:
        """The device pixel ratio is only final once the window is on its
        screen (fractional scaling, ChromeOS, a second display), and it can
        change without any size change. Re-scale the font and the grid when it does."""
        if self.devicePixelRatioF() != self._dpr:
            self.apply_appearance()
        elif self._img is None or (self._img.width(), self._img.height()) != self._phys_size():
            self._relayout()

    def _relayout(self) -> None:
        w, h = self._phys_size()
        mx, my = self._margins(w, h)
        cols, rows = self.renderer.grid_for(w, h, mx, my)
        used_w, used_h = cols * self.renderer.cell_w, rows * self.renderer.cell_h
        self._origin = (int((w - used_w) / 2), int((h - used_h) / 2))
        if (cols, rows) != (self.screen.columns, self.screen.lines):
            self.screen.resize(rows, cols)
            self._selection = None
            if self.backend:
                self.backend.resize(cols, rows)
        if self._img is None or self._img.size().width() != w or self._img.size().height() != h:
            self._img = QImage(w, h, QImage.Format.Format_RGBA8888)
        self._dirty = True

    def start_session(self, password: str | None = None) -> None:
        if self.backend:
            self.backend.close()
            self.backend = None
        if self.session.kind == "ssh" and self.session.use_password and password is None:
            from PySide6.QtWidgets import QInputDialog, QLineEdit
            pw, ok = QInputDialog.getText(self, "Password", f"Password for {self.session.describe()}:",
                                          QLineEdit.EchoMode.Password)
            if not ok:
                self._on_closed("Authentication cancelled")
                return
            password = pw
        self.backend = make_backend(self.session, password)
        self.backend.data.connect(self._on_data)
        self.backend.closed.connect(self._on_closed)
        self.backend.status.connect(self._on_status)
        self.backend.auth_failed.connect(self._on_auth_failed)
        self.alive = True
        self.backend.start(self.screen.columns, self.screen.lines)

    def showEvent(self, e):
        super().showEvent(e)
        if not self._started:
            self._started = True
            self._relayout()
            QTimer.singleShot(0, self.start_session)

    # ---------------------------------------------------------------- backend
    def _send(self, data: bytes) -> None:
        if self.backend and self.alive:
            self.backend.write(data)

    def _on_data(self, data: bytes) -> None:
        self.feeder.feed(data)
        self._cursor_on = True
        self._dirty = True
        if self.screen.title != self._last_title:
            self._last_title = self.screen.title
            self.title_changed.emit(self.screen.title)

    def _on_status(self, msg: str) -> None:
        if msg:
            self.feeder.feed(f"\x1b[1m[coolpyterm]\x1b[0m {msg}\r\n")
            self._dirty = True

    def _on_closed(self, reason: str) -> None:
        self.alive = False
        self.feeder.feed(f"\r\n\x1b[1m[coolpyterm]\x1b[0m {reason}. Press Enter to reconnect.\r\n")
        self._dirty = True
        self.session_ended.emit(reason)

    def _on_auth_failed(self) -> None:
        from PySide6.QtWidgets import QInputDialog, QLineEdit
        self.alive = False
        pw, ok = QInputDialog.getText(
            self, "Password", f"Key auth failed for {self.session.describe()}.\nPassword:",
            QLineEdit.EchoMode.Password)
        if ok:
            self.start_session(password=pw)
        else:
            self._on_closed("Authentication cancelled")

    def close_session(self) -> None:
        self._frame_timer.stop()
        self._blink.stop()
        if self.backend:
            self.alive = False
            self.backend.close()

    # ------------------------------------------------------------------ input
    def focusNextPrevChild(self, nxt: bool) -> bool:
        return False

    def _fullscreen(self) -> bool:
        w = self.window()
        return bool(w and w.isFullScreen())

    def keyPressEvent(self, e):
        if self._fullscreen():
            self.setCursor(Qt.CursorShape.BlankCursor)   # hide pointer while typing
        mods = e.modifiers()
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        # Copy / paste: Ctrl+Shift+C/V (Cmd+C/V on macOS)
        copy_mod = (mods & Qt.KeyboardModifier.ControlModifier) and (IS_MAC or shift)
        if copy_mod and e.key() == Qt.Key.Key_C:
            self.copy_selection()
            return
        if copy_mod and e.key() == Qt.Key.Key_V:
            self.paste()
            return
        if shift and not self.screen.in_alt_screen:
            page = max(1, self.screen.lines - 1)
            k = e.key()
            if k == Qt.Key.Key_PageUp:
                self._scroll(page)
                return
            if k == Qt.Key.Key_PageDown:
                self._scroll(-page)
                return
            if k == Qt.Key.Key_Home and self.screen.history_len:
                self._scroll(self.screen.history_len)
                return
            if k == Qt.Key.Key_End and self.screen.scrolled_back:
                self._scroll_to_live()
                return
        if not self.alive:
            if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._started:
                self.feeder.feed("\x1b[2J\x1b[H")
                self.start_session()
            return
        s = key_to_bytes(e, self.screen.app_cursor)
        if s:
            self._selection = None
            self._scroll_to_live()
            self._send(s.encode("utf-8"))

    def inputMethodEvent(self, e):
        if e.commitString():
            self._scroll_to_live()
            self._send(e.commitString().encode("utf-8"))
        e.accept()

    def paste(self) -> None:
        text = QGuiApplication.clipboard().text()
        if not text:
            return
        text = text.replace("\r\n", "\r").replace("\n", "\r")
        if (2004 << 5) in self.screen.mode:
            text = "\x1b[200~" + text + "\x1b[201~"
        self._scroll_to_live()
        self._send(text.encode("utf-8"))

    def copy_selection(self) -> None:
        t = selection_text(self.screen, self._selection)
        if t:
            QGuiApplication.clipboard().setText(t)

    WHEEL_LINES = 3          # per 120-unit notch, the usual desktop default

    def _scroll(self, lines: int) -> None:
        """Positive = back into history."""
        if self.screen.scroll_view(lines):
            self._dirty = True

    def _scroll_to_live(self) -> None:
        if self.screen.scrolled_back:
            self.screen.scroll_to(0)
            self._dirty = True

    def wheelEvent(self, e):
        # Trackpads (macOS, ChromeOS) send pixelDelta; mice send angleDelta.
        pd = e.pixelDelta().y()
        if pd:
            self._wheel_acc += pd / (self.renderer.cell_h / max(1.0, self.devicePixelRatioF()))
        else:
            self._wheel_acc += e.angleDelta().y() / 120.0 * self.WHEEL_LINES
        lines = int(self._wheel_acc)
        if not lines:
            return
        self._wheel_acc -= lines
        if self.screen.in_alt_screen:
            # No scrollback in full-screen apps: the wheel moves the cursor like
            # xterm's alternateScroll, so less/man/vim/htop scroll naturally.
            if self.alive:
                arrow = ("\x1bO" if self.screen.app_cursor else "\x1b[") + ("A" if lines > 0 else "B")
                self._send((arrow * min(abs(lines), 50)).encode())
            return
        self._scroll(lines)

    def _gcell(self, pos: QPointF):
        """Cell under pos as (column, global line number)."""
        x, y = self._cell_from_pos(pos)
        return x, y + self.screen.view_base

    def _view_selection(self):
        """Selection translated from global lines to viewport rows for the renderer."""
        if not self._selection:
            return None
        base = self.screen.view_base
        (x1, y1), (x2, y2) = self._selection
        return (x1, y1 - base), (x2, y2 - base)

    def _cell_from_pos(self, pos: QPointF):
        """Map a widget position through the same curvature as the shader."""
        w, h = self.width(), self.height()
        u, v = pos.x() / w, pos.y() / h
        if self.settings.effects_enabled:
            curv = self.settings.effects["curvature"] / 100.0 * CURV_MAX
            cx, cy = u - 0.5, v - 0.5
            d = (cx * cx + cy * cy) * curv
            u, v = u + cx * (1 + d) * d, v + cy * (1 + d) * d
        img_w, img_h = self._img.width(), self._img.height()
        return self.renderer.cell_at(u * img_w, v * img_h, self._origin, self.screen)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._sel_anchor = self._gcell(e.position())
            self._selection = None
            self._dirty = True
        elif e.button() == Qt.MouseButton.MiddleButton:
            self.paste()
        elif e.button() == Qt.MouseButton.RightButton and self._selection:
            self.copy_selection()
            self._selection = None
            self._dirty = True

    def mouseMoveEvent(self, e):
        if self.cursor().shape() == Qt.CursorShape.BlankCursor:
            self.unsetCursor()
        if self._sel_anchor is not None and e.buttons() & Qt.MouseButton.LeftButton:
            self._selection = (self._sel_anchor, self._gcell(e.position()))
            self._dirty = True

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._sel_anchor = None
            if self._selection and self._selection[0] != self._selection[1]:
                self.copy_selection()        # X11-style copy-on-select
            elif self._selection:
                self._selection = None
                self._dirty = True

    def mouseDoubleClickEvent(self, e):
        x, y = self._gcell(e.position())
        line = self.screen.line_at(y)
        def word(cx):
            return line[cx].data.strip() and line[cx].data not in " \t()[]{}<>\"'`,;|"
        if not word(x):
            return
        a = x
        while a > 0 and word(a - 1):
            a -= 1
        b = x
        while b < self.screen.columns - 1 and word(b + 1):
            b += 1
        self._selection = ((a, y), (b, y))
        self.copy_selection()
        self._dirty = True

    # ------------------------------------------------------------------- tick
    def _toggle_cursor(self):
        self._cursor_on = not self._cursor_on
        self._dirty = True

    def _tick(self):
        if self.isVisible():
            self.update()

    # --------------------------------------------------------------------- GL
    def initializeGL(self):
        self._prog_persist = _program(VERT, PERSIST_FRAG)
        self._prog_crt = _program(VERT, CRT_FRAG)
        self._vao = GL.glGenVertexArrays(1)
        self._text_tex = GL.glGenTextures(1)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self._text_tex)
        for p, v in ((GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST), (GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST),
                     (GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE), (GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)):
            GL.glTexParameteri(GL.GL_TEXTURE_2D, p, v)
        self._u = {}
        for prog, names in ((self._prog_persist, ["u_text", "u_prev", "u_decay"]),
                            (self._prog_crt, ["u_accum", "u_res", "u_time", "u_dpr", "u_curv", "u_scan",
                                              "u_bloom", "u_noise", "u_flicker", "u_jitter", "u_mask",
                                              "u_bright", "u_contrast", "u_mono", "u_fx", "u_font", "u_bg"])):
            for n in names:
                self._u[(prog, n)] = GL.glGetUniformLocation(prog, n)
        self._gl_ready = True
        self.context().aboutToBeDestroyed.connect(self._cleanup_gl)

    def _cleanup_gl(self):
        if not self._gl_ready:
            return
        self.makeCurrent()
        self._delete_targets()
        GL.glDeleteTextures([self._text_tex])
        GL.glDeleteProgram(self._prog_persist)
        GL.glDeleteProgram(self._prog_crt)
        GL.glDeleteVertexArrays(1, [self._vao])
        self._gl_ready = False
        self.doneCurrent()

    def _delete_targets(self):
        if self._fbo[0]:
            GL.glDeleteFramebuffers(2, self._fbo)
            GL.glDeleteTextures(self._acc)
        self._fbo, self._acc = [0, 0], [0, 0]

    def _ensure_targets(self, w: int, h: int):
        if self._tex_size == (w, h) and self._fbo[0]:
            return
        self._delete_targets()
        levels = 1 + int(math.floor(math.log2(max(w, h))))
        fbos = GL.glGenFramebuffers(2)
        texs = GL.glGenTextures(2)
        self._fbo, self._acc = [int(fbos[0]), int(fbos[1])], [int(texs[0]), int(texs[1])]
        for i in range(2):
            GL.glBindTexture(GL.GL_TEXTURE_2D, self._acc[i])
            GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA16F, w, h, 0, GL.GL_RGBA, GL.GL_FLOAT, None)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAX_LEVEL, levels - 1)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR_MIPMAP_LINEAR)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)
            GL.glGenerateMipmap(GL.GL_TEXTURE_2D)
            GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, self._fbo[i])
            GL.glFramebufferTexture2D(GL.GL_FRAMEBUFFER, GL.GL_COLOR_ATTACHMENT0,
                                      GL.GL_TEXTURE_2D, self._acc[i], 0)
            st = GL.glCheckFramebufferStatus(GL.GL_FRAMEBUFFER)
            if st != GL.GL_FRAMEBUFFER_COMPLETE:
                raise RuntimeError(f"FBO incomplete: 0x{int(st):x}")
            GL.glViewport(0, 0, w, h)
            GL.glClearColor(0, 0, 0, 1)
            GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        self._tex_size = (w, h)

    def resizeGL(self, w, h):
        self._sync_dpr()
        self._relayout()

    def paintGL(self):
        if not self._gl_ready:
            return
        self._sync_dpr()
        if self._img is None:
            return
        now = time.monotonic()
        dt = min(0.1, now - self._last_frame)
        self._last_frame = now
        w, h = self._img.width(), self._img.height()
        self._ensure_targets(w, h)

        if self._dirty:
            self._dirty = False
            self.renderer.render(self._img, self.screen, self._origin, self._cursor_on,
                                 self._view_selection())
            GL.glBindTexture(GL.GL_TEXTURE_2D, self._text_tex)
            GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 4)
            ptr = self._img.constBits()
            GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA8, w, h, 0, GL.GL_RGBA,
                            GL.GL_UNSIGNED_BYTE, bytes(ptr))

        fx = self.settings.effects
        on = self.settings.effects_enabled
        persist = fx["persistence"] / 100.0 if on else 0.0
        half_life = 1.2 * persist * persist          # seconds
        decay = 0.5 ** (dt / half_life) if half_life > 1e-3 else 0.0

        GL.glBindVertexArray(self._vao)
        GL.glDisable(GL.GL_BLEND)

        # pass 1: persistence into accum[ping]
        src, dst = 1 - self._ping, self._ping
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, self._fbo[dst])
        GL.glViewport(0, 0, w, h)
        GL.glUseProgram(self._prog_persist)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self._text_tex)
        GL.glActiveTexture(GL.GL_TEXTURE1)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self._acc[src])
        P = self._prog_persist
        GL.glUniform1i(self._u[(P, "u_text")], 0)
        GL.glUniform1i(self._u[(P, "u_prev")], 1)
        GL.glUniform1f(self._u[(P, "u_decay")], decay)
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, 3)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self._acc[dst])
        GL.glGenerateMipmap(GL.GL_TEXTURE_2D)
        self._ping = src

        # pass 2: CRT to the widget's framebuffer
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, self.defaultFramebufferObject())
        GL.glViewport(0, 0, w, h)
        GL.glUseProgram(self._prog_crt)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL.GL_TEXTURE_2D, self._acc[dst])
        C = self._prog_crt
        th = self.theme
        u = self._u
        GL.glUniform1i(u[(C, "u_accum")], 0)
        GL.glUniform2f(u[(C, "u_res")], float(w), float(h))
        GL.glUniform1f(u[(C, "u_time")], float(now - self._t0))
        GL.glUniform1f(u[(C, "u_dpr")], float(self.devicePixelRatioF()))
        GL.glUniform1f(u[(C, "u_curv")], fx["curvature"] / 100.0 * CURV_MAX)
        GL.glUniform1f(u[(C, "u_scan")], fx["scanlines"] / 100.0)
        GL.glUniform1f(u[(C, "u_bloom")], fx["bloom"] / 100.0)
        GL.glUniform1f(u[(C, "u_noise")], fx["noise"] / 100.0)
        GL.glUniform1f(u[(C, "u_flicker")], fx["flicker"] / 100.0)
        GL.glUniform1f(u[(C, "u_jitter")], fx["jitter"] / 100.0)
        GL.glUniform1f(u[(C, "u_mask")], fx["mask"] / 100.0)
        GL.glUniform1f(u[(C, "u_bright")], fx["brightness"] / 100.0)
        GL.glUniform1f(u[(C, "u_contrast")], fx["contrast"] / 100.0)
        GL.glUniform1i(u[(C, "u_mono")], 1 if th["mono"] else 0)
        GL.glUniform1i(u[(C, "u_fx")], 1 if on else 0)
        GL.glUniform3f(u[(C, "u_font")], *th["font"])
        GL.glUniform3f(u[(C, "u_bg")], *th["bg"])
        GL.glDrawArrays(GL.GL_TRIANGLES, 0, 3)
        GL.glBindVertexArray(0)
