"""Platform setup: session detection, GDK backend, gi init, X11 ctypes helpers.

IMPORTANT: importing this module has side effects (sets GDK_BACKEND before
gi loads). Every module that touches gi.repository imports this module first.
"""
import os, warnings
warnings.filterwarnings("ignore", category=DeprecationWarning)


# ---------------------------------------------------------------------------
# Distro detection & install hints (Ubuntu/Debian, Fedora/RHEL, Arch)
# ---------------------------------------------------------------------------
_INSTALL_COMMANDS = {
    "core": {
        "fedora": "sudo dnf install python3 python3-gobject gtk3 libwnck3",
        "debian": "sudo apt install python3 python3-gi gir1.2-gtk-3.0 gir1.2-wnck-3.0",
        "arch":   "sudo pacman -S python python-gobject gtk3 libwnck3",
    },
    "xwayland": {
        "fedora": "sudo dnf install xorg-x11-server-Xwayland",
        "debian": "sudo apt install xwayland",
        "arch":   "sudo pacman -S xorg-xwayland",
    },
    "layer_shell": {
        "fedora": "sudo dnf install gtk-layer-shell",
        "debian": "sudo apt install gir1.2-gtklayershell-0.1",
        "arch":   "sudo pacman -S gtk-layer-shell",
    },
    "tray": {
        "fedora": "sudo dnf install libayatana-appindicator-gtk3",
        "debian": "sudo apt install gir1.2-ayatanaappindicator3-0.1",
        "arch":   "sudo pacman -S libayatana-appindicator",
    },
    "focus_tools": {
        "fedora": "sudo dnf install wmctrl xdotool",
        "debian": "sudo apt install wmctrl xdotool",
        "arch":   "sudo pacman -S wmctrl xdotool",
    },
    "xdotool": {
        "fedora": "sudo dnf install xdotool",
        "debian": "sudo apt install xdotool",
        "arch":   "sudo pacman -S xdotool",
    },
}

_DISTRO_LABELS = (
    ("fedora", "Fedora"),
    ("debian", "Ubuntu/Debian"),
    ("arch",   "Arch"),
)


_ATOMIC_FEDORA_IDS = (
    "bazzite", "silverblue", "kinoite", "sericea",
    "onyx", "sway-atomic", "aurora", "bluefin",
)


