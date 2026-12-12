# CoolPyTerm

A retro CRT terminal for SSH and local shells, in amber, green, paper-white and DOS black/blue. The text is rendered by pyte and post-processed on the GPU: phosphor persistence, bloom, barrel curvature, scanlines, shadow mask, static, flicker and sync jitter. It runs on Linux, Windows and macOS.

It's built for console games (angband, nethack, DOS-era tools under `cmd.exe`) and for SSH sessions you'd like to look like 1987.

![Angband title screen in amber with the black level raised](https://raw.githubusercontent.com/scottpeterman/coolpyterm/main/docs/screenshots/amber_angband_title.png)

| | |
|---|---|
| ![Angband in town, DOS black theme](https://raw.githubusercontent.com/scottpeterman/coolpyterm/main/docs/screenshots/dos_black_angband_town.png) | ![Shell in the DOS blue theme](https://raw.githubusercontent.com/scottpeterman/coolpyterm/main/docs/screenshots/dos_blue_shell.png) |
| ![htop in the green phosphor theme](https://raw.githubusercontent.com/scottpeterman/coolpyterm/main/docs/screenshots/green_htop.png) | ![Brightness (black level) at 20, 60 and 85](https://raw.githubusercontent.com/scottpeterman/coolpyterm/main/docs/screenshots/brightness_levels.png) |

## Install

```
pip install coolpyterm
```

On Windows, `pywinpty` (ConPTY) is installed automatically for local shells.

## Run

```
coolpyterm                       # local shell
coolpyterm core1                 # open a saved session by name
coolpyterm admin@10.1.1.1:2222   # ad-hoc SSH
python -m coolpyterm.cpt         # same as coolpyterm (0.2.x launch command)
```

For angband, use a local session with the shell command `angband -mgcu`.

## Themes

| Theme | Shortcut | Notes |
|---|---|---|
| Amber (P3) | Ctrl+Shift+1 | Mono: colours become intensity, tinted amber |
| Green (P1) | Ctrl+Shift+2 | Mono |
| Paper White (P4) | Ctrl+Shift+3 | Mono |
| DOS (black) | Ctrl+Shift+4 | CGA palette |
| DOS (blue) | Ctrl+Shift+5 | CGA palette, blue background |

Mono themes use true luminance for backgrounds and lift dim foregrounds, so dithered art and colour-block UIs keep their contrast. Apps that reprogram the palette (OSC 4, e.g. angband) are honoured in every theme. Each session can override the global theme.

## CRT controls

View > CRT Effects… changes everything live. Ctrl+Shift+E toggles all effects.

| Control | What it does |
|---|---|
| Brightness (black level) | Lifts the raster, so the whole screen glows in the phosphor colour (amber background) |
| Contrast | Gain on the text and drawn content |
| Phosphor persistence | Afterglow; at 100 it takes about 1.2 s to fade to half brightness |
| Bloom / glow | Halo around bright text, spilling onto the bezel |
| Scanlines, RGB shadow mask | Raster structure |
| Static noise, Flicker, Horizontal sync jitter | Analog misbehaviour: rolling bar, tear band |
| Screen curvature | Barrel distortion. Mouse selection follows the curve |

## Sessions and SSH

- Session > Session Manager (Ctrl+Shift+O) saves SSH and local-shell sessions. Quick Connect is Ctrl+Shift+N.
- Key auth is the default (`~/.ssh/id_*` or a per-session key file). The SSH agent is never used.
- If the key is refused you're prompted for a password. "Password auth" on a session prompts up front. Passwords are never saved.
- Unknown host keys are accepted, saved to CoolPyTerm's own `known_hosts`, and the fingerprint is printed in the terminal.
- paramiko is pinned to 4.0.0 for compatibility with older network gear.

## Keys

| Key | Action |
|---|---|
| Ctrl+Shift+T | New local shell |
| Ctrl+Shift+D / W | Duplicate / close tab |
| Ctrl+Shift+= / - | Font size |
| F11 or Ctrl+Shift+F | True full screen: no frame, menu or tabs, and the mouse pointer hides while you type. Press again to restore. The OS's own full-screen control (the ChromeOS full-screen key, the macOS green button) does the same |
| Ctrl+Shift+M | Hide / show menu and tabs (windowed) |
| Ctrl+PgUp / PgDn | Previous / next tab (works in full screen) |
| Ctrl+Shift+C / V | Copy / paste (Cmd+C / V on macOS) |
| Wheel, Shift+PgUp / PgDn | Scrollback (3 lines per notch, trackpads scroll smoothly). A `[offset/total]` tag and a thin rail appear while scrolled back; output keeps arriving underneath without moving the view |
| Shift+Home / End | Top of scrollback / back to live. Typing or pasting also returns to live |
| Wheel in full-screen apps | less, man, vim, htop: sends Up/Down, since the alternate screen has no scrollback |

Selecting text copies it. Middle-click pastes. Double-click selects a word.

## Fonts

For the authentic look, install the PxPlus / Px437 fonts from the [Oldschool PC Font Pack](https://int10h.org/oldschool-pc-fonts/) (CC BY-SA), e.g. `PxPlus IBM VGA 8x16`, and pick one under View > Font.

## How it works

1. **Emulation.** pyte, extended in `TermScreen`/`TermStream` with the alternate screen (1049/1047/47), REP, SU/SD, CBT/CHT, OSC 4/104 palette changes and 256-colour index tracking. Unsupported sequences are swallowed per handler, so they can't break the parser.
2. **Text pass.** The screen is painted into a QImage at physical resolution with QPainter, only when it changes.
3. **Persistence pass.** `accum = max(text, prev * decay)` into ping-ponged RGBA16F framebuffers, with mipmaps generated for bloom.
4. **CRT pass.** A single fragment shader (OpenGL 3.3 core): curvature, bloom from mip taps, mono tint, black level and contrast, scanlines, mask, noise, flicker, jitter, vignette, edge glow.

Settings and sessions are JSON in `~/.config/coolpyterm/` (Linux), `~/Library/Application Support/coolpyterm/` (macOS) or `%APPDATA%\coolpyterm\` (Windows).

## Limits

- No mouse reporting (pyte), sixel, or DEC double-width/height lines.
- Needs OpenGL 3.3. Mesa llvmpipe works if there's no GPU.

## Development

```
git clone https://github.com/scottpeterman/coolpyterm
cd coolpyterm
pip install -e .
```

`test/compare.py` replays recorded program output into CoolPyTerm's emulator and into tmux and diffs the screens. `test/screenshots.py` regenerates the images above. See `README-Claude-Sandbox.md` for headless setup.

## License

GPL-3.0-or-later. Inspired by [cool-retro-term](https://github.com/Swordfish90/cool-retro-term).
