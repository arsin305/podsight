# PodSight Code Notes

Notes on how PodSight is put together for anyone reading or modifying the codebase.

## Overview

PodSight is a **live window-preview tool** for [EVE Online](https://www.eveonline.com/) players who multibox (run multiple game clients simultaneously). It creates small, floating, live-updating thumbnail windows (one per EVE client) so you can monitor all your characters at a glance. Clicking a thumbnail brings that client into focus.

It is an independent Linux implementation (not a port of the Windows EVE-O Preview) and handles the extra complexity of X11, Wayland, XWayland, Wine/Proton, and KDE Plasma / GNOME.

### User-Facing Features

- **Live thumbnails:** server-side scaled capture at 10-30 FPS in floating overlay windows
- **Click to focus:** left-click a thumbnail to switch to that EVE client
- **Drag to reposition:** left-drag or right-drag; positions persist across sessions
- **Ctrl+Click to minimize** the corresponding client
- **Zoom on hover** with configurable factor
- **Active client highlight:** configurable border color and width (1 to 12 px) on the focused client's thumbnail
- **System tray:** Show/Hide menu, optional close-to-tray and start-in-tray
- **Hotkey switching:** Ctrl+Alt+arrows cycle clients, Ctrl+Alt+1-9 jump directly, with clickable per-character pinned slots (focus only, never input)
- **Pins, snapping, layouts:** middle-click pin, live 32 px grid + edge magnetism, named layout profiles
- **Settings dialog:** size, opacity, FPS, border color and width, behavior toggles

## Architecture Overview

```
┌───────────────────────────────────────────────────────────┐
│                 podsight.py: entry point                  │
│  imports platform FIRST (env setup), sets prgname/icon,   │
│  wires tray + delete-event, starts Wnck + GTK main loop   │
└──────────────────────────┬────────────────────────────────┘
                           │
                           ▼
┌───────────────────────────────────────────────────────────┐
│                     app.EVEOPreview                       │
│               Main management window (GTK)                │
│  • Detects EVE clients via Wnck signals + title watchers  │
│  • Creates/destroys one ThumbnailWindow per client        │
│  • Tracks the active window, drives border highlights     │
│  • Hosts SettingsDialog                                   │
└──────────────┬────────────────────────────────────────────┘
               │  one per detected EVE client
               ▼
┌───────────────────────────────────────────────────────────┐
│                 thumbnail.ThumbnailWindow                 │
│  • Capture tick (GLib timer, PRIORITY_LOW)                │
│  • capture.grab_scaled() fast path                        │
│  • Legacy Gdk fallback + Wine child-XID rebinding         │
│  • Click / drag / hover-zoom input                        │
│  • Delegates display to _LayerShellDisplay on Wayland     │
└───────┬──────────────────────────────┬────────────────────┘
        │ every frame                  │ Wayland only
        ▼                              ▼
┌──────────────────────┐   ┌───────────────────────────────┐
│    capture (module)  │   │  layer_shell._LayerShellDaemon│
│ XComposite + XRender │   │  single shared Wayland helper │
│ server-side scaling  │   │  binary RGB frame IPC + replay│
└──────────────────────┘   │  (GDK_BACKEND=wayland,        │
                           │   gtk-layer-shell OVERLAY)    │
                           └───────────────────────────────┘

Supporting modules: platform (env/gi/X11 ctypes), config (XDG settings +
migration), stats (--stats counters + helper RSS), tray (StatusNotifier icon).
```

### Why the Shared Subprocess Architecture (Wayland)?

The main process **must** use the X11 GDK backend because `Wnck` (window enumeration) only works on X11. On Wayland, X11 windows cannot reliably float above fullscreen XWayland surfaces. Instead of spawning one helper process per thumbnail, PodSight runs a single shared child process (`_LayerShellDaemon`) under `GDK_BACKEND=wayland` with **gtk-layer-shell**, hosting every active thumbnail as an OVERLAY window keyed by XID. Frames travel as length-prefixed raw RGB/RGBA binary messages (`BINFRAME`) with per-XID coalescing (stale frames are overwritten rather than queued) and automatic state replay if the helper restarts unexpectedly.

### Why Server-Side Capture?

The original implementation called `Gdk.pixbuf_get_from_window()` per frame per client: a synchronous `XGetImage` that copies the **full window** (~8 MB at 1080p+) over the X socket, then CPU-scales it. Measured cost: ~30 ms per capture; three clients saturated the GLib main loop at ~10 fps each.

The current pipeline (`capture.py`):

1. `XCompositeRedirectWindow` (once per window) + `XCompositeNameWindowPixmap`: a server-side reference to the window's offscreen backing, no pixels copied
2. `XRenderSetPictureTransform` + `XRenderComposite`: the X server scales down to thumbnail size (GPU-accelerated under XWayland/glamor)
3. `XGetImage` on the **small** destination pixmap: only ~250 KB crosses the socket
4. Byte-swizzle BGRX to RGB using Python slice assignment (C speed) directly into raw bytes (`grab_scaled_rgb()` for layer-shell binary IPC) or a `GdkPixbuf` (`grab_scaled()` for X11/XWayland)

Measured result: ~1 to 3 ms per capture, 15 to 25 fps locked across multiple clients, and low flat RSS (~73 to 78 MB on Ubuntu GNOME; one shared helper instead of one per client on KDE Wayland).

## Package Layout

```
podsight/
├── podsight.py                 entry point + early CLI flags (~140)
├── install.sh / uninstall.sh   per-user XDG installer/uninstaller
├── assets/                     icon (SVG), .desktop template, AppStream metainfo
├── packaging/
│   ├── podsight-launcher.sh    shared /usr/bin/podsight wrapper for system packages
│   ├── deb/build-deb.sh        Debian/Ubuntu noarch .deb builder
│   ├── rpm/                    Fedora/RHEL noarch .spec + build-rpm.sh
│   ├── arch/PKGBUILD           Arch Linux / AUR package definition
│   └── appimage/               thin AppImage AppRun + build-appimage.sh
├── tests/                      stdlib unittest suite (offline checks)
└── podsight_pkg/
    ├── __init__.py             version string
    ├── platform.py             env + gi init, distro hints, KWin/X11    (~565)
    ├── capture.py              XComposite/XRender capture + LRU cache   (~410)
    ├── layer_shell.py          shared Wayland daemon + binary IPC       (~1265)
    ├── config.py               XDG settings load/save + migration       (~80)
    ├── stats.py                --stats counters + combined RSS          (~130)
    ├── thumbnail.py            per-client preview + X11/LS parity       (~1080)
    ├── app.py                  detection, layouts, hotkeys, main UI     (~1020)
    ├── settings_dialog.py      settings UI                              (~495)
    ├── tray.py                 StatusNotifier tray icon                 (~65)
    └── hotkeys.py              XGrabKey client switching                (~185)
```

## Module Breakdown

### `podsight.py`: entry point

`handle_early_cli()` processes `-h`/`--help` and `-V`/`--version` before importing `platform` or `gi`, so CLI metadata flags run headless with zero startup banners. After that, the **import order is a contract**: `from podsight_pkg import platform` must be the first package import, because `platform` sets `GDK_BACKEND` *before* gi loads GTK. Then `main()`:

- `GLib.set_prgname("podsight")` + `Gdk.set_program_class("podsight")`: makes `WM_CLASS = "podsight","podsight"` so Plasma's task manager matches the `.desktop` file (its `StartupWMClass=podsight`)
- `Gtk.Window.set_default_icon_name("podsight")`: every window advertises the themed icon (titlebar/taskbar)
- Creates the tray if available; wires `delete-event` so closing hides to tray only when the `close_to_tray` setting is on; `destroy` still quits
- Re-asserts keep-above on `map` and on a 4 s timer (a `window-state-event` handler would feed back into itself and freeze the UI on alt-tab)
- Shuts down the shared layer-shell daemon cleanly in `finally` on exit

### `platform.py`: environment, gi, X11 helpers

Import side effects, in order: Wayland session detection (forces `GDK_BACKEND=x11`; EVE runs via XWayland so capture works), a subprocess probe for `gtk-layer-shell` (tested under `GDK_BACKEND=wayland` with `GtkLayerShell.is_supported()` so GNOME Mutter is accurately rejected), then `gi.require_version` for Gtk/Wnck/GdkX11 with a friendly error naming the `dnf`/`rpm-ostree`/`apt`/`pacman` packages.

Also owns: CLI flags (`--debug`, IPC debug env vars), `SELF_PID`/`SCRIPT_BASENAME` (self-window exclusion, from `argv[0]`, since `__file__` would name the module), `is_ostree_fedora()` for atomic Fedora hints, the shared `Display*`-keyed X11 error handler registry (`register_x_error_handler`), and the ctypes Xlib helpers:

- `_net_activate_window(xid)`: sends `_NET_ACTIVE_WINDOW` with source=1 (direct user action), which KWin honors despite focus-stealing prevention; re-maps withdrawn windows first; falls through `XSetInputFocus` and `WM_TAKE_FOCUS`
- `_kwin_activate_window(title, pid)`: on KDE Plasma 6 Wayland, runs a short-lived script via `org.kde.KWin /Scripting` over `Gio` session D-Bus to unminimize and set `workspace.activeWindow` natively (bypassing XWayland focus-stealing rejection after layer-shell clicks); cached as unavailable on non-KWin desktops
- `_get_child_xids(parent)`: `XQueryTree`, used for the Wine "Fixed Window" case below

### `capture.py`: server-side capture

Stateless module API: `capture.AVAILABLE`, `grab_scaled_rgb(xid, src_w, src_h, dst_w, dst_h) -> (w, h, rowstride, bytes) | None`, `grab_scaled(...) -> GdkPixbuf | None`, `forget(xid)`, and `clear_dst_cache()`.

Details worth knowing before touching it:

- **Own display connection** registered with `platform.register_x_error_handler()` (shared across modules so `XSetErrorHandler` hooks never overwrite each other). A window can be destroyed between our request and the server processing it; `BadWindow`/`BadDrawable` set a flag instead of killing the process. The flag is checked after `XGetImage` (the only round trip, which surfaces earlier async errors).
- **Caches:** redirected-XID set and per-XID `XRenderPictFormat` (cleared by `forget(xid)` on window close), plus a bounded LRU cache (`_DST_CACHE_MAX = 4`) of destination pixmap+picture pairs that frees evicted server resources. Per-frame resources (named pixmap, source picture, XImage) are freed in a `finally`.
- **Channel-order gotcha:** `XGetImage` on a *pixmap* reports zero RGB masks (masks come from a visual). Since the destination is always `PictStandardRGB24`, the default layout is BGRX little-endian; nonzero masks override.
- **Contract:** any failure returns `None`; the caller's legacy path then runs. Never raise across this boundary.

### `thumbnail.py`: per-client preview

One `Gtk.Window` per client (type hint UTILITY, skip-taskbar/pager, so thumbnails deliberately do not appear in the task manager). The capture tick runs on a `GLib` timer at **`PRIORITY_LOW`** so frame updates always yield to input events and IPC callbacks; this is what keeps the UI responsive with many clients. Hidden thumbnails skip capture work completely until shown again.

Tick order: hidden -> skip; minimized or not viewable -> cached icon fallback (scaled once per target size); in layer-shell mode, `capture.grab_scaled_rgb()` streams raw RGB directly to the daemon without creating an intermediate `GdkPixbuf`; in X11/XWayland mode, `capture.grab_scaled()`; on `None`, legacy `Gdk.pixbuf_get_from_window` + `scale_simple`. If the legacy path also yields nothing, the window may be a Wine **Fixed Window** whose content renders into a *child* XID: `_try_bind_child()` (rate-limited to once per second) walks `XQueryTree` children and rebinds capture to the topmost child with a real size.

Also here: click/drag state machine (`set_accept_focus(False)` so thumbnails never steal keyboard focus or disrupt Alt-Tab, click-vs-drag threshold, Ctrl+click minimize on release across both paths), X11/XWayland `configure-event` drag-settle snapping + debounced position saves, unified `activate_client()` focus cascade, escaped live character-name overlays (`extract_char_name()` + `GLib.markup_escape_text()`), reusable single `CssProvider` for configurable border color and width (`clamp_border_width()`), hover zoom with pixbuf rescaling before GTK window shrink, `apply_opacity()`, `set_always_on_top()`, and full cleanup in `_cleanup_resources()`.

### `layer_shell.py`: shared Wayland OVERLAY daemon

`_LAYER_SHELL_HELPER` is a Python script run once per app session by `_LayerShellDaemon` under `GDK_BACKEND=wayland`. Each `_LayerShellDisplay` registers an XID-keyed OVERLAY window inside that shared helper. Control messages (`ADD`, `REMOVE`, `POS`, `SIZE`, `ACTIVE`, `OPACITY`, `TITLE`, `HOTKEY`, `PINNED`, `SNAP`, `RECTS`, `SHOW`, `HIDE`, `QUIT`) and length-prefixed binary frames (`BINFRAME`) flow over `stdin.buffer`; `_ProcSession` coalesces frames per XID in fair round-robin order so stale frames drop without starving siblings. Multi-monitor positions translate global coordinates to output-local margins via `Gdk.Monitor` geometry and `GtkLayerShell.set_monitor()`, deferring monitor switches until drag release so pointer grabs stay intact. Events (`CLICK`, `CTRL_CLICK`, `MCLICK`, `ENTER`, `LEAVE`, `POS`, `DRAGEND`) return over `stdout` and dispatch at `GLib.PRIORITY_HIGH`. Opacity uses an RGBA visual and `Gtk.Overlay.set_opacity()`. If the helper exits unexpectedly, `_LayerShellDaemon` restarts it with rate limiting and replays cached state for every active display.

### `app.py`: detection + management window

Client discovery is deliberately conservative (a wrong match once caused multi-client hangs):

1. Reject our own windows (`SELF_PID`, title containing the script basename / "podsight")
2. Accept immediately on the stable title `EVE - <CharacterName>`
3. Reject launcher signatures (title heuristics + `/proc/<pid>/cmdline` markers like `qtwebengine`)
4. Reject transient titles (`untitled window`, bare `eve`); a name-changed watcher adds them once the character loads
5. Last resort: accept on client-process cmdline markers (`exefile.exe`, `steam_app_8500`, ...)

Wnck signals (`window-opened`/`closed`, `active-window-changed`) plus periodic rescans drive thumbnail lifecycle; the active-border poll runs at 150 ms while settling. Also handles default-layout slot placement on startup, the inline save-layout reminder bar after user drags, `apply_settings_to_thumbnails()` for live Settings updates across both backends, and the info bar (`Session`, `Display`, `Capture`).

### `hotkeys.py`: client-switching hotkeys

XGrabKey on the X/XWayland root (own display connection, GLib fd watch), grabbing every CapsLock/NumLock modifier variant. Direct 1-9 keys and arrow cycling resolve targets through `app._hotkey_slot_map()` and `app._hotkey_cycle_order()`: characters pinned to a slot (`character_hotkeys`) keep that slot reserved even while offline, and unpinned clients fill remaining unreserved slots in on-screen order. 250 ms debounce tames key auto-repeat; colliding grabs (existing desktop shortcuts) are reported per-combo and skipped. Scope is deliberately focus-only: sending input to clients violates CCP's EULA and is out of scope by design.

Related machinery elsewhere: thumbnails expose `activate_client()` (the same cascade clicks use), pins live in `thumbnail.py` (middle-click, persisted per window name, enforced on both display paths), live grid/edge snapping runs inside the layer-shell helper (float accumulator to avoid quantization feedback; sibling rects pushed via `RECTS`) and on drag-settle in X11/XWayland, and named layouts are position profiles in `app.py` applied in screen order.

### `config.py`, `stats.py`, `tray.py`

- **config:** JSON at `$XDG_CONFIG_HOME/podsight/config.json` (defaults to `~/.config/podsight/config.json`); defaults merged over file contents so new keys appear automatically. One-time migration *copies* (not moves) the old `eve-o-preview-linux` config.
- **stats:** enabled by `--stats`; thumbnails register counter records, the tick records capture+scale ms, and a 5 s GLib timer prints per-thumbnail achieved FPS, average capture time, main-process RSS (`rss=`), deduplicated helper RSS (`helpers=`), and combined `total=` RSS from `/proc/<pid>/status`. Zero overhead when off (`STATS is None`).
- **tray:** StatusNotifier via AyatanaAppIndicator3; `TRAY_AVAILABLE=False` if the typelib is absent, and the two tray settings grey out with an install hint. The tray owns no state: Show/Hide toggles the management window, Quit calls `Gtk.main_quit`.

## Key Design Decisions

**Why ctypes instead of python-xlib?** No third-party dependencies: everything ships with a stock Linux/GTK install. The bindings are small and local to where they're used.

**Why a package instead of one file?** At ~2,400 lines the single file mixed six concerns. Splitting it into focused modules kept capture, Wayland IPC, platform glue, detection, and UI cleanly separated as the codebase grew.

**Why XComposite/XRender instead of PipeWire?** EVE always runs through Wine/Proton -> XWayland, so its windows are X windows even on a Wayland desktop; X capture works everywhere PodSight can run and needs no portal permission dialogs. PipeWire capture would only matter for native Wayland windows, which EVE never is.

**Why keep the legacy capture path?** It costs ~15 lines, covers X servers without the extensions, and more importantly its failure mode drives the Wine child-XID rebinding logic. `grab_scaled()` returning `None` deliberately falls through to it.

**Why the activation cascade?** No single activation method works across all WM configurations and XWayland quirks. On KDE Plasma 6 Wayland, PodSight activates natively via KWin's D-Bus Scripting API paired with `_net_activate_window()` (for Wine's `WM_TAKE_FOCUS`). On other desktops or X11, it runs `wmctrl` -> `xdotool` -> PID sibling -> `_NET_ACTIVE_WINDOW`/`XSetInputFocus`/`WM_TAKE_FOCUS` -> `Wnck`, first success wins.

