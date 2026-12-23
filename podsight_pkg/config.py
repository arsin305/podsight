"""Configuration load/save with one-time migration from the old app name."""
import json, os, shutil
from pathlib import Path as _Path

_OLD_CONFIG = _Path.home() / ".config" / "eve-o-preview-linux" / "config.json"


def _xdg_config_home():
    """Return $XDG_CONFIG_HOME if set, else ~/.config."""
    env = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if env:
        return _Path(env).expanduser()
    return _Path.home() / ".config"


class Config:
    def __init__(self):
        cfg_root = _xdg_config_home()
        self.config_dir = cfg_root / "podsight"
        self.config_file = self.config_dir / "config.json"
        self.config_dir.mkdir(parents=True, exist_ok=True)
        # One-time migration from the pre-rename config location. The old
        # file is copied, not moved, so downgrading remains possible.
        if not self.config_file.exists():
            xdg_old = cfg_root / "eve-o-preview-linux" / "config.json"
            candidates = [xdg_old] if xdg_old == _OLD_CONFIG else [xdg_old, _OLD_CONFIG]
            for old_path in candidates:
                if old_path.exists():
                    try:
                        shutil.copy2(old_path, self.config_file)
                        print(f"[podsight] Migrated settings from {old_path}")
                    except Exception as e:
                        print(f"[podsight] Config migration failed: {e}")
                    break
        self.default_config = {
            "thumbnail_width": 320,
            "thumbnail_height": 200,
            "opacity": 0.95,
            "always_on_top": True,
            "hide_active_client": False,
            "zoom_on_hover": True,
            "zoom_factor": 1.25,
            "show_overlay": True,
            "refresh_fps": 10,  # FPS instead of period
            "active_border_color": "#00FF00",  # Neon green default
            "active_border_width": 4,  # Active client border thickness in px (1-12)
            "close_to_tray": False,   # closing the window hides to tray instead
            "start_in_tray": False,   # launch hidden, tray icon only
            "hotkeys_enabled": True,  # Ctrl+Alt+arrows/1-9 client switching
            "show_hotkey_overlay": True,  # hotkey bar at bottom of thumbnails
            "character_hotkeys": {},  # character name -> pinned slot (1-9)
            "snap_to_grid": False,    # quantize thumbnail drags to a grid
            "grid_size": 32,          # grid cell size in pixels
            "edge_snap": False,       # click flush against nearby thumbnails
            "thumbnail_pins": {},     # window-name -> pinned
            "layouts": {},            # profile name -> [[x, y], ...]
            "thumbnail_positions": {}
        }
        self.settings = self.load()

    def load(self):
        try:
            if self.config_file.exists():
                with open(self.config_file, "r") as f:
                    data = json.load(f)
                merged = self.default_config.copy()
                merged.update(data)
                return merged
        except Exception as e:
            print("Config load error:", e)
        return self.default_config.copy()

    def save(self):
        try:
            with open(self.config_file, "w") as f:
                json.dump(self.settings, f, indent=2)
        except Exception as e:
            print("Config save error:", e)
