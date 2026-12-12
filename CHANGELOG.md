# Changelog

## Unreleased

- **Scrollback rewrite:** the view is now a window onto history instead of pyte's page swapping, so it scrolls by line (3 per wheel notch, smooth on trackpads) and stays put while output arrives. Typing or pasting returns to live.
- Scrolled-back position shows as a tmux-style `[offset/total]` tag and a thin rail in the margin, drawn through the CRT pipeline.
- Shift+Home / Shift+End jump to the top of scrollback / back to live.
- Only lines that scroll off the top of the primary screen go to history (xterm rule): vim/less/tmux scroll regions and the alternate screen no longer fill it with junk. `clear` (ED 3) empties it.
- In full-screen apps (less, man, vim, htop) the wheel sends Up/Down.
- Selections stay on their text while scrolling and while output arrives, and can be made in history.
- Fixed: on HiDPI and fractional-scaling displays (ChromeOS, a second monitor) the first frame used the wrong pixel ratio, so the picture didn't fill the window and the grid changed on the first resize. The font and grid now re-scale whenever the ratio changes.

## 0.3.1

- F11 or Ctrl+Shift+F (for keyboards without F-keys, e.g. Chromebooks) is now true full screen: it hides the window frame, menu bar and tab bar, hides the mouse pointer while typing (it returns when the mouse moves), and restores the previous layout on exit. Full screen started by the OS (the ChromeOS full-screen key, the macOS green button) gets the same treatment.
- Fixed: hiding the menu bar (Ctrl+Shift+M) disabled every menu shortcut on Linux, including the one to show it again.
- Ctrl+PgUp / Ctrl+PgDn switch tabs, including in full screen.

## 0.3.0

Complete rewrite.

- **Toolkit:** moved from PyQt6 to PySide6. Upgrading from 0.2.x with `pip install -U` installs PySide6, and PyQt6 can be uninstalled if nothing else uses it.
- **Rendering:** new GPU pipeline: phosphor persistence (frame-rate independent), mip-based bloom, curvature, scanlines, shadow mask, static, flicker with a rolling bar, sync jitter with a tear band, vignette and bezel glow.
- **CRT controls:** separate Brightness (black level) and Contrast.
- **Themes:** Amber, Green, Paper White, DOS black, DOS blue (CGA palette).
- **Emulation:** alternate screen, REP/SU/SD/CBT/CHT, OSC 4/104 palette support, 256-colour index tracking, and an unsupported sequence no longer breaks the parser.
- **Sessions:** saved SSH and local-shell sessions, quick connect, tabs, per-session theme.
- **SSH:** key auth by default, never uses the agent, password prompt fallback, own `known_hosts`, paramiko pinned to 4.0.0.
- **Windows:** local shells via ConPTY (pywinpty).
- **Compatibility:** `python -m coolpyterm.cpt` still launches the app.
- **Config:** settings now live in `~/.config/coolpyterm/` (or the OS equivalent).