## Dependencies

### Required (system packages, Fedora / Ubuntu / Arch)

- Fedora: `python3`, `python3-gobject`, `gtk3`, `libwnck3`
- Ubuntu/Debian: `python3`, `python3-gi`, `gir1.2-gtk-3.0`, `gir1.2-wnck-3.0`
- Arch: `python`, `python-gobject`, `gtk3`, `libwnck3`

### Optional

- `gtk-layer-shell` (`gir1.2-gtklayershell-0.1` on Ubuntu): Wayland OVERLAY thumbnails on KDE/wlroots compositors (not supported by GNOME Mutter)
- `wmctrl`, `xdotool`: extra click-to-focus fallbacks
- `libayatana-appindicator-gtk3` (`gir1.2-ayatanaappindicator3-0.1` on Ubuntu, `libayatana-appindicator` on Arch): system tray

No pip installs; standard library only beyond GObject introspection.

## Debug & Diagnostics

```bash
podsight --version   # print version and exit (headless)
podsight --help      # print CLI usage and exit (headless)
podsight --debug     # per-frame capture diagnostics
podsight --stats     # per-thumbnail FPS / capture ms / total RSS every 5 s (stderr)
PODSIGHT_IPC_DEBUG=1 podsight   # layer-shell IPC message tracing
```

