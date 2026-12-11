# Changelog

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
