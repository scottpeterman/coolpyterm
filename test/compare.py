"""Replay recorded bytes into coolpyterm TermScreen and into tmux; diff the text."""
import os, sys, subprocess, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from coolpyterm.emulator import TermScreen, Feeder
path, cols, rows = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
data = open(path, "rb").read()
scr = TermScreen(cols, rows); f = Feeder(scr)
for i in range(0, len(data), 4096): f.feed(data[i:i+4096])
ours = [l.rstrip() for l in scr.display]
sess = "cmp%d" % os.getpid()
subprocess.run(["tmux", "new-session", "-d", "-s", sess, "-x", str(cols), "-y", str(rows), f"stty raw -echo; cat {path}; sleep 30"], check=True)
time.sleep(2)
ref = subprocess.run(["tmux", "capture-pane", "-p", "-t", sess], capture_output=True, text=True).stdout.split("\n")[:rows]
subprocess.run(["tmux", "kill-session", "-t", sess])
ref = [l.rstrip() for l in ref] + [""] * (rows - len(ref))
bad = [i for i in range(rows) if ours[i] != ref[i]]
print(f"{path}: {len(bad)}/{rows} rows differ")
for i in bad[:6]:
    print(f"  row {i}\n    tmux: {ref[i][:110]!r}\n    ours: {ours[i][:110]!r}")