Menu launches log to `$XDG_STATE_HOME/podsight/podsight.log` (default `~/.local/state/podsight/podsight.log`, rotated at ~1 MB).

## Installed Layout

Per-user (`install.sh`, XDG paths):

| Path | Contents |
|---|---|
| `$XDG_DATA_HOME/podsight/` (`~/.local/share/podsight/`) | application files |
| `~/.local/bin/podsight` | launcher wrapper (logging + rotation) |
| `$XDG_DATA_HOME/applications/podsight.desktop` | menu entry (absolute Exec path substituted at install time) |
| `$XDG_DATA_HOME/icons/hicolor/scalable/apps/podsight.svg` | icon |
| `$XDG_CONFIG_HOME/podsight/` (`~/.config/podsight/`) | settings (survives uninstall) |
| `$XDG_STATE_HOME/podsight/` (`~/.local/state/podsight/`) | logs (survives uninstall) |

System packages (`.deb`, `.rpm`, `PKGBUILD`) install the same files under `/usr/share/podsight/`, `/usr/bin/podsight`, `/usr/share/applications/podsight.desktop`, `/usr/share/icons/hicolor/scalable/apps/podsight.svg`, and `/usr/share/metainfo/io.github.arsin305.podsight.metainfo.xml`.

## Contributing Notes

- Work one change at a time on a branch; keep modules focused.
- For anything touching the capture or tick path, record `--stats` output before and after with multiple clients; performance regressions here are the project's main risk.
- `capture.grab_scaled()` must never raise; return `None` and let the fallback run.
- The `platform`-first import order is load-bearing. New gi-using modules start with `from . import platform`.
- Detection heuristics in `app.py` have history; read the inline comments before "simplifying" them.