def _read_os_release(os_release_text=None):
    if os_release_text is not None:
        return os_release_text
    try:
        with open("/etc/os-release", "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def detect_distro_family(os_release_text=None):
    """Return 'fedora', 'debian', 'arch', or None based on /etc/os-release."""
    text = _read_os_release(os_release_text)
    if not text:
        return None

    tokens = []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith(("ID=", "ID_LIKE=")):
            _, val = line.split("=", 1)
            val = val.strip().strip('"').strip("'").lower()
            tokens.extend(val.split())

    for tok in tokens:
        if tok in ("fedora", "rhel", "centos", "rocky", "almalinux", "nobara", "bazzite"):
            return "fedora"
        if tok in ("ubuntu", "debian", "pop", "linuxmint", "elementary", "zorin"):
            return "debian"
        if tok in ("arch", "endeavouros", "cachyos", "manjaro", "steamos", "garuda"):
            return "arch"
    return None


def is_ostree_fedora(os_release_text=None, ostree_booted_path="/run/ostree-booted"):
    """Return True on immutable Fedora/ostree desktops (Bazzite, Silverblue, Kinoite)."""
    if os_release_text is None and os.path.exists(ostree_booted_path):
        return detect_distro_family() == "fedora"
    text = _read_os_release(os_release_text)
    if not text:
        return False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith(("ID=", "VARIANT_ID=")):
            _, val = line.split("=", 1)
            val = val.strip().strip('"').strip("'").lower()
            if val in _ATOMIC_FEDORA_IDS:
                return True
    return False


def install_hint(feature, family=None, atomic=None):
    """Return a distro-specific package install command (or all 3 if unknown)."""
    cmds = _INSTALL_COMMANDS.get(feature, {})
    fam = family if family is not None else detect_distro_family()
    if fam in cmds:
        cmd = cmds[fam]
        if fam == "fedora":
            use_atomic = is_ostree_fedora() if (atomic is None and family is None) else bool(atomic)
            if use_atomic and cmd.startswith("sudo dnf install "):
                return "rpm-ostree install " + cmd[len("sudo dnf install "):]
        return cmd
    return "\n".join(
        f"  {label}: {cmds[key]}"
        for key, label in _DISTRO_LABELS
        if key in cmds
    )


def _format_hint_lines(feature, prefix="  "):
    """Format install_hint() with consistent indentation for console output."""
    hint = install_hint(feature)
    if "\n" in hint:
        return hint
    return f"{prefix}{hint}"


_IS_GNOME_DESKTOP = "gnome" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower()

# Wayland detection: if running under Wayland, force GDK to use the X11/XWayland
# backend. EVE Online on Linux always runs through Wine/Proton -> XWayland, so
# window capture via XComposite/XRender and GdkX11 works normally.
_WAYLAND_SESSION = bool(os.environ.get("WAYLAND_DISPLAY") or
                        os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland")
if _WAYLAND_SESSION:
    os.environ["GDK_BACKEND"] = "x11"
    print("[podsight] Wayland detected: running via XWayland backend.")
    print("[podsight] EVE clients (Wine/Proton) are XWayland windows, capture works normally.")
else:
    os.environ.setdefault("GDK_BACKEND", "x11")
    print("[podsight] X11 session detected.")

# Detect gtk-layer-shell for native Wayland OVERLAY support.
# The main process stays on x11 backend (Wnck requires it); layer-shell
# thumbnails run as subprocesses with GDK_BACKEND=wayland.
# We MUST call GtkLayerShell.is_supported() (not just import the typelib):
# GNOME Mutter does not implement zwlr_layer_shell_v1 even if the package is
# installed.
_LAYER_SHELL_AVAILABLE = False
_LAYER_SHELL_PROBE_STATUS = "not_wayland"
if _WAYLAND_SESSION:
    import subprocess as _sp, sys as _sys
    _LAYER_SHELL_PROBE_STATUS = "missing"
    try:
        _r = _sp.run(
            [_sys.executable, "-c",
             "import os; os.environ['GDK_BACKEND']='wayland';"
             "import gi; gi.require_version('Gtk','3.0');"
             "gi.require_version('GtkLayerShell','0.1');"
             "from gi.repository import Gtk, GtkLayerShell;"
             "Gtk.init([]);"
             "print('supported' if GtkLayerShell.is_supported() else 'unsupported')"],
            capture_output=True, timeout=5)
        if b"supported" in _r.stdout and b"unsupported" not in _r.stdout:
            _LAYER_SHELL_AVAILABLE = True
            _LAYER_SHELL_PROBE_STATUS = "supported"
        elif b"unsupported" in _r.stdout:
            _LAYER_SHELL_PROBE_STATUS = "unsupported"
    except Exception:
        pass
    del _sp, _sys
    if _LAYER_SHELL_AVAILABLE:
        print("[podsight] gtk-layer-shell supported: thumbnails will use Wayland OVERLAY (above fullscreen).")
    elif _LAYER_SHELL_PROBE_STATUS == "unsupported":
        print("[podsight] Wayland compositor does not support gtk-layer-shell (e.g., GNOME Mutter): using XWayland windows.")
    elif _IS_GNOME_DESKTOP:
        print("[podsight] GNOME Wayland detected (Mutter does not support gtk-layer-shell): using XWayland windows.")
    else:
        print("[podsight] gtk-layer-shell not found: thumbnails may go under Fixed Window EVE.")
        print(f"[podsight] {_format_hint_lines('layer_shell', prefix='')}")

import gi
try:
    gi.require_version('Gtk', '3.0')
    gi.require_version('Wnck', '3.0')
    gi.require_version('GdkX11', '3.0')
except ValueError as _e:
    missing = str(_e)
    print(f"\n[podsight] ERROR: Missing GObject Introspection typelib: {missing}")
    print("  Install the required system packages and try again:")
    print(_format_hint_lines("core"))
    raise SystemExit(1)
from gi.repository import Gtk, Gdk, GdkPixbuf, Wnck, GLib, GdkX11, Gio
import ctypes, ctypes.util, json, tempfile

# CLI flags / identifiers -------------------------------------------------
DEBUG_CAPTURE = "--debug" in os.sys.argv
IPC_DEBUG = os.environ.get("EVE_PREVIEW_IPC_DEBUG", "").lower() in ("1", "true", "yes", "on")
IPC_DEBUG = IPC_DEBUG or os.environ.get("PODSIGHT_IPC_DEBUG", "").lower() in ("1", "true", "yes", "on")

SELF_PID = os.getpid()
# Basename of the launched script (argv[0]) — used to avoid capturing our
# own windows. __file__ would name this module, not the entry point.
SCRIPT_BASENAME = os.path.basename(os.sys.argv[0] or "podsight.py")

# ---------------------------------------------------------------------------
# Xlib helpers — own display connection (avoids GDK pointer casting issues)
# ---------------------------------------------------------------------------
_xlib      = None
_xlib_dpy  = None   # our own Display* for XQueryTree / child discovery
_x_error_callbacks   = {}    # int(Display*) -> callable(dpy, ev)
_x_error_handler_ref = None  # keep CFUNCTYPE alive (GC guard)
_kwin_dbus_supported = None  # tri-state cache: None / True / False
_KWIN_SCRIPT_NAME    = "podsight_activate"


def _dpy_key(dpy):
    """Normalize a ctypes Display* pointer (int or c_void_p) to an int key."""
    if dpy is None:
        return 0
    if isinstance(dpy, ctypes.c_void_p):
        return dpy.value or 0
    return int(dpy)


def _get_xlib():
    global _xlib
    if _xlib is None:
        path = ctypes.util.find_library("X11")
        if path:
            _xlib = ctypes.CDLL(path)
            _xlib.XOpenDisplay.restype  = ctypes.c_void_p
            _xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
            _xlib.XQueryTree.restype    = ctypes.c_int
            _xlib.XFree.restype         = ctypes.c_int
            _xlib.XSetErrorHandler.restype  = ctypes.c_void_p
            _xlib.XSetErrorHandler.argtypes = [ctypes.c_void_p]
    return _xlib


def _dispatch_x_error(err_dpy, err_ev):
    """Route process-global libX11 errors to the callback for `err_dpy`."""
    cb = _x_error_callbacks.get(_dpy_key(err_dpy))
    if cb is not None:
        try:
            cb(err_dpy, err_ev)
        except Exception:
            pass
    return 0


def register_x_error_handler(dpy, callback):
    """Register a non-fatal X11 error callback for a specific Display*.

    XSetErrorHandler is process-global in libX11, so modules opening separate
    Display connections (capture, hotkeys) must share one dispatcher instead
    of overwriting each other's handler.
    """
    global _x_error_handler_ref
    key = _dpy_key(dpy)
    if not key:
        return
    _x_error_callbacks[key] = callback
    if _x_error_handler_ref is None:
        xlib = _get_xlib()
        if not xlib:
            return
        handler_type = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
        _x_error_handler_ref = handler_type(_dispatch_x_error)
        xlib.XSetErrorHandler(_x_error_handler_ref)


def unregister_x_error_handler(dpy):
    """Remove a previously registered Display* error callback."""
    key = _dpy_key(dpy)
    if key:
        _x_error_callbacks.pop(key, None)

def _xlib_display():
    global _xlib_dpy
    if _xlib_dpy is None:
        xlib = _get_xlib()
        if xlib:
            _xlib_dpy = xlib.XOpenDisplay(None)
    return _xlib_dpy

def _net_activate_window(xid, timestamp=0):
    """Send _NET_ACTIVE_WINDOW ClientMessage to bring an XWayland window forward.

    This is what wmctrl/xdotool do internally. We use it instead of Wnck so we
    have full control over the message fields (source=1 = direct user action,
    which KWin respects even with focus-stealing-prevention enabled).

    If the X11 window is currently unmapped (e.g. EVE's loading screen
    temporarily withdraws the XWayland surface), XMapWindow re-maps it first so
    that XSetInputFocus and the WM activation message can both succeed.
    """
    xlib = _get_xlib()
    dpy  = _xlib_display()
    if not xlib or not dpy:
        return False
    try:
        xlib.XDefaultRootWindow.restype  = ctypes.c_ulong
        xlib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        xlib.XInternAtom.restype  = ctypes.c_ulong
        xlib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        xlib.XSendEvent.restype   = ctypes.c_int
        xlib.XRaiseWindow.restype = ctypes.c_int
        xlib.XFlush.restype       = ctypes.c_int

        # Map the window in case it is currently unmapped (loading screen).
        try:
            xlib.XMapWindow.restype  = ctypes.c_int
            xlib.XMapWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            xlib.XMapWindow(ctypes.c_void_p(dpy), ctypes.c_ulong(xid))
        except Exception:
            pass

        root = xlib.XDefaultRootWindow(ctypes.c_void_p(dpy))
        atom = xlib.XInternAtom(ctypes.c_void_p(dpy), b"_NET_ACTIVE_WINDOW", False)

        # XClientMessageEvent — pad the struct to 96 bytes (XEvent union size).
        class _MsgData(ctypes.Union):
            _fields_ = [("l", ctypes.c_long * 5), ("b", ctypes.c_char * 20)]

        class _XClientMsg(ctypes.Structure):
            _fields_ = [
                ("type",         ctypes.c_int),
                ("serial",       ctypes.c_ulong),
                ("send_event",   ctypes.c_int),
                ("display",      ctypes.c_void_p),
                ("window",       ctypes.c_ulong),
                ("message_type", ctypes.c_ulong),
                ("format",       ctypes.c_int),
                ("data",         _MsgData),
                ("_pad",         ctypes.c_char * 64),  # XEvent is 96 bytes min
            ]

        ev = _XClientMsg()
        ev.type         = 33   # ClientMessage
        ev.send_event   = 1
        ev.display      = dpy
        ev.window       = xid
        ev.message_type = atom
        ev.format       = 32
        ev.data.l[0]    = 1          # source=1: direct user action (KWin honours this)
        ev.data.l[1]    = timestamp  # real X11 server timestamp avoids FSP rejection
        ev.data.l[2]    = 0          # currently active window (unknown)

        mask = 0x80000 | 0x100000  # SubstructureNotify | SubstructureRedirect
        xlib.XSendEvent(ctypes.c_void_p(dpy), root, 0, mask, ctypes.byref(ev))
        xlib.XRaiseWindow(ctypes.c_void_p(dpy), ctypes.c_ulong(xid))
        # XSetInputFocus: directly assign X11 keyboard focus — bypasses WM
        # focus-stealing-prevention (works for XWayland windows because the
        # XWayland compositor bridges X11 focus to Wayland seat focus).
        try:
            xlib.XSetInputFocus.restype  = ctypes.c_int
            xlib.XSetInputFocus.argtypes = [
                ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
            xlib.XSetInputFocus(
                ctypes.c_void_p(dpy), ctypes.c_ulong(xid),
                1,          # RevertToPointerRoot
                timestamp,  # use same real timestamp
            )
        except Exception:
            pass
        # WM_TAKE_FOCUS: some Wine windows use ICCCM protocol and won't respond
        # to XSetInputFocus alone.  Send them a ClientMessage as well so they
        # know they're being asked to accept focus.
        try:
            wm_protocols  = xlib.XInternAtom(ctypes.c_void_p(dpy), b"WM_PROTOCOLS",  False)
            wm_take_focus = xlib.XInternAtom(ctypes.c_void_p(dpy), b"WM_TAKE_FOCUS", False)

            class _MsgData2(ctypes.Union):
                _fields_ = [("l", ctypes.c_long * 5), ("b", ctypes.c_char * 20)]

            class _XTakeFocus(ctypes.Structure):
                _fields_ = [
                    ("type",         ctypes.c_int),
                    ("serial",       ctypes.c_ulong),
                    ("send_event",   ctypes.c_int),
                    ("display",      ctypes.c_void_p),
                    ("window",       ctypes.c_ulong),
                    ("message_type", ctypes.c_ulong),
                    ("format",       ctypes.c_int),
                    ("data",         _MsgData2),
                    ("_pad",         ctypes.c_char * 64),
                ]

            tf = _XTakeFocus()
            tf.type         = 33   # ClientMessage
            tf.send_event   = 1
            tf.display      = dpy
            tf.window       = xid
            tf.message_type = wm_protocols
            tf.format       = 32
            tf.data.l[0]    = wm_take_focus
            tf.data.l[1]    = timestamp if timestamp else 1
            xlib.XSendEvent(ctypes.c_void_p(dpy), ctypes.c_ulong(xid), False, 0, ctypes.byref(tf))
        except Exception:
            pass

        xlib.XFlush(ctypes.c_void_p(dpy))
        return True
    except Exception as e:
        print(f"[activate] xlib error: {e}")
        return False


def _build_kwin_activate_script(title, pid=0):
    """Build a short KWin 6 JS snippet that activates the matching window."""
    title_js = json.dumps(str(title or ""))
    pid_int = int(pid or 0)
    return (
        "(function() {\n"
        f"  var targetTitle = {title_js};\n"
        f"  var targetPid = {pid_int};\n"
        "  var wins = workspace.windowList();\n"
        "  var fallback = null;\n"
        "  for (var i = 0; i < wins.length; i++) {\n"
        "    var w = wins[i];\n"
        "    if (!w || w.caption !== targetTitle) continue;\n"
        "    if (targetPid && w.pid === targetPid) {\n"
        "      if (w.minimized) w.minimized = false;\n"
        "      workspace.activeWindow = w;\n"
        "      return;\n"
        "    }\n"
        "    if (!fallback) fallback = w;\n"
        "  }\n"
        "  if (fallback) {\n"
        "    if (fallback.minimized) fallback.minimized = false;\n"
        "    workspace.activeWindow = fallback;\n"
        "  }\n"
        "})();\n"
    )


def _kwin_activate_window(title, pid=0):
    """Activate a window natively through KWin's D-Bus Scripting API (Plasma 6).

    On KWin 6.5+ Wayland, clicks on a layer-shell overlay do not grant XWayland
    an activation token, so untrusted wmctrl/xdotool _NET_ACTIVE_WINDOW calls
    can be ignored or reverted. Setting workspace.activeWindow inside KWin
    bypasses XWayland focus-stealing checks cleanly. Returns True if KWin
    executed the activation script, False on non-KWin desktops or errors.
    """
    global _kwin_dbus_supported
    if not _WAYLAND_SESSION or not title:
        return False
    if _kwin_dbus_supported is False:
        return False

    tmp_path = None
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        if _kwin_dbus_supported is None:
            owner = bus.call_sync(
                "org.freedesktop.DBus", "/org/freedesktop/DBus",
                "org.freedesktop.DBus", "NameHasOwner",
                GLib.Variant("(s)", ("org.kde.KWin",)),
                GLib.VariantType("(b)"),
                Gio.DBusCallFlags.NONE, 1000, None,
            ).unpack()[0]
            _kwin_dbus_supported = bool(owner)
            if not _kwin_dbus_supported:
                return False

        # Ensure any previous script instance is unloaded before loading.
        try:
            bus.call_sync(
                "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting",
                "unloadScript", GLib.Variant("(s)", (_KWIN_SCRIPT_NAME,)),
                None, Gio.DBusCallFlags.NONE, 1000, None,
            )
        except Exception:
            pass

        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8",
            prefix="podsight_kwin_", suffix=".js", delete=False,
        ) as tf:
            tf.write(_build_kwin_activate_script(title, pid))
            tmp_path = tf.name

        res = bus.call_sync(
            "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting",
            "loadScript", GLib.Variant("(ss)", (tmp_path, _KWIN_SCRIPT_NAME)),
            GLib.VariantType("(i)"),
            Gio.DBusCallFlags.NONE, 1000, None,
        )
        script_id = res.unpack()[0]
        if script_id < 0:
            return False

        try:
            # KWin 6 exposes /Scripting/Script<id>.run(); fall back to Scripting.start().
            try:
                bus.call_sync(
                    "org.kde.KWin", f"/Scripting/Script{script_id}",
                    "org.kde.kwin.Script", "run",
                    None, None, Gio.DBusCallFlags.NONE, 1000, None,
                )
            except Exception:
                bus.call_sync(
                    "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting",
                    "start", None, None, Gio.DBusCallFlags.NONE, 1000, None,
                )
        finally:
            try:
                bus.call_sync(
                    "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting",
                    "unloadScript", GLib.Variant("(s)", (_KWIN_SCRIPT_NAME,)),
                    None, Gio.DBusCallFlags.NONE, 1000, None,
                )
            except Exception:
                pass
        return True
    except Exception as e:
        print(f"[activate] kwin dbus error: {e}", flush=True)
        return False
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

def _get_child_xids(parent_xid):
    """Return list of direct child XIDs (empty list if none / error)."""
    xlib = _get_xlib()
    dpy  = _xlib_display()
    if not xlib or not dpy:
        return []
    try:
        root_out   = ctypes.c_ulong(0)
        parent_out = ctypes.c_ulong(0)
        children_p = ctypes.c_void_p(0)
        n_children = ctypes.c_uint(0)
        xlib.XQueryTree(
            ctypes.c_void_p(dpy),
            ctypes.c_ulong(parent_xid),
            ctypes.byref(root_out),
            ctypes.byref(parent_out),
            ctypes.byref(children_p),
            ctypes.byref(n_children),
        )
        count = n_children.value
        if count == 0 or not children_p.value:
            return []
        xids = list((ctypes.c_ulong * count).from_address(children_p.value))
        xlib.XFree(ctypes.c_void_p(children_p.value))
        return xids
    except Exception:
        return []

