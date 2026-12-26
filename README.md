# PodSight

Live thumbnail previews for multiboxing EVE Online on Linux (formerly *EVE-O Preview for Linux*). Inspired by [EVE-O Preview](https://github.com/Phrynohyas/eve-o-preview) for Windows, written in Python with GTK3 and `libwnck`. Works on X11 and on Wayland via XWayland, with optional `gtk-layer-shell` overlays on compositors that support it.

[![CI](https://github.com/arsin305/podsight/actions/workflows/ci.yml/badge.svg)](https://github.com/arsin305/podsight/actions/workflows/ci.yml)
![Python 3.8+](https://img.shields.io/badge/python-3.8+-blue.svg)
![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)
![Platform: Linux](https://img.shields.io/badge/platform-Linux-orange.svg)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-Support-FF5E5B?logo=ko-fi&logoColor=white)](https://ko-fi.com/U7U31XQGE8)

[![Watch the demo](https://img.youtube.com/vi/tEMvtQaRbco/maxresdefault.jpg)](https://www.youtube.com/watch?v=tEMvtQaRbco)
*Click the image to [watch the walkthrough on YouTube](https://www.youtube.com/watch?v=tEMvtQaRbco).*

## What it does

- Live thumbnails for every running EVE client, scaled server-side via XComposite + XRender (10, 15, 25, or 30 FPS)
- Click a thumbnail to focus that client; Ctrl+click to minimize it
- Focus-switching hotkeys (`Ctrl+Alt+Left/Right` to cycle, `Ctrl+Alt+1-9` to jump directly, with optional per-character pinned slots by clicking any client row's hotkey badge; focus only, never broadcasts input)
- Drag to move thumbnails, middle-click to pin/unpin, optional 32 px grid and edge snapping, and saved layout profiles
- Hover zoom, character name overlay, configurable active client border color and width, and optional hide-active-client toggle
- Optional system tray icon (`libayatana-appindicator`) with close-to-tray and start-in-tray options
- Wayland overlay support via `gtk-layer-shell` on KDE Plasma, Sway, Hyprland, and other wlroots compositors

## Screenshots

| Active client border highlight | Dual-client management window |
|---|---|
| ![Active border](screenshots/dual-client-active-screen-border.png) | ![Dual client](screenshots/dual-client.png) |

<details>
<summary>More screenshots (settings, tray, single client)</summary>

| Display settings | Behavior settings |
|---|---|
| ![Display settings](screenshots/settings.png) | ![Behavior settings](screenshots/behavior.png) |

| Single client preview | Session status & system tray |
|---|---|
| ![Single client](screenshots/single-client.png) | ![Client monitor](screenshots/client-monitor.png)<br>![Tray menu](screenshots/tray.png) |

</details>

## Requirements

- Linux with X11, or Wayland + XWayland
- Python 3.8+, PyGObject, GTK 3, and `libwnck` 3 (no pip dependencies)
- Optional: `wmctrl` and `xdotool` (click-to-focus reliability), `gtk-layer-shell` (overlay above fullscreen clients on KDE/wlroots), `libayatana-appindicator` (system tray)

Tested on Fedora 45 (KDE Plasma 6 Wayland + `gtk-layer-shell`) and Ubuntu 26.04 (GNOME Wayland via XWayland) with EVE Online through Steam/Proton.

## Install

### 1. System packages

**Fedora / RHEL** (on immutable variants like Bazzite, Silverblue, or Kinoite, replace `sudo dnf install` with `rpm-ostree install`)
```bash
sudo dnf install python3 python3-gobject gtk3 libwnck3

# Optional (recommended)
sudo dnf install wmctrl xdotool gtk-layer-shell libayatana-appindicator-gtk3
```

**Ubuntu / Debian**
```bash
sudo apt install python3 python3-gi gir1.2-gtk-3.0 gir1.2-wnck-3.0

# Optional (recommended)
sudo apt install wmctrl xdotool gir1.2-ayatanaappindicator3-0.1

# Only needed on KDE/wlroots Wayland (GNOME Mutter does not support layer-shell)
sudo apt install gir1.2-gtklayershell-0.1
```

**Arch Linux**
```bash
sudo pacman -S python python-gobject gtk3 libwnck3

# Optional (recommended)
sudo pacman -S wmctrl xdotool gtk-layer-shell libayatana-appindicator
```

### 2. Install PodSight

**Prebuilt packages (recommended):** download the latest `.deb`, `.rpm`, or `.AppImage` (with `SHA256SUMS.txt`) from [GitHub Releases](https://github.com/arsin305/podsight/releases):
```bash
# Debian / Ubuntu
sudo apt install ./podsight_*_all.deb

# Fedora / RHEL
sudo dnf install ./podsight-*.noarch.rpm

# Portable AppImage (uses host Python 3, GTK 3, and libwnck)
chmod +x PodSight-*-x86_64.AppImage
./PodSight-*-x86_64.AppImage
```

**Per-user install from source (no `sudo`):**
```bash
git clone https://github.com/arsin305/podsight.git
cd podsight
./install.sh
```

`install.sh` respects `XDG_DATA_HOME` (default `~/.local/share/podsight/`), adds a desktop menu entry and icon, and creates `~/.local/bin/podsight` (menu launches log to `$XDG_STATE_HOME/podsight/podsight.log`). Remove everything with `./uninstall.sh`.

**Build native packages or AppImage from a checkout:**
```bash
./packaging/deb/build-deb.sh            # Debian / Ubuntu (.deb -> dist/)
./packaging/rpm/build-rpm.sh            # Fedora / RHEL (.rpm -> dist/, needs rpm-build)
./packaging/appimage/build-appimage.sh  # AppImage (-> dist/, needs appimagetool)
# Arch Linux: build with packaging/arch/PKGBUILD (makepkg)
```

To run straight from the checkout without installing:

```bash
python3 podsight.py
```

## Controls

| Action | Input |
|---|---|
| Focus client | Left-click thumbnail |
| Move thumbnail | Left-drag or right-drag |
| Minimize client | Ctrl + Left-click thumbnail |
| Pin / unpin thumbnail | Middle-click thumbnail |
| Zoom thumbnail | Hover (when enabled) |
| Next / previous client | `Ctrl+Alt+Right` / `Ctrl+Alt+Left` |
| Focus client 1-9 | `Ctrl+Alt+1` through `Ctrl+Alt+9` |

## Configuration

Settings live in `$XDG_CONFIG_HOME/podsight/config.json` (defaults to `~/.config/podsight/config.json`, migrated automatically from `eve-o-preview-linux/config.json` on first run) and can be changed from the gear icon in the management window. Display and behavior changes (including overlays, hotkey labels, opacity, active border color and width, and always-on-top) apply live on both X11/XWayland and Wayland layer-shell.

| Setting | Default | Notes |
|---|---|---|
| Thumbnail size | 320 x 200 px | Width and height per preview |
| Opacity | 0.95 | 0.2 to 1.0 |
| Always on top | On | Keep thumbnails above other windows |
| Hide active client | Off | Hide the thumbnail for the focused client |
| Character name overlay | On | Show character name at the top of each thumbnail |
| Zoom on hover | On | Enlarge thumbnail on mouseover (default 1.25x) |
| Refresh rate | 10 FPS | 10, 15, 25, or 30 FPS |
| Active border color | `#00FF00` | Hex color for the active client border |
| Active border width | 4 px | 1 to 12 px |
| Close to tray / Start in tray | Off | Requires `libayatana-appindicator` |
| Client-switching hotkeys | On | `Ctrl+Alt` arrows and 1-9 (click a row's hotkey badge to pin a character to a fixed slot) |
| Snap to grid / Edge snapping | Off | 32 px grid and flush thumbnail edges |

## How it works

EVE Online runs under Wine/Proton, so its windows are XWayland windows even on a Wayland desktop. PodSight discovers clients through `libwnck` (matching `EVE - <Character>` titles and process command lines while filtering out the launcher) and captures them using `XComposite` + `XRender`. Scaling happens on the X server so only thumbnail-sized frames (~250 KB) cross the socket instead of full-resolution frames (~8 MB). If those extensions are unavailable, capture falls back to `Gdk.pixbuf_get_from_window()`.

On Wayland compositors that implement `zwlr_layer_shell_v1` (KDE Plasma, Sway, Hyprland), thumbnails render inside a single shared `GDK_BACKEND=wayland` layer-shell OVERLAY helper daemon over length-prefixed binary RGB frames with per-monitor output mapping (`GtkLayerShell.set_monitor`), keeping them above fullscreen EVE windows with minimal overhead. On KDE Plasma 6 Wayland, window activation uses KWin's D-Bus Scripting API natively so layer-shell clicks stay focused reliably. On X11 and GNOME Wayland (Mutter does not implement layer-shell), thumbnails render as always-on-top X11/XWayland windows.

For a deeper look at the modules, see [CODE_WALKTHROUGH.md](CODE_WALKTHROUGH.md).

## Performance and debugging

Measured on Ubuntu GNOME (2 clients at 15 FPS): ~1 to 2 ms capture avg, ~73 to 78 MB total RSS. Measured on Fedora KDE (3 clients at 25 FPS): ~2 to 3 ms capture avg, shared helper daemon with combined `rss=`, `helpers=`, and `total=` reporting via `--stats`.

```bash
python3 podsight.py --version             # print version and exit
python3 podsight.py --help                # show CLI flags and exit
python3 podsight.py --debug               # per-frame capture diagnostics
python3 podsight.py --stats               # FPS, capture latency, and total RSS every 5 s
PODSIGHT_IPC_DEBUG=1 python3 podsight.py  # trace layer-shell IPC messages
```

## Troubleshooting

- **Thumbnails not showing up:** Make sure the character is loaded past character select (title resolves to `EVE - CharacterName`) and check `ps aux | grep exefile`.
- **Click-to-focus not switching windows:** On KDE Plasma 6 Wayland, check that `[click] kwin_dbus=True` appears in terminal output. On GNOME, wlroots, or X11, install `wmctrl` and `xdotool`, then watch `[click]` lines in terminal output to see which strategy ran.
- **Thumbnails behind EVE on Wayland:** On KDE Plasma, Sway, or Hyprland, install `gtk-layer-shell`. On GNOME Wayland (Mutter), run EVE in **Fixed Window** (borderless) or **Windowed** mode rather than exclusive fullscreen.
- **Black thumbnails:** Check that startup logs say `Server-side capture active (XComposite + XRender)` and that GPU/Mesa drivers are current.

## Contributing and issues

Bug reports and PRs are welcome at [github.com/arsin305/podsight/issues](https://github.com/arsin305/podsight/issues). See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, test commands, and pull request guidelines, [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) for community expectations, [SECURITY.md](SECURITY.md) to report security issues privately, and [ACCESSIBILITY.md](ACCESSIBILITY.md) for accessibility information.

Run the offline checks before opening a PR:

```bash
python3 -m py_compile podsight.py podsight_pkg/*.py tests/*.py
python3 -m unittest discover -s tests -v
```

## Disclaimer & License

Unofficial community tool, not affiliated with or endorsed by CCP Games. EVE Online is a registered trademark of CCP hf. PodSight only displays window previews and switches window focus; it does not read game memory, modify files, or broadcast input. You are responsible for compliance with CCP's EULA and Third Party Policy.

MIT License. See [LICENSE](LICENSE).
