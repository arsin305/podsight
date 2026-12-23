"""ThumbnailWindow: one live preview per EVE client, including the capture loop."""
import os, time, ctypes, shutil, subprocess
from . import platform  # noqa: F401 — env/gi setup must run first
from .platform import (DEBUG_CAPTURE, _net_activate_window, _kwin_activate_window,
                       _get_child_xids, _get_xlib, _xlib_display, install_hint,
                       _LAYER_SHELL_AVAILABLE, _WAYLAND_SESSION)
from .layer_shell import _LayerShellDisplay
from . import capture
from .stats import STATS, _Stats
from gi.repository import Gtk, Gdk, GdkPixbuf, Wnck, GLib, GdkX11


def clamp_border_width(value, default=4):
    """Clamp active border width into the supported 1..12 px range."""
    try:
        return max(1, min(12, int(value)))
    except (TypeError, ValueError):
        return default


def extract_char_name(raw_title):
    """Extract the character name from an EVE window title."""
    raw = (raw_title or "").strip()
    if not raw:
        return ""
    if " - " in raw:
        char_name = raw.split(" - ", 1)[1]
        if "[" in char_name:
            char_name = char_name.split("[")[0]
        return char_name.strip()
    return raw


class ThumbnailWindow(Gtk.Window):
    def toggle_pin(self):
        """Middle-click handler: lock/unlock this thumbnail against drags."""
        self.pinned = not self.pinned
        name = self.wnck_window.get_name() or ""
        pins = self.config.settings.setdefault("thumbnail_pins", {})
        if self.pinned:
            pins[name] = True
        else:
            pins.pop(name, None)
        self.config.save()
        if self._use_ls and self._ls:
            self._ls.set_pinned(self.pinned)
        else:
            self.pin_label.show() if self.pinned else self.pin_label.hide()
        print(f"[pin] '{name}' {'pinned' if self.pinned else 'unpinned'}", flush=True)

    def apply_snap_settings(self):
        """Push the current snapping config to the layer-shell helper."""
        if self._use_ls and self._ls:
            grid = (self.config.settings.get("grid_size", 32)
                    if self.config.settings.get("snap_to_grid", False) else 0)
            edge = self.config.settings.get("edge_snap", False)
            self._ls.set_snap(grid, edge)
            if edge:
                provider = getattr(self.config, "snap_rects_provider", None)
                if provider:
                    self._ls.set_rects(provider(exclude=self))

    def push_sibling_rects(self, rects):
        """Refresh the helper's magnet targets (edge snapping)."""
        if self._use_ls and self._ls:
            self._ls.set_rects(rects)

    def _snap_position(self, x, y):
        """Grid + edge snapping for a proposed position. Returns (x, y)."""
        cfg = self.config.settings
        if cfg.get("snap_to_grid", False):
            g = max(1, int(cfg.get("grid_size", 32)))
            x = int(round(x / g)) * g
            y = int(round(y / g)) * g
        if cfg.get("edge_snap", False):
            provider = getattr(self.config, "snap_rects_provider", None)
            if provider:
                dist = 12
                w, h = self._target_w, self._target_h
                for (ox, oy, ow, oh) in provider(exclude=self):
                    # horizontal flush: my left to their right / my right to their left
                    if abs(x - (ox + ow)) <= dist and not (y + h < oy or y > oy + oh):
                        x = ox + ow
                    elif abs((x + w) - ox) <= dist and not (y + h < oy or y > oy + oh):
                        x = ox - w
                    # vertical flush
                    if abs(y - (oy + oh)) <= dist and not (x + w < ox or x > ox + ow):
                        y = oy + oh
                    elif abs((y + h) - oy) <= dist and not (x + w < ox or x > ox + ow):
                        y = oy - h
                    # align edges when side-by-side
                    if abs(y - oy) <= dist and (x == ox + ow or x + w == ox):
                        y = oy
                    if abs(x - ox) <= dist and (y == oy + oh or y + h == oy):
                        x = ox
        return max(0, int(x)), max(0, int(y))

    def _on_ls_dragend(self, x, y):
        """Drag finished in the layer-shell helper: apply edge/grid snap and
        push the corrected position back down."""
        nx, ny = self._snap_position(x, y)
        if (nx, ny) != (x, y):
            self._ls.set_pos(nx, ny)
        self._on_ls_pos(nx, ny)   # updates _ls_x/_ls_y and debounce-saves

    def move_to(self, x, y):
        """Programmatic placement (layout apply). Works on both paths."""
        if self._use_ls and self._ls:
            self._ls.set_pos(int(x), int(y))
            self._on_ls_pos(int(x), int(y))
        else:
            self.move(int(x), int(y))

    def get_screen_pos(self):
        """Current on-screen (x, y) — layer-shell tracks its own coords."""
        if self._use_ls:
            return (self._ls_x, self._ls_y)
        try:
            if not self.get_mapped():
                return (self._ls_x, self._ls_y)
            return self.get_position()
        except Exception:
            return (self._ls_x, self._ls_y)

    def set_hotkey_label(self, text):
        """Show/refresh the bottom hotkey bar ('' hides). Called by the app
        whenever client ordering changes; honors the show_hotkey_overlay
        setting on both display paths."""
        if not self.config.settings.get("show_hotkey_overlay", True):
            text = ""
        self._hotkey_text = text
        if self._use_ls and self._ls:
            self._ls.set_hotkey(text)
        else:
            if text:
                self.hotkey_label.set_text(text)
                self.hotkey_label.show()
            else:
                self.hotkey_label.hide()

    _warned_missing_tools = set()

    def activate_client(self, debounce=False):
        """Bring this client to the front using the full multi-strategy cascade.

        Shared by layer-shell clicks, X11/XWayland clicks, and hotkey switching
        so GNOME Wayland and X11 desktops get the same reliability as KDE.
        Focus change only; never sends input to clients.
        """
        if debounce:
            now = time.monotonic()
            if now - getattr(self, "_last_click_time", 0.0) < 0.5:
                print("[click] debounced", flush=True)
                return
            self._last_click_time = now

        # Use the XID actually being screenshotted (_capture_xid). Wine/Proton
        # often opens an "Untitled window" parent that the WM doesn't track;
        # the real EVE content is in a child window found by bind_live.
        xid = getattr(self, "_capture_xid", None) or self.wnck_window.get_xid()
        name = self.wnck_window.get_name()
        print(f"[click] activating '{name}' xid=0x{xid:x} (capture={xid != self.wnck_window.get_xid()})", flush=True)

        # Get a real X11 server timestamp for all activation methods.
        try:
            _ts = GdkX11.x11_get_server_time(Gdk.get_default_root_window())
        except Exception:
            _ts = 0

        # Unminimize first: wmctrl/xdotool exit=1 on minimized windows.
        try:
            if self.wnck_window.is_minimized():
                print("[click] unminimizing first", flush=True)
                self.wnck_window.unminimize(_ts)
        except Exception as e:
            print(f"[click] unminimize error: {e}", flush=True)

        # Map the X11 window if it's currently unmapped (EVE's loading screen
        # temporarily withdraws the XWayland surface).
        xlib = _get_xlib()
        dpy = _xlib_display()
        if xlib and dpy:
            try:
                xlib.XMapWindow.restype = ctypes.c_int
                xlib.XMapWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
                xlib.XMapWindow(ctypes.c_void_p(dpy), ctypes.c_ulong(xid))
                xlib.XFlush.restype = ctypes.c_int
                xlib.XFlush(ctypes.c_void_p(dpy))
            except Exception as e:
                print(f"[click] XMapWindow error: {e}", flush=True)

        # 0) On KDE Plasma 6 Wayland, activate natively via KWin D-Bus so
        # clicks on a layer-shell surface are not rejected or reverted by
        # XWayland focus-stealing prevention. Pair with _net_activate_window
        # so Wine/Proton receives WM_TAKE_FOCUS + XSetInputFocus with _ts.
        if _WAYLAND_SESSION:
            try:
                target_pid = self.wnck_window.get_pid() or 0
            except Exception:
                target_pid = 0
            if _kwin_activate_window(name, target_pid):
                print("[click] kwin_dbus=True", flush=True)
                _net_activate_window(xid, _ts)
                return

        has_wmctrl = bool(shutil.which("wmctrl"))
        has_xdotool = bool(shutil.which("xdotool"))

        # 1) wmctrl: standard _NET_ACTIVE_WINDOW request to the WM
        _wmctrl_ok = False
        if has_wmctrl:
            try:
                r = subprocess.run(["wmctrl", "-ia", hex(xid)],
                                   capture_output=True, timeout=2)
                print(f"[click] wmctrl exit={r.returncode}", flush=True)
                _wmctrl_ok = (r.returncode == 0)
            except Exception as e:
                print(f"[click] wmctrl error: {e}", flush=True)
        elif "wmctrl" not in self._warned_missing_tools:
            self._warned_missing_tools.add("wmctrl")
            print(f"[click] wmctrl not found (optional: {install_hint('focus_tools')})", flush=True)

        # 2) xdotool: often more reliable for XWayland windows
        _xdotool_ok = False
        if has_xdotool:
            try:
                r = subprocess.run(
                    ["xdotool", "windowactivate", "--sync", str(xid)],
                    capture_output=True, timeout=2)
                print(f"[click] xdotool exit={r.returncode}", flush=True)
                _xdotool_ok = (r.returncode == 0)
            except Exception as e:
                print(f"[click] xdotool error: {e}", flush=True)
        elif "xdotool" not in self._warned_missing_tools:
            self._warned_missing_tools.add("xdotool")
            print(f"[click] xdotool not found (optional: {install_hint('xdotool')})", flush=True)

        if _wmctrl_ok or _xdotool_ok:
            return

        # 2b) PID sibling fallback: find another window from the same Wine/Proton
        # process that the WM manages in _NET_CLIENT_LIST.
        if has_wmctrl and not _wmctrl_ok:
            try:
                target_pid = self.wnck_window.get_pid()
                if target_pid:
                    for sibling in Wnck.Screen.get_default().get_windows():
                        s_xid = sibling.get_xid()
                        if s_xid == xid or sibling.get_pid() != target_pid:
                            continue
                        s_name = sibling.get_name()
                        print(f"[click] trying PID sibling 0x{s_xid:x} '{s_name}'", flush=True)
                        r2 = subprocess.run(["wmctrl", "-ia", hex(s_xid)],
                                            capture_output=True, timeout=2)
                        print(f"[click] sibling wmctrl exit={r2.returncode}", flush=True)
                        if r2.returncode == 0:
                            return
            except Exception as e:
                print(f"[click] sibling search: {e}", flush=True)

        # 3) Direct Xlib _NET_ACTIVE_WINDOW + XSetInputFocus + WM_TAKE_FOCUS
        ok = _net_activate_window(xid, _ts)
        print(f"[click] _net_activate_window={ok}", flush=True)

        # 4) Wnck fallback
        try:
            if self.wnck_window.is_minimized():
                self.wnck_window.unminimize(_ts)
            if _ts:
                self.wnck_window.activate(_ts)
            else:
                self.on_activate_callback(self.wnck_window)
        except Exception as e:
            print(f"[click] Wnck error: {e}", flush=True)

    def __init__(self, wnck_window, config, on_activate_callback):
        super().__init__()
        self.wnck_window = wnck_window
        self.config = config
        self.on_activate_callback = on_activate_callback

        self.original_size = (config.settings["thumbnail_width"],
                              config.settings["thumbnail_height"])
        self.is_hovering = False
        self.is_active = False
        self.live_window = None
        self.update_id = None
        self._root_xid = None
        self._capture_xid = None
        self._last_click_time = 0.0
        self._target_w, self._target_h = self.original_size
        self._hidden = False
        self._destroyed = False
        self._ls_save_timer = None
        self._ls_leave_timer = None
        self._x11_snap_timer = None
        self._suppress_x11_snap_until = 0.0
        self._title_poll_id = None
        self._name_changed_hid = None
        self._fallback_icon_key = None
        self._fallback_icon_pb = None
        self._showing_fallback_key = None

        # Layer-shell mode: display via a Wayland OVERLAY subprocess.
        # This guarantees thumbnails appear above every fullscreen/fixed-window
        # surface because the Wayland compositor renders OVERLAY above all managed
        # windows unconditionally, regardless of XWayland stacking tricks.
        self._use_ls = _LAYER_SHELL_AVAILABLE and _WAYLAND_SESSION
        self._ls = None       # _LayerShellDisplay, created after GTK init
        self._ls_x = self._ls_y = 0

        # GTK window setup (still needed for the capture machinery and as a
        # controller object; the window itself is NOT shown in layer-shell mode).
        self.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        # Thumbnails must never steal keyboard focus (prevents breaking Alt-Tab
        # when running on X11/XWayland without gtk-layer-shell).
        self.set_accept_focus(False)
        self.set_decorated(False)
        self._always_on_top = self.config.settings.get("always_on_top", True)
        if self._always_on_top and not self._use_ls:
            self.set_keep_above(True)
        self.connect("realize", self._on_realize)
        self.connect("map", self._on_map)
        try:
            self.set_opacity(self.config.settings.get("opacity", 0.95))
        except Exception:
            pass
        self.set_default_size(*self.original_size)

        visual = self.get_screen().get_rgba_visual()
        if visual:
            self.set_visual(visual)

        # Create a frame for the border effect with a single reusable CSS provider
        self.border_frame = Gtk.Frame()
        self.border_frame.set_shadow_type(Gtk.ShadowType.NONE)
        self._border_css = Gtk.CssProvider()
        self.border_frame.get_style_context().add_provider(
            self._border_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        self.add(self.border_frame)
        
        self.overlay = Gtk.Overlay()
        self.border_frame.add(self.overlay)
        self.image = Gtk.Image()
        self.overlay.add(self.image)
        
        # Apply initial border style
        self._update_border_style()

        # Always attach the character name label so toggling show_overlay works
        # live regardless of its startup value.
        self.label = Gtk.Label()
        self.label.set_halign(Gtk.Align.CENTER)
        self.label.set_valign(Gtk.Align.START)
        css = Gtk.CssProvider()
        css.load_from_data(b"label { background: rgba(0,0,0,0.7); color: white; padding: 6px 10px; margin: 6px; border-radius: 3px; font-size: 11px; }")
        self.label.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.label.set_no_show_all(True)
        self.overlay.add_overlay(self.label)

        # Bottom hotkey bar (X11 path; the layer-shell path draws its own).
        self.hotkey_label = Gtk.Label()
        self.hotkey_label.set_halign(Gtk.Align.FILL)
        self.hotkey_label.set_valign(Gtk.Align.END)
        hk_css = Gtk.CssProvider()
        hk_css.load_from_data(
            b"label { background: rgba(0,0,0,0.78); color: #7dd3fc;"
            b"  padding: 3px 0; font-size: 11px; font-weight: bold; }")
        self.hotkey_label.get_style_context().add_provider(
            hk_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.hotkey_label.set_no_show_all(True)
        self.overlay.add_overlay(self.hotkey_label)
        self._hotkey_text = ""

        # Pin state: pinned thumbnails ignore drags. Persisted by window name,
        # same key scheme the saved positions use.
        pins = self.config.settings.get("thumbnail_pins", {})
        self.pinned = bool(pins.get(self.wnck_window.get_name() or ""))
        self.pin_label = Gtk.Label(label="\U0001F4CC")
        self.pin_label.set_halign(Gtk.Align.END)
        self.pin_label.set_valign(Gtk.Align.START)
        self.pin_label.set_margin_top(4)
        self.pin_label.set_margin_end(6)
        self.pin_label.set_no_show_all(True)
        self.overlay.add_overlay(self.pin_label)
        if self.pinned:
            self.pin_label.show()


        # click/drag logic
        self._press_pos = None
        self._ctrl_press = False
        self._dragging = False
        self._drag_threshold = 6

        self.add_events(
            Gdk.EventMask.ENTER_NOTIFY_MASK |
            Gdk.EventMask.LEAVE_NOTIFY_MASK |
            Gdk.EventMask.BUTTON_PRESS_MASK |
            Gdk.EventMask.BUTTON_RELEASE_MASK |
            Gdk.EventMask.POINTER_MOTION_MASK
        )
        self.connect("button-press-event", self._on_button_press)
        self.connect("button-release-event", self._on_button_release)
        self.connect("motion-notify-event", self._on_motion)
        self.connect("enter-notify-event", self._on_mouse_enter)
        self.connect("leave-notify-event", self._on_mouse_leave)
        if not self._use_ls:
            self.connect("configure-event", self._on_configure_event)
        self.connect("destroy", self._on_destroy)

        # restore position
        name = self.wnck_window.get_name()
        pos = self.config.settings.get("thumbnail_positions", {}).get(name)
        if pos:
            self._ls_x, self._ls_y = int(pos[0]), int(pos[1])

        # Create the layer-shell subprocess now that GTK widget tree is built.
        # Position/size are sent after subprocess starts; the actual show() call
        # comes later from _add_thumb() via show_all().
        if self._use_ls:
            def _click():
                self.activate_client(debounce=True)

            def _ctrl_click():
                try:
                    self.wnck_window.minimize()
                except Exception:
                    pass

            def _enter():
                if not self.config.settings.get("zoom_on_hover", True):
                    return
                if self._ls_leave_timer:
                    GLib.source_remove(self._ls_leave_timer)
                    self._ls_leave_timer = None
                if not self.is_hovering:
                    self.is_hovering = True
                    z = self.config.settings.get("zoom_factor", 1.25)
                    zw = int(self.original_size[0] * z)
                    zh = int(self.original_size[1] * z)
                    # Update capture size so frames render at zoomed resolution
                    self._target_w, self._target_h = zw, zh
                    if self._ls:
                        self._ls.set_size(zw, zh)

            def _leave():
                if not self.config.settings.get("zoom_on_hover", True):
                    return
                if self._ls_leave_timer:
                    GLib.source_remove(self._ls_leave_timer)
                    self._ls_leave_timer = None
                def _do_leave():
                    self._ls_leave_timer = None
                    if self.is_hovering:
                        self.is_hovering = False
                        self._target_w, self._target_h = self.original_size
                        if self._ls:
                            self._ls.set_size(*self.original_size)
                    return False
                self._ls_leave_timer = GLib.timeout_add(80, _do_leave)

            try:
                ls_xid = self.wnck_window.get_xid()
            except Exception:
                ls_xid = None

            self._ls = _LayerShellDisplay(
                self._ls_x, self._ls_y,
                self._target_w, self._target_h,
                _click, _ctrl_click, self._on_ls_pos,
                _enter, _leave,
                mclick_cb=self.toggle_pin, dragend_cb=self._on_ls_dragend,
                xid=ls_xid,
            )

            if getattr(self, "_hotkey_text", ""):
                self._ls.set_hotkey(self._hotkey_text)
            if self.pinned:
                self._ls.set_pinned(True)
            self.apply_snap_settings()

        self.refresh_title_overlay()
        self.apply_opacity()
        # Update title overlay whenever EVE finishes loading the character,
        # on both X11/XWayland and Wayland layer-shell paths.
        self._name_changed_hid = self.wnck_window.connect(
            "name-changed", lambda *_: self.refresh_title_overlay()
        )
        # Fallback poll: EVE may update its title AFTER name-changed fires
        # (or not fire it at all on some Wine versions). Retry for 60s.
        _poll_count = [0]
        def _poll_title():
            if self._destroyed or (self._use_ls and not self._ls):
                self._title_poll_id = None
                return False
            _poll_count[0] += 1
            self.refresh_title_overlay()
            if _poll_count[0] >= 20:
                self._title_poll_id = None
                return False
            return True  # stop after 20 * 3s = 60s
        self._title_poll_id = GLib.timeout_add(3000, _poll_title)

    # ------------------------------------------------------------------
    # Layer-shell delegation — override GTK.Window methods so callers
    # in EVEOPreview don't need to know which display mode is active.
    # ------------------------------------------------------------------

    def helper_pid(self):
        """Return the PID of this thumbnail's layer-shell helper, or None."""
        if self._use_ls and self._ls:
            return self._ls.pid
        return None

    def show(self):
        self._hidden = False
        if self._use_ls:
            if self._ls:
                self._ls.show()
        else:
            super().show()

    def show_all(self):
        self._hidden = False
        if self._use_ls:
            if self._ls:
                self._ls.show()
        else:
            super().show_all()

    def hide(self):
        self._hidden = True
        self._cancel_timer("_ls_leave_timer")
        if self.is_hovering:
            self.is_hovering = False
            self.resize(*self.original_size)
        if self._use_ls:
            if self._ls:
                self._ls.hide()
        else:
            super().hide()

    def refresh_title_overlay(self):
        """Sync character name overlay with current title and show_overlay setting."""
        show = bool(self.config.settings.get("show_overlay", True))
        raw = ""
        try:
            raw = self.wnck_window.get_name() or ""
        except Exception:
            pass
        title = extract_char_name(raw)
        if not title and not self._use_ls:
            title = "EVE"
        if self._use_ls:
            if self._ls:
                self._ls.send_title(title if show else "")
        else:
            if show and title:
                escaped = GLib.markup_escape_text(title)
                self.label.set_markup(f"<b>{escaped}</b>")
                self.label.show()
            else:
                self.label.hide()

    def apply_opacity(self, is_active=None):
        """Apply configured opacity on either display path (active stays opaque)."""
        if is_active is None:
            is_active = self.is_active
        alpha = 1.0 if is_active else float(self.config.settings.get("opacity", 0.95))
        alpha = max(0.2, min(1.0, alpha))
        if self._use_ls:
            if self._ls:
                self._ls.set_opacity(alpha)
        else:
            try:
                self.set_opacity(alpha)
            except Exception:
                pass

    def set_always_on_top(self, above):
        """Update always-on-top preference live (X11/XWayland path)."""
        self._always_on_top = bool(above)
        if not self._use_ls:
            try:
                super().set_keep_above(self._always_on_top)
            except Exception:
                pass

    def move(self, x, y):
        x, y = int(x), int(y)
        self._ls_x, self._ls_y = x, y
        if self._use_ls:
            if self._ls:
                self._ls.set_pos(x, y)
        else:
            self._suppress_x11_snap_until = time.monotonic() + 0.4
            super().move(x, y)

    def resize(self, w, h):
        w, h = int(w), int(h)
        if (w, h) != (self._target_w, self._target_h):
            self._showing_fallback_key = None
        self._target_w, self._target_h = w, h
        if self._use_ls:
            if self._ls:
                self._ls.set_size(w, h)
        else:
            self._suppress_x11_snap_until = time.monotonic() + 0.25
            # GTK3 clamps Gtk.Window.resize() to the child's current minimum
            # size request. Rescale the displayed pixbuf to (w, h) first so
            # shrinking after hover-zoom or Settings changes actually shrinks
            # the window instead of leaving empty grey margins.
            try:
                pb = self.image.get_pixbuf()
                if pb and (pb.get_width() != w or pb.get_height() != h):
                    scaled = pb.scale_simple(w, h, GdkPixbuf.InterpType.BILINEAR)
                    if scaled:
                        self.image.set_from_pixbuf(scaled)
            except Exception:
                pass
            super().resize(w, h)

    def set_keep_above(self, above):
        if not self._use_ls:
            super().set_keep_above(above)
        # Layer-shell OVERLAY is unconditionally above everything; no-op here.

    def _cancel_timer(self, attr):
        tid = getattr(self, attr, None)
        if tid:
            try:
                GLib.source_remove(tid)
            except Exception:
                pass
            setattr(self, attr, None)

    def _cleanup_resources(self):
        """Release timers, signals, capture cache entries, stats, and helper."""
        if self._destroyed:
            return
        self._destroyed = True

        # Save final position before tearing down display/window state
        try:
            name = self.wnck_window.get_name()
            if name:
                if self._use_ls:
                    pos = [self._ls_x, self._ls_y]
                else:
                    x, y = self.get_position()
                    pos = [x, y]
                cfg = self.config.settings.setdefault("thumbnail_positions", {})
                cfg[name] = pos
                self.config.save()
        except Exception:
            pass

        self._cancel_timer("update_id")
        self._cancel_timer("_ls_save_timer")
        self._cancel_timer("_ls_leave_timer")
        self._cancel_timer("_x11_snap_timer")
        self._cancel_timer("_title_poll_id")

        if self._name_changed_hid:
            try:
                self.wnck_window.disconnect(self._name_changed_hid)
            except Exception:
                pass
            self._name_changed_hid = None

        if self._ls:
            try:
                self._ls.destroy()
            except Exception:
                pass
            self._ls = None

        if self._root_xid:
            capture.forget(self._root_xid)
        if self._capture_xid and self._capture_xid != self._root_xid:
            capture.forget(self._capture_xid)

        self.live_window = None
        self._fallback_icon_pb = None
        self._fallback_icon_key = None
        self._showing_fallback_key = None

        if STATS:
            STATS.unregister(self)

    def destroy(self):
        self._cleanup_resources()
        super().destroy()

    def _schedule_pos_save(self):
        """Debounce position writes to config.json on either display path."""
        if getattr(self, '_ls_save_timer', None):
            GLib.source_remove(self._ls_save_timer)
        self._ls_save_timer = GLib.timeout_add(400, self._save_ls_pos)

    def _on_ls_pos(self, x, y):
        """Called when the layer-shell subprocess reports a drag-move."""
        self._ls_x, self._ls_y = x, y
        # Debounce config saves: writing JSON on every motion event blocks the
        # GLib main loop and causes frame drops / visual stutter during drag.
        self._schedule_pos_save()

    def _is_drag_button_held(self):
        """Return True if left or right mouse button is still pressed."""
        try:
            gdk_win = self.get_window()
            if not gdk_win:
                return False
            display = gdk_win.get_display()
            seat = display.get_default_seat() if display else None
            pointer = seat.get_pointer() if seat else None
            if not pointer:
                return False
            _w, _x, _y, mask = gdk_win.get_device_position(pointer)
            return bool(mask & (Gdk.ModifierType.BUTTON1_MASK | Gdk.ModifierType.BUTTON3_MASK))
        except Exception:
            return False

    def _on_configure_event(self, _widget, event):
        """Track X11/XWayland WM drags and schedule snap + save once settled."""
        if self._use_ls or self._destroyed or self._hidden:
            return False
        x, y = int(event.x), int(event.y)
        if (x, y) == (self._ls_x, self._ls_y):
            return False
        self._ls_x, self._ls_y = x, y
        if time.monotonic() < getattr(self, "_suppress_x11_snap_until", 0.0):
            return False
        self._cancel_timer("_x11_snap_timer")
        self._x11_snap_timer = GLib.timeout_add(150, self._on_x11_move_settled)
        return False

    def _on_x11_move_settled(self):
        """Apply grid/edge snapping and persist position after an X11/XWayland drag."""
        if self._destroyed or self._use_ls:
            self._x11_snap_timer = None
            return False
        if self._is_drag_button_held():
            return True  # wait until the user releases the drag button
        self._x11_snap_timer = None
        try:
            x, y = self.get_position()
        except Exception:
            x, y = self._ls_x, self._ls_y
        nx, ny = self._snap_position(x, y)
        if (nx, ny) != (x, y):
            self.move(nx, ny)
        else:
            self._ls_x, self._ls_y = int(x), int(y)
        self._schedule_pos_save()
        return False

    def _save_ls_pos(self):
        self._ls_save_timer = None
        try:
            name = self.wnck_window.get_name()
            cfg = self.config.settings.setdefault("thumbnail_positions", {})
            cfg[name] = [self._ls_x, self._ls_y]
            self.config.save()
        except Exception:
            pass
        return False  # don't repeat

    # ------------------------------------------------------------------

    def _on_realize(self, widget):
        if self._always_on_top and not self._use_ls:
            self.set_keep_above(True)

    def _on_map(self, widget):
        """Re-assert after map — KWin processes _NET_WM_STATE changes post-map."""
        if self._always_on_top and not self._use_ls:
            super().set_keep_above(True)
            gdk_win = self.get_window()
            if gdk_win:
                gdk_win.raise_()

    def bind_live(self, xid, target_w, target_h):
        try:
            display = GdkX11.X11Display.get_default()
            if not display:
                raise RuntimeError("No X11 display for GdkX11")
            self._root_xid = xid
            self._capture_xid = xid          # may be replaced by child in tick
            self.live_window = GdkX11.X11Window.foreign_new_for_display(display, xid)
            self._target_w, self._target_h = int(target_w), int(target_h)
            self._start_live_timer()
        except Exception as e:
            print("Live capture bind failed:", e)

    def _start_live_timer(self):
        if self.update_id:
            try:
                GLib.source_remove(self.update_id)
            except Exception:
                pass
            self.update_id = None
        
        # Convert FPS to milliseconds
        fps = int(self.config.settings.get("refresh_fps", 10))
        period = int(1000 / fps)  # Convert FPS to ms

        # Rate-limit _try_bind_child: at most once per second, not every tick.
        _child_bind_counter = [0]
        _child_bind_interval = max(fps, 10)  # try once per second

        # --stats: per-thumbnail counter record (None when stats are off).
        stats_rec = STATS.register(self) if STATS else None

        def _try_bind_child():
            """Wine Fixed Window renders into a child XID — find and bind it."""
            try:
                display = GdkX11.X11Display.get_default()
                children = _get_child_xids(self._root_xid)
                if DEBUG_CAPTURE:
                    print(f"[capture] XID=0x{self._root_xid:x} children={[hex(c) for c in children]}")
                for child_xid in reversed(children):   # last = topmost
                    cw = GdkX11.X11Window.foreign_new_for_display(display, child_xid)
                    if cw:
                        cw_w, cw_h = cw.get_width(), cw.get_height()
                        if DEBUG_CAPTURE:
                            print(f"[capture]   child 0x{child_xid:x} size={cw_w}x{cw_h}")
                        if cw_w > 0 and cw_h > 0:
                            self.live_window   = cw
                            self._capture_xid  = child_xid
                            return True
            except Exception as e:
                if DEBUG_CAPTURE:
                    print(f"[capture] _try_bind_child error: {e}")
            return False

        _raise_counter = [0]

        # NOTE: tick takes *_args because GLib.Source.set_callback passes
        # user_data as an extra positional argument to the callback.
        def tick(*_args):
            if not self.live_window or self._destroyed:
                self.update_id = None
                if STATS:
                    STATS.unregister(self)
                return False
            if self._hidden:
                return True
            # Re-assert window stacking every ~2 s (every 20 ticks at 10 fps).
            if not self._use_ls:
                _raise_counter[0] += 1
                if _raise_counter[0] >= 20:
                    _raise_counter[0] = 0
                    if self._always_on_top:
                        self.set_keep_above(True)
                        gdk_win = self.get_window()
                        if gdk_win:
                            gdk_win.raise_()
            try:
                if self.wnck_window.is_minimized():
                    self._set_icon_fallback()
                    return True
            except Exception:
                pass
            try:
                w = self.live_window.get_width()
                h = self.live_window.get_height()
                if DEBUG_CAPTURE:
                    print(f"[capture] XID=0x{self._capture_xid:x} size={w}x{h}", end="")
                if w <= 0 or h <= 0:
                    if DEBUG_CAPTURE: print(" → invalid size, fallback")
                    self._set_icon_fallback()
                    return True
                # Skip non-viewable windows to avoid Gdk-CRITICAL spam.
                if not self.live_window.is_viewable():
                    self._set_icon_fallback()
                    return True
                _t0 = time.perf_counter() if STATS else 0.0
                # Fast path: server-side scale via XComposite+XRender.
                # In layer-shell mode, capture raw RGB bytes directly for binary
                # IPC without building an intermediate GdkPixbuf. On any failure
                # (None), fall through to the legacy Gdk path so Wine child-XID
                # rebinding continues to work.
                if self._use_ls and self._ls:
                    rgb = capture.grab_scaled_rgb(
                        self._capture_xid, w, h, self._target_w, self._target_h
                    )
                    if rgb is not None:
                        fw, fh, rowstride, data = rgb
                        if DEBUG_CAPTURE:
                            print(f" -> rgb={fw}x{fh} ({len(data)}B)")
                        self._showing_fallback_key = None
                        self._ls.send_raw_frame(fw, fh, rowstride, data, has_alpha=False)
                        if STATS:
                            _Stats.record(stats_rec, (time.perf_counter() - _t0) * 1000.0)
                        return True
                    pb = None
                else:
                    pb = capture.grab_scaled(self._capture_xid, w, h,
                                             self._target_w, self._target_h)
                if pb is None:
                    Gdk.error_trap_push()
                    pb = Gdk.pixbuf_get_from_window(self.live_window, 0, 0, w, h)
                    if Gdk.error_trap_pop():
                        pb = None  # BadDrawable / window gone — ignore
                    if pb:
                        pb = pb.scale_simple(self._target_w, self._target_h, GdkPixbuf.InterpType.BILINEAR)
                if DEBUG_CAPTURE:
                    print(f" -> pixbuf={'ok' if pb else 'None'}")
                if pb:
                    self._showing_fallback_key = None
                    if self._use_ls and self._ls:
                        self._ls.send_frame(pb)
                    else:
                        self.image.set_from_pixbuf(pb)
                    if STATS:
                        _Stats.record(stats_rec, (time.perf_counter() - _t0) * 1000.0)
                else:
                    # Parent returned no pixels — try child windows (Wine Fixed Window)
                    # Rate-limited: once per second instead of every tick to avoid
                    # X11 round-trip storms with multiple clients.
                    _child_bind_counter[0] += 1
                    if self._capture_xid == self._root_xid and _child_bind_counter[0] >= _child_bind_interval:
                        _child_bind_counter[0] = 0
                        _try_bind_child()
                    self._set_icon_fallback()
            except Exception as e:
                if DEBUG_CAPTURE:
                    print(f"[capture] tick exception: {e}")
                self._set_icon_fallback()
            return True

        # CRITICAL: Use GLib.PRIORITY_LOW (300) for capture timers so they yield
        # to user input events (PRIORITY_DEFAULT=0) and IPC callbacks
        # (PRIORITY_HIGH=-100).  With two EVE clients, two capture timers at
        # PRIORITY_DEFAULT consume the entire main loop, starving idle_add
        # callbacks that deliver CLICK/ENTER/LEAVE from subprocesses.
        src = GLib.timeout_source_new(period)
        src.set_priority(GLib.PRIORITY_LOW)
        src.set_callback(tick)
        self.update_id = src.attach()

    def _set_icon_fallback(self):
        try:
            key = (self._target_w, self._target_h)
            if self._showing_fallback_key == key:
                return
            if self._fallback_icon_key != key or self._fallback_icon_pb is None:
                pixbuf = self.wnck_window.get_icon()
                if not pixbuf:
                    return
                self._fallback_icon_pb = pixbuf.scale_simple(
                    self._target_w, self._target_h, GdkPixbuf.InterpType.BILINEAR
                )
                self._fallback_icon_key = key
            if self._fallback_icon_pb is None:
                return
            if self._use_ls and self._ls:
                self._ls.send_frame(self._fallback_icon_pb)
            else:
                self.image.set_from_pixbuf(self._fallback_icon_pb)
            self._showing_fallback_key = key
        except Exception:
            pass

    def _update_border_style(self):
        """Update the border color and width based on active state (reusing one CssProvider)."""
        if self.is_active:
            border_color = self.config.settings.get("active_border_color", "#00FF00")
            border_width = clamp_border_width(
                self.config.settings.get("active_border_width", 4)
            )
            css_data = f"""
            frame {{
                border: {border_width}px solid {border_color};
                border-radius: 4px;
            }}
            frame > border {{
                background-color: transparent;
            }}
            """.encode()
        else:
            css_data = b"""
            frame {
                border: 2px solid rgba(60, 60, 60, 0.5);
                border-radius: 2px;
            }
            frame > border {
                background-color: transparent;
            }
            """
        self._border_css.load_from_data(css_data)

    def set_active_state(self, is_active, force=False):
        """Set whether this thumbnail represents the active window."""
        if self.is_active != is_active or force:
            self.is_active = is_active
            if self._use_ls:
                if self._ls:
                    color = self.config.settings.get("active_border_color", "#00FF00")
                    width = clamp_border_width(
                        self.config.settings.get("active_border_width", 4)
                    )
                    self._ls.send_active(is_active, color, width)
            else:
                self._update_border_style()

    def refresh_border_style(self):
        """Re-apply border color immediately on either display path."""
        self.set_active_state(self.is_active, force=True)

    def _on_button_press(self, _w, event):
        if event.button == 1:
            self._ctrl_press = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
            self._press_pos = (event.x_root, event.y_root, event.time)
            self._dragging = False
            return True
        if event.button == 3:
            if not self.pinned:
                self._suppress_x11_snap_until = 0.0
                self.begin_move_drag(event.button, int(event.x_root), int(event.y_root), event.time)
            return True
        if event.button == 2:
            self.toggle_pin()
            return True
        return False

    def _on_motion(self, _w, event):
        if not self._press_pos:
            return False
        dx = abs(event.x_root - self._press_pos[0])
        dy = abs(event.y_root - self._press_pos[1])
        if self.pinned:
            return False
        if not self._dragging and (dx > self._drag_threshold or dy > self._drag_threshold):
            self._dragging = True
            px, py, ptime = self._press_pos
            self._press_pos = None
            self._suppress_x11_snap_until = 0.0
            self.begin_move_drag(1, int(px), int(py), int(ptime))
            return True
        return False

    def _on_button_release(self, _w, event):
        if event.button == 1:
            if not self._dragging:
                if self._ctrl_press:
                    try:
                        self.wnck_window.minimize()
                    except Exception:
                        pass
                else:
                    self.activate_client(debounce=True)
            self._press_pos = None
            self._ctrl_press = False
            self._dragging = False
            return True
        return False

    def _on_mouse_enter(self, *_):
        if not self.config.settings.get("zoom_on_hover", True):
            return
        if not self.is_hovering:
            self.is_hovering = True
            z = self.config.settings.get("zoom_factor", 1.25)
            self.resize(int(self.original_size[0]*z), int(self.original_size[1]*z))

    def _on_mouse_leave(self, *_):
        if not self.config.settings.get("zoom_on_hover", True):
            return
        if self.is_hovering:
            self.is_hovering = False
            self.resize(*self.original_size)

    def _on_destroy(self, *_):
        self._cleanup_resources()
