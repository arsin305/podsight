# Accessibility Statement

PodSight aims to be usable across Linux desktop setups and welcomes practical improvements to keyboard navigation, visual clarity, and assistive technology support.

## Supported Environments

PodSight is built with Python 3 and GTK 3 (`PyGObject`) and targets Linux desktops running:

- X11
- Wayland via XWayland
- Wayland compositors implementing `zwlr_layer_shell_v1` (such as KDE Plasma, Sway, and Hyprland) when `gtk-layer-shell` is installed

## Current Accessibility Features

- **Keyboard client switching**: Switch between EVE Online clients without using a pointer via `Ctrl+Alt+Left`, `Ctrl+Alt+Right`, and `Ctrl+Alt+1` through `Ctrl+Alt+9`, with optional per-character pinned slots.
- **Visual customization**: Thumbnail width and height, opacity, hover zoom, character name overlays, and active client border color and width (1 to 12 px) are all configurable in the Settings dialog.
- **Standard GTK 3 controls**: The management window and Settings dialog use standard GTK 3 widgets that follow the desktop theme and system font scaling.
- **Editable JSON configuration**: Settings and thumbnail positions are stored in plain JSON at `$XDG_CONFIG_HOME/podsight/config.json` (default `~/.config/podsight/config.json`) and can be adjusted outside the GUI if needed.

## Known Limitations

- **Visual thumbnail previews**: Live previews are rendered from captured window frames and custom drawing surfaces, so they do not expose screen-reader descriptions of in-game content.
- **Pointer-based thumbnail positioning**: Dragging thumbnails to reposition them currently requires a mouse or pointer device (though coordinates can be edited directly in `config.json`).
- **Global hotkeys on Wayland**: Global focus hotkeys use X11 `XGrabKey`, so their behavior depends on XWayland focus handling and compositor support.
- **Screen-reader testing**: Systematic testing with screen readers such as Orca (AT-SPI) has not yet been completed.

## Reporting Accessibility Barriers

If you encounter an accessibility barrier or have a suggestion that would make PodSight easier to use, please [open an issue](https://github.com/arsin305/podsight/issues) and include:

- The barrier you encountered and what you were trying to do
- Your Linux distribution, desktop environment or compositor, and session type (`echo $XDG_SESSION_TYPE`)
- Any assistive technology, scaling settings, or themes in use
