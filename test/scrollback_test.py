import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from coolpyterm.emulator import TermScreen, Feeder, selection_text

def row(s, y): return "".join(s.view_line(y)[x].data for x in range(s.columns)).rstrip()

s = TermScreen(40, 10, history=100); f = Feeder(s)
f.feed("".join(f"line {i}\r\n" for i in range(30)))
assert s.history_len == 21, s.history_len           # 30 lines + prompt row, 10 rows
assert row(s, 0) == "line 21"
# scroll back 5, then output arrives: view must stay on same text
assert s.scroll_view(5) and row(s, 0) == "line 16"
f.feed("more 1\r\nmore 2\r\n")
assert row(s, 0) == "line 16" and s.view_offset == 7, (row(s, 0), s.view_offset)
# selection in global coords survives more output
g = s.view_base
f.feed("more 3\r\n")
assert selection_text(s, ((0, g), (6, g + 1))) == "line 16\nline 17"
# clamp at top
s.scroll_view(10_000); assert row(s, 0) == "line 0" and s.view_offset == s.history_len
s.scroll_to(0); assert not s.scrolled_back
# scroll region (vim/less style, top != 0) must not leak into history
n = s.history_len
f.feed("\x1b[3;8r\x1b[8;1H" + "x\r\n" * 20 + "\x1b[r")
assert s.history_len == n, (s.history_len, n)
# alt screen must not add history; entering it resets the view
s.scroll_view(3)
f.feed("\x1b[?1049h"); assert s.view_offset == 0 and s.in_alt_screen
f.feed("y\r\n" * 30); assert s.history_len == n
assert not s.scroll_view(3)
f.feed("\x1b[?1049l"); assert s.history_len == n
# ED3 clears scrollback
s.scroll_view(2); f.feed("\x1b[3J"); assert s.history_len == 0 and s.view_offset == 0
# history cap: anchored view clamps to oldest line as lines fall off
f.feed("".join(f"cap {i}\r\n" for i in range(150)))
assert s.history_len == 100
s.scroll_view(100); f.feed("z\r\n" * 5); assert s.view_offset == 100
# resize resets the view and shrinking pushes rows into history
s.resize(5, 40); assert s.view_offset == 0
# history line wider than new width / narrower: rendering reads defaults
s.resize(5, 80); s.scroll_view(1); assert len(row(s, 0)) <= 80
print("ok")
