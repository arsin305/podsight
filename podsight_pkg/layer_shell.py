"""Wayland layer-shell OVERLAY support.

Runs a single shared GDK_BACKEND=wayland helper daemon that manages all
thumbnail OVERLAY windows keyed by XID, using length-prefixed binary frames
(raw RGB/RGBA bytes, no base64 or alpha expansion) and per-XID coalescing.
"""
from collections import deque as _deque
import os
import subprocess as _subproc
import sys as _sys
import threading as _threading
import time

from . import platform  # noqa: F401 — env/gi setup must run first
from .platform import IPC_DEBUG
from gi.repository import GLib

# ---------------------------------------------------------------------------
# gtk-layer-shell shared helper daemon script
# One instance of this script runs with GDK_BACKEND=wayland and hosts every
# active thumbnail as a GtkLayerShell OVERLAY window keyed by XID.
#
# Wire protocol (parent -> helper on stdin.buffer):
#   ADD <xid> <x> <y> <w> <h>\n
#   REMOVE <xid>\n
#   POS <xid> <x> <y>\n
#   SIZE <xid> <w> <h>\n
#   ACTIVE <xid> <0|1> <color> [width]\n
#   OPACITY <xid> <alpha>\n
#   TITLE <xid> [text]\n
#   HOTKEY <xid> [text]\n
#   PINNED <xid> <0|1>\n
#   SNAP <xid> <grid_px> <0|1>\n
#   RECTS <xid> [x,y,w,h;...]\n
#   SHOW <xid>\n
#   HIDE <xid>\n
#   BINFRAME <xid> <w> <h> <rowstride> <has_alpha:0|1> <nbytes>\n<raw bytes>
#   QUIT\n
#
# Wire protocol (helper -> parent on stdout):
#   <xid> CLICK|CTRL_CLICK|MCLICK|ENTER|LEAVE\n
#   <xid> POS <x> <y>\n
#   <xid> DRAGEND <x> <y>\n
# ---------------------------------------------------------------------------
_LAYER_SHELL_HELPER = r"""
import sys, os, threading, time as _time
os.environ.setdefault("GDK_BACKEND", "wayland")

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('GtkLayerShell', '0.1')
from gi.repository import Gtk, Gdk, GdkPixbuf, GtkLayerShell, GLib

try:
    import cairo as _cairo
    _OP_SOURCE = _cairo.OPERATOR_SOURCE
except Exception:
    _OP_SOURCE = 1

_LBL_CSS = Gtk.CssProvider()
_LBL_CSS.load_from_data(
    b"label { background: rgba(0,0,0,0.7); color: white;"
    b"  padding: 4px 8px; border-radius: 3px; font-size: 11px; }"
)

_HK_CSS = Gtk.CssProvider()
_HK_CSS.load_from_data(
    b"label { background: rgba(0,0,0,0.78); color: #7dd3fc;"
    b"  padding: 3px 0; font-size: 11px; font-weight: bold; }"
)

_stdout_lock = threading.Lock()


def _get_monitors():
    # Return [(Gdk.Monitor, x, y, w, h), ...] for all Wayland outputs.
    display = Gdk.Display.get_default()
    if display is None:
        return []
    out = []
    for i in range(display.get_n_monitors()):
        mon = display.get_monitor(i)
        if mon is None:
            continue
        geo = mon.get_geometry()
        out.append((mon, int(geo.x), int(geo.y), int(geo.width), int(geo.height)))
    return out


def _map_global_to_monitor(x, y, w, h, monitors):
    # Translate global (x, y) into (monitor, local_x, local_y, global_x, global_y).
    # Picks the output containing the thumbnail's center (falling back to top-left,
    # then the nearest output if out of bounds) and clamps local margins so the
    # thumbnail stays visible on that output.
    x, y = int(x), int(y)
    w, h = max(1, int(w)), max(1, int(h))
    if not monitors:
        gx, gy = max(0, x), max(0, y)
        return None, gx, gy, gx, gy

    cx = x + w / 2.0
    cy = y + h / 2.0
    chosen = None
    for entry in monitors:
        _mon, mx, my, mw, mh = entry
        if mx <= cx < mx + mw and my <= cy < my + mh:
            chosen = entry
            break
    if chosen is None:
        for entry in monitors:
            _mon, mx, my, mw, mh = entry
            if mx <= x < mx + mw and my <= y < my + mh:
                chosen = entry
                break
    if chosen is None:
        def _dist_sq(entry):
            _mon, mx, my, mw, mh = entry
            dx = 0 if mx <= x <= mx + mw else (mx - x if x < mx else x - (mx + mw))
            dy = 0 if my <= y <= my + mh else (my - y if y < my else y - (my + mh))
            return dx * dx + dy * dy
        chosen = min(monitors, key=_dist_sq)

    mon, mx, my, mw, mh = chosen
    max_lx = max(0, mw - w)
    max_ly = max(0, mh - h)
    local_x = max(0, min(x - mx, max_lx))
    local_y = max(0, min(y - my, max_ly))
    return mon, local_x, local_y, mx + local_x, my + local_y


def _monitors_bounds(monitors):
    # Return (min_x, min_y, max_x, max_y) union across all outputs, or None.
    if not monitors:
        return None
    min_x = min(mx for _m, mx, _my, _mw, _mh in monitors)
    min_y = min(my for _m, _mx, my, _mw, _mh in monitors)
    max_x = max(mx + mw for _m, mx, _my, mw, _mh in monitors)
    max_y = max(my + mh for _m, _mx, my, _mw, mh in monitors)
    return min_x, min_y, max_x, max_y


class _Thumb(Gtk.Window):
    def __init__(self, xid, x=0, y=0, w=320, h=200):
        super().__init__()
        self._xid = xid
        self._shown_once = False
        self._monitor = None
        self._w = int(w)
        self._h = int(h)

        GtkLayerShell.init_for_window(self)
        GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY)
        GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.LEFT, True)
        GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.TOP, True)
        GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.NONE)
        self.set_decorated(False)

        self._opacity = 1.0
        self._rgba_enabled = False
        visual = self.get_screen().get_rgba_visual()
        if visual is not None:
            self.set_visual(visual)
            self.set_app_paintable(True)
            self._rgba_enabled = True
            self.connect("draw", self._draw_bg)

        # Overlay: image + character name label
        self._ov = Gtk.Overlay()
        self._img = Gtk.Image()
        self._ov.add(self._img)

        self._lbl = Gtk.Label()
        self._lbl.set_halign(Gtk.Align.CENTER)
        self._lbl.set_valign(Gtk.Align.START)
        self._lbl.set_margin_top(4)
        self._lbl.get_style_context().add_provider(
            _LBL_CSS, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        self._lbl.set_no_show_all(True)
        self._ov.add_overlay(self._lbl)

        # Bottom hotkey bar (full-width strip, hidden until HOTKEY is sent)
        self._hk = Gtk.Label()
        self._hk.set_halign(Gtk.Align.FILL)
        self._hk.set_valign(Gtk.Align.END)
        self._hk.get_style_context().add_provider(
            _HK_CSS, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        self._hk.set_no_show_all(True)
        self._ov.add_overlay(self._hk)

        # Pin indicator (top-right), shown while the thumbnail is pinned
        self._pin_lbl = Gtk.Label(label="\U0001F4CC")
        self._pin_lbl.set_halign(Gtk.Align.END)
        self._pin_lbl.set_valign(Gtk.Align.START)
        self._pin_lbl.set_margin_top(4)
        self._pin_lbl.set_margin_end(6)
        self._pin_lbl.set_no_show_all(True)
        self._ov.add_overlay(self._pin_lbl)

        self.add(self._ov)

        # Border drawn via Cairo.
        # IMPORTANT: connect_after so our draw runs AFTER children paint —
        # connect() fires before the default handler (SIGNAL_RUN_LAST) which
        # draws children, so a plain connect() puts the border UNDER the image.
        self._border_color = None
        self._border_width = 4
        self.connect_after("draw", self._draw_border)

        # Drag / click state
        self._mx = self._my = 0
        self._last_drag_x = self._last_drag_y = 0.0
        self._drag_dist = 0.0
        self._drag = False
        self._ctrl = False
        self._btn_down = False
        self._pinned = False
        self._grid = 0          # live grid snap, 0 = off
        self._edge = False      # live edge magnetism
        self._rects = []        # sibling rectangles for edge snapping
        self._fx = 0.0          # unquantized drag position (grid math needs
        self._fy = 0.0          # deltas to accumulate BEFORE quantization)
        self._last_click_emit = 0.0   # debounce: ignore rapid repeat clicks

        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK |
            Gdk.EventMask.BUTTON_RELEASE_MASK |
            Gdk.EventMask.POINTER_MOTION_MASK |
            Gdk.EventMask.ENTER_NOTIFY_MASK |
            Gdk.EventMask.LEAVE_NOTIFY_MASK
        )
        self.connect("button-press-event", self._on_press)
        self.connect("button-release-event", self._on_release)
        self.connect("motion-notify-event", self._on_motion)
        self.connect("enter-notify-event", self._on_enter)
        self.connect("leave-notify-event", self._on_leave)

        self.set_default_size(w, h)
        self.resize(w, h)
        self.set_pos(x, y)

    def show_thumb(self):
        if not self._shown_once:
            self._shown_once = True
            self.show_all()
        else:
            self.show()

    def set_pos(self, x, y, allow_monitor_switch=True):
        monitors = _get_monitors()
        w, h = self._w, self._h
        try:
            cur_w, cur_h = self.get_size()
            if cur_w > 1 and cur_h > 1:
                w, h = cur_w, cur_h
        except Exception:
            pass

        if not allow_monitor_switch and self._monitor is not None and monitors:
            # Stay on the active output during a live drag so gtk-layer-shell
            # does not hide/recreate the layer surface and break pointer grab.
            cur_list = [m for m in monitors if m[0] == self._monitor]
            if cur_list:
                mon, local_x, local_y, gx, gy = _map_global_to_monitor(
                    x, y, w, h, cur_list
                )
                self._mx, self._my = int(x), int(y)
                GtkLayerShell.set_margin(self, GtkLayerShell.Edge.LEFT, local_x)
                GtkLayerShell.set_margin(self, GtkLayerShell.Edge.TOP, local_y)
                return

        mon, local_x, local_y, gx, gy = _map_global_to_monitor(x, y, w, h, monitors)
        if mon is not None and mon != self._monitor:
            GtkLayerShell.set_monitor(self, mon)
            self._monitor = mon
        self._mx, self._my = gx, gy
        GtkLayerShell.set_margin(self, GtkLayerShell.Edge.LEFT, local_x)
        GtkLayerShell.set_margin(self, GtkLayerShell.Edge.TOP, local_y)

    def set_size(self, w, h):
        self._w, self._h = int(w), int(h)
        try:
            pb = self._img.get_pixbuf()
            if pb and (pb.get_width() != w or pb.get_height() != h):
                scaled = pb.scale_simple(w, h, GdkPixbuf.InterpType.BILINEAR)
                if scaled:
                    self._img.set_from_pixbuf(scaled)
        except Exception:
            pass
        self.resize(w, h)

    def set_frame(self, w, h, rs, has_alpha, data):
        # new_from_bytes() wraps data in a GLib.Bytes that the pixbuf keeps
        # alive — unlike new_from_data(destroy_fn=None) which holds a raw
        # pointer that Python's GC can free while the pixbuf still uses it.
        try:
            pb = GdkPixbuf.Pixbuf.new_from_bytes(
                GLib.Bytes.new(data),
                GdkPixbuf.Colorspace.RGB, bool(has_alpha), 8, w, h, rs)
            self._img.set_from_pixbuf(pb)
        except Exception as e:
            sys.stderr.write(f"frame [{self._xid}]: {e}\n")

    def set_active(self, is_active, color, width=4):
        self._border_color = color if is_active else None
        try:
            self._border_width = max(1, min(12, int(width)))
        except (TypeError, ValueError):
            self._border_width = 4
        self.queue_draw()

    def set_opacity_val(self, alpha):
        alpha = max(0.2, min(1.0, float(alpha)))
        self._opacity = alpha
        if self._rgba_enabled:
            self._ov.set_opacity(alpha)
        else:
            try:
                super().set_opacity(alpha)
            except Exception:
                pass
        self.queue_draw()

    def _draw_bg(self, _w, cr):
        if self._rgba_enabled:
            cr.save()
            cr.set_operator(_OP_SOURCE)
            cr.set_source_rgba(0.0, 0.0, 0.0, 0.0)
            cr.paint()
            cr.restore()
        return False

    def set_title(self, title):
        if title:
            escaped = GLib.markup_escape_text(title)
            self._lbl.set_markup(f"<b>{escaped}</b>")
            self._lbl.show()
        else:
            self._lbl.hide()

    def set_hotkey(self, text):
        if text:
            self._hk.set_text(text)
            self._hk.show()
        else:
            self._hk.hide()

    def set_pinned(self, pinned):
        self._pinned = pinned
        self._pin_lbl.show() if pinned else self._pin_lbl.hide()

    def set_snap(self, grid, edge):
        self._grid = grid
        self._edge = edge

    def set_rects(self, rects):
        self._rects = rects

    def _draw_border(self, w, cr):
        if not self._border_color:
            return False
        try:
            h = self._border_color.lstrip('#')
            r, g, b = (int(h[i:i+2], 16) / 255.0 for i in (0, 2, 4))
        except Exception:
            return False
        alloc = w.get_allocation()
        bw = max(1, int(self._border_width))
        half = bw / 2.0
        cr.set_source_rgba(r, g, b, 1.0)
        cr.set_line_width(bw)
        cr.rectangle(half, half, max(0.0, alloc.width - bw), max(0.0, alloc.height - bw))
        cr.stroke()
        return False  # allow default rendering

    def _emit(self, msg):
        try:
            with _stdout_lock:
                sys.stdout.write(f"{self._xid} {msg}\n")
                sys.stdout.flush()
        except Exception:
            pass

    def _on_press(self, w, ev):
        if ev.button in (1, 3):
            self._ctrl = bool(ev.state & Gdk.ModifierType.CONTROL_MASK)
            # Seed the relative-motion reference with the surface-local press
            # position.  All drag movement is tracked as deltas between
            # consecutive motion events — no absolute coordinates needed.
            self._last_drag_x = ev.x
            self._last_drag_y = ev.y
            self._drag_dist = 0.0
            self._drag = False
            self._btn_down = True
            self._fx = float(self._mx)
            self._fy = float(self._my)
            return True
        if ev.button == 2:
            return True   # consume; MCLICK emitted on release
        return False

    def _on_motion(self, w, ev):
        if not self._btn_down:
            return False
        dx = ev.x - self._last_drag_x
        dy = ev.y - self._last_drag_y
        self._last_drag_x = ev.x
        self._last_drag_y = ev.y
        self._drag_dist += abs(dx) + abs(dy)
        if self._drag_dist > 4:
            self._drag = True
        if self._drag:
            if self._pinned:
                return True   # pinned: consume motion, never move
            # Accumulate raw motion in floats; quantizing the accumulator
            # itself would round every small delta back to the same cell
            # and freeze the window (the v1 grid bug).
            mw, mh = self.get_size()
            bounds = _monitors_bounds(_get_monitors())
            if bounds is not None:
                min_x, min_y, max_x, max_y = bounds
                self._fx = max(float(min_x), min(self._fx + dx, float(max(min_x, max_x - mw))))
                self._fy = max(float(min_y), min(self._fy + dy, float(max(min_y, max_y - mh))))
            else:
                self._fx = max(0.0, self._fx + dx)
                self._fy = max(0.0, self._fy + dy)
            nx, ny = int(self._fx), int(self._fy)
            if self._grid:
                g = self._grid
                nx = int(round(self._fx / g)) * g
                ny = int(round(self._fy / g)) * g
            if self._edge and self._rects:
                D = 12
                for (ox, oy, ow, oh) in self._rects:
                    v_overlap = not (ny + mh < oy or ny > oy + oh)
                    h_overlap = not (nx + mw < ox or nx > ox + ow)
                    if v_overlap and abs(nx - (ox + ow)) <= D:
                        nx = ox + ow
                    elif v_overlap and abs((nx + mw) - ox) <= D:
                        nx = ox - mw
                    if h_overlap and abs(ny - (oy + oh)) <= D:
                        ny = oy + oh
                    elif h_overlap and abs((ny + mh) - oy) <= D:
                        ny = oy - mh
                    if abs(ny - oy) <= D and (nx == ox + ow or nx + mw == ox):
                        ny = oy
                    if abs(nx - ox) <= D and (ny == oy + oh or ny + mh == oy):
                        nx = ox
                if bounds is not None:
                    min_x, min_y, max_x, max_y = bounds
                    nx = max(min_x, min(nx, max(min_x, max_x - mw)))
                    ny = max(min_y, min(ny, max(min_y, max_y - mh)))
                else:
                    nx = max(0, nx)
                    ny = max(0, ny)
            if nx != self._mx or ny != self._my:
                self.set_pos(nx, ny, allow_monitor_switch=False)
                self._emit(f"POS {self._mx} {self._my}")
        return True

    def _on_release(self, w, ev):
        if ev.button in (1, 3):
            was_drag = self._drag
            if not was_drag and ev.button == 1:
                # Debounce: GTK generates PRESS+RELEASE twice for a double-click
                # event, which would send CLICK twice in rapid succession and
                # trigger multiple wmctrl/focus calls.  Suppress any CLICK that
                # arrives within 400 ms of the previous one.
                now = _time.monotonic()
                if now - self._last_click_emit >= 0.4:
                    self._last_click_emit = now
                    msg = "CTRL_CLICK" if self._ctrl else "CLICK"
                    # Defer emission by one idle tick so Wayland pointer release
                    # completes cleanly before the compositor switches focus.
                    GLib.idle_add(lambda m=msg: (self._emit(m), False)[1])
            self._drag = False
            self._btn_down = False
            # If drag just ended, finalize any monitor switch cleanly before
            # emitting DRAGEND, and fire ENTER so hover-zoom debounce resets.
            if was_drag:
                self.set_pos(self._mx, self._my, allow_monitor_switch=True)
                self._emit(f"POS {self._mx} {self._my}")
                self._emit(f"DRAGEND {self._mx} {self._my}")
                self._emit("ENTER")
            return True
        if ev.button == 2:
            self._emit("MCLICK")
            return True
        return False

    def _on_enter(self, w, ev):
        if self._btn_down:
            # The compositor sends LEAVE+ENTER when our set_pos() moves the
            # window under the cursor.  ENTER fires AFTER the compositor has
            # applied the new margin, so ev.x is already in the new surface-
            # local frame.  Re-anchor the drag reference here so the next
            # motion event's delta is relative to the correct origin.
            self._last_drag_x = ev.x
            self._last_drag_y = ev.y
            # Do NOT emit ENTER during a drag — prevents zoom thrash as the
            # window moves through LEAVE+ENTER cycles on every set_pos().
            return False
        self._emit("ENTER")
        return False

    def _on_leave(self, w, ev):
        if self._btn_down:
            return False   # suppress zoom-out during drag
        self._emit("LEAVE")
        return False


_thumbs = {}                  # xid (str) -> _Thumb (GTK main thread only)
_frame_lock = threading.Lock()
_pending_frames = {}          # xid (str) -> (w, h, rs, has_alpha, bytes)
_frame_scheduled = set()      # xids that already have a pending _drain_frame


def _drain_frame(xid):
    with _frame_lock:
        frame = _pending_frames.pop(xid, None)
        _frame_scheduled.discard(xid)
    win = _thumbs.get(xid)
    if win is not None and frame is not None:
        win.set_frame(*frame)
    return False


def _cmd_add(xid, x, y, w, h):
    old = _thumbs.pop(xid, None)
    if old is not None:
        old.destroy()
    _thumbs[xid] = _Thumb(xid, x, y, w, h)
    return False


def _cmd_remove(xid):
    with _frame_lock:
        _pending_frames.pop(xid, None)
        _frame_scheduled.discard(xid)
    win = _thumbs.pop(xid, None)
    if win is not None:
        win.destroy()
    return False


def _cmd_call(xid, method_name, *args):
    win = _thumbs.get(xid)
    if win is not None:
        getattr(win, method_name)(*args)
    return False


def _cmd_quit():
    with _frame_lock:
        _pending_frames.clear()
        _frame_scheduled.clear()
    for win in list(_thumbs.values()):
        try:
            win.destroy()
        except Exception:
            pass
    _thumbs.clear()
    Gtk.main_quit()
    return False


def _read_exact(buf, n):
    if n <= 0:
        return b""
    chunks = []
    remaining = n
    while remaining > 0:
        chunk = buf.read(remaining)
        if not chunk:
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return chunks[0] if len(chunks) == 1 else b"".join(chunks)


def _reader():
    buf = sys.stdin.buffer
    while True:
        raw = buf.readline()
        if not raw:
            break
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        if not line:
            continue
        cmd, _, rest = line.partition(" ")
        try:
            if cmd == "BINFRAME":
                parts = rest.split(" ")
                if len(parts) != 6:
                    continue
                xid = parts[0]
                w, h, rs = int(parts[1]), int(parts[2]), int(parts[3])
                has_alpha = (parts[4] == "1")
                nbytes = int(parts[5])
                data = _read_exact(buf, nbytes)
                if data is None:
                    break
                with _frame_lock:
                    _pending_frames[xid] = (w, h, rs, has_alpha, data)
                    if xid not in _frame_scheduled:
                        _frame_scheduled.add(xid)
                        GLib.idle_add(_drain_frame, xid)
            elif cmd == "ADD":
                parts = rest.split(" ")
                if len(parts) == 5:
                    GLib.idle_add(
                        _cmd_add, parts[0],
                        int(parts[1]), int(parts[2]),
                        int(parts[3]), int(parts[4]),
                    )
            elif cmd == "REMOVE":
                xid = rest.strip()
                if xid:
                    with _frame_lock:
                        _pending_frames.pop(xid, None)
                    GLib.idle_add(_cmd_remove, xid)
            elif cmd == "POS":
                parts = rest.split(" ")
                if len(parts) == 3:
                    GLib.idle_add(_cmd_call, parts[0], "set_pos", int(parts[1]), int(parts[2]))
            elif cmd == "SIZE":
                parts = rest.split(" ")
                if len(parts) == 3:
                    GLib.idle_add(_cmd_call, parts[0], "set_size", int(parts[1]), int(parts[2]))
            elif cmd == "ACTIVE":
                parts = rest.split(" ")
                if len(parts) >= 3:
                    width = int(parts[3]) if len(parts) >= 4 else 4
                    GLib.idle_add(_cmd_call, parts[0], "set_active", parts[1] == "1", parts[2], width)
            elif cmd == "OPACITY":
                parts = rest.split(" ")
                if len(parts) == 2:
                    GLib.idle_add(_cmd_call, parts[0], "set_opacity_val", float(parts[1]))
            elif cmd == "TITLE":
                xid, _, text = rest.partition(" ")
                if xid:
                    GLib.idle_add(_cmd_call, xid, "set_title", text)
            elif cmd == "HOTKEY":
                xid, _, text = rest.partition(" ")
                if xid:
                    GLib.idle_add(_cmd_call, xid, "set_hotkey", text)
            elif cmd == "PINNED":
                parts = rest.split(" ")
                if len(parts) == 2:
                    GLib.idle_add(_cmd_call, parts[0], "set_pinned", parts[1] == "1")
            elif cmd == "SNAP":
                parts = rest.split(" ")
                if len(parts) >= 2:
                    grid = int(parts[1])
                    edge = (len(parts) > 2 and parts[2] == "1")
                    GLib.idle_add(_cmd_call, parts[0], "set_snap", grid, edge)
            elif cmd == "RECTS":
                xid, _, payload = rest.partition(" ")
                rects = []
                if payload:
                    for item in payload.split(";"):
                        try:
                            vals = tuple(int(v) for v in item.split(","))
                            if len(vals) == 4:
                                rects.append(vals)
                        except ValueError:
                            pass
                if xid:
                    GLib.idle_add(_cmd_call, xid, "set_rects", rects)
            elif cmd == "SHOW":
                xid = rest.strip()
                if xid:
                    GLib.idle_add(_cmd_call, xid, "show_thumb")
            elif cmd == "HIDE":
                xid = rest.strip()
                if xid:
                    GLib.idle_add(_cmd_call, xid, "hide")
            elif cmd == "QUIT":
                GLib.idle_add(_cmd_quit)
                return
        except Exception as e:
            sys.stderr.write(f"helper [{cmd}]: {e}\n")
    GLib.idle_add(_cmd_quit)


threading.Thread(target=_reader, daemon=True).start()
Gtk.main()
"""


# ---------------------------------------------------------------------------
# Binary frame helpers
# ---------------------------------------------------------------------------

def format_xid(xid):
    """Normalize an XID (int or str) to a whitespace-free wire token."""
    if isinstance(xid, int):
        return f"0x{xid:x}"
    return str(xid).strip().replace(" ", "_")


def encode_binframe(xid, w, h, rowstride, has_alpha, data):
    """Build (header_bytes, payload_bytes) for a BINFRAME message."""
    payload = bytes(data) if not isinstance(data, bytes) else data
    header = (
        f"BINFRAME {xid} {int(w)} {int(h)} {int(rowstride)} "
        f"{1 if has_alpha else 0} {len(payload)}\n"
    ).encode("ascii")
    return header, payload


def pixbuf_to_frame(pixbuf):
    """Extract (w, h, rowstride, has_alpha, raw_bytes) from a GdkPixbuf."""
    return (
        pixbuf.get_width(),
        pixbuf.get_height(),
        pixbuf.get_rowstride(),
        bool(pixbuf.get_has_alpha()),
        bytes(pixbuf.get_pixels()),
    )


def _sanitize_text(text):
    """Strip newlines so control text cannot split a wire command."""
    return (text or "").replace("\r", " ").replace("\n", " ")


# ---------------------------------------------------------------------------
# Per-process session state (one spawned helper subprocess)
# ---------------------------------------------------------------------------

class _ProcSession:
    """Owns one spawned helper subprocess, its writer queue, and reaping."""

    def __init__(self, proc):
        self.proc = proc
        self.stopped = False
        self._cond = _threading.Condition()
        self._ctrl_deque = _deque()
        self._pending_frames = {}   # xid -> (header_bytes, payload_bytes)
        self._rr_order = _deque()   # fair round-robin order of xids with frames
        self._reap_lock = _threading.Lock()
        self._reaped = False

    def send_ctrl(self, data_bytes):
        with self._cond:
            if self.stopped:
                return
            self._ctrl_deque.append(data_bytes)
            self._cond.notify()

    def send_frame(self, xid, header_bytes, payload_bytes):
        with self._cond:
            if self.stopped:
                return
            if xid not in self._pending_frames:
                self._rr_order.append(xid)
            self._pending_frames[xid] = (header_bytes, payload_bytes)
            self._cond.notify()

    def drop_xid(self, xid):
        with self._cond:
            self._pending_frames.pop(xid, None)

    def close(self, send_quit=True):
        with self._cond:
            if self.stopped:
                return
            self.stopped = True
            self._pending_frames.clear()
            self._rr_order.clear()
            if send_quit:
                self._ctrl_deque.append(b"QUIT\n")
            self._cond.notify()

    def write_loop(self):
        """Sole owner of proc.stdin: drains control messages, then frames."""
        stdin = self.proc.stdin
        try:
            while True:
                ctrls = []
                frame = None
                with self._cond:
                    while True:
                        if self._ctrl_deque:
                            while self._ctrl_deque:
                                ctrls.append(self._ctrl_deque.popleft())
                            break
                        if self.stopped:
                            return
                        # Pick one pending frame in round-robin order so every
                        # thumbnail gets fair bandwidth on the shared pipe.
                        while self._rr_order:
                            xid = self._rr_order.popleft()
                            f = self._pending_frames.pop(xid, None)
                            if f is not None:
                                frame = f
                                break
                        if frame is not None:
                            break
                        self._cond.wait()

                for msg in ctrls:
                    stdin.write(msg)
                if frame is not None:
                    stdin.write(frame[0])
                    stdin.write(frame[1])
                stdin.flush()
        except Exception:
            with self._cond:
                self.stopped = True
        finally:
            try:
                stdin.flush()
            except Exception:
                pass
            try:
                stdin.close()
            except Exception:
                pass

    def reap(self):
        """Wait for the subprocess to exit, escalating to terminate/kill."""
        with self._reap_lock:
            if self._reaped:
                return
            self._reaped = True
        proc = self.proc
        if proc is None:
            return
        try:
            proc.wait(timeout=2.0)
        except _subproc.TimeoutExpired:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except _subproc.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
            except Exception:
                pass
        except Exception:
            pass

    def reap_async(self):
        _threading.Thread(target=self.reap, daemon=True).start()


# ---------------------------------------------------------------------------
# Shared Wayland helper daemon
# ---------------------------------------------------------------------------

class _LayerShellDaemon:
    """Manages one shared Wayland layer-shell subprocess for all thumbnails."""

    _MAX_RESTARTS = 5
    _RESTART_WINDOW_S = 30.0

    def __init__(self, helper_cmd=None):
        self._helper_cmd = helper_cmd
        self._lock = _threading.Lock()
        self._displays = {}           # xid (str) -> _LayerShellDisplay
        self._session = None          # active _ProcSession or None
        self._shutting_down = False
        self._restart_times = _deque()
        self._restart_scheduled = False

    @property
    def pid(self):
        """PID of the live shared helper subprocess, or None."""
        with self._lock:
            session = self._session
        if session is None or session.stopped:
            return None
        if session.proc.poll() is not None:
            return None
        return session.proc.pid

    def _spawn_locked(self):
        """Spawn a new helper subprocess. Caller must hold self._lock."""
        cmd = self._helper_cmd or [_sys.executable, "-c", _LAYER_SHELL_HELPER]
        env = os.environ.copy()
        env["GDK_BACKEND"] = "wayland"
        proc = _subproc.Popen(
            cmd,
            stdin=_subproc.PIPE,
            stdout=_subproc.PIPE,
            stderr=None,   # inherit terminal so subprocess errors are visible
            env=env,
        )
        session = _ProcSession(proc)
        self._session = session
        _threading.Thread(
            target=self._read_loop, args=(session,), daemon=True
        ).start()
        _threading.Thread(
            target=session.write_loop, daemon=True
        ).start()
        return session

    def register(self, display):
        """Attach a _LayerShellDisplay and start the shared helper if needed."""
        with self._lock:
            self._shutting_down = False
            self._displays[display._xid] = display
            session = self._session
            if session is None or session.stopped or session.proc.poll() is not None:
                session = self._spawn_locked()
        display._send_add(session)

    def unregister(self, display):
        """Detach a display; shut down the helper once no displays remain."""
        session = None
        should_stop = False
        with self._lock:
            if self._displays.get(display._xid) is display:
                del self._displays[display._xid]
            session = self._session
            if not self._displays and session is not None:
                self._session = None
                should_stop = True
        if session is not None:
            session.drop_xid(display._xid)
            session.send_ctrl(f"REMOVE {display._xid}\n".encode("utf-8"))
            if should_stop:
                session.close(send_quit=True)
                session.reap_async()

    def send_ctrl(self, msg):
        with self._lock:
            session = self._session
        if session is not None:
            session.send_ctrl((msg + "\n").encode("utf-8"))

    def send_frame(self, xid, header_bytes, payload_bytes):
        with self._lock:
            session = self._session
        if session is not None:
            session.send_frame(xid, header_bytes, payload_bytes)

    def shutdown(self, wait=False):
        """Stop and reap the shared helper subprocess cleanly."""
        with self._lock:
            self._shutting_down = True
            self._restart_scheduled = False
            session = self._session
            self._session = None
            self._displays.clear()
        if session is not None:
            session.close(send_quit=True)
            if wait:
                session.reap()
            else:
                session.reap_async()

    def _read_loop(self, session):
        stdout = session.proc.stdout
        try:
            for line_b in iter(stdout.readline, b""):
                line = line_b.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                if IPC_DEBUG:
                    print(f"[ipc] {line}", flush=True)
                self._dispatch_event(line)
        except Exception:
            pass
        finally:
            try:
                stdout.close()
            except Exception:
                pass
            session.close(send_quit=False)
            session.reap()
            self._on_session_exited(session)

    def _dispatch_event(self, line):
        xid, _, rest = line.partition(" ")
        if not xid or not rest:
            return
        with self._lock:
            display = self._displays.get(xid)
        if display is None or display._destroyed:
            return
        # CRITICAL: Use GLib.idle_add with GLib.PRIORITY_HIGH (-100)
        # instead of default idle priority (200) so capture timers never
        # starve click/hover/drag callbacks from the helper.
        _P = GLib.PRIORITY_HIGH
        if rest == "CLICK" and display._click_cb:
            GLib.idle_add(display._invoke, display._click_cb, priority=_P)
        elif rest == "CTRL_CLICK" and display._ctrl_click_cb:
            GLib.idle_add(display._invoke, display._ctrl_click_cb, priority=_P)
        elif rest.startswith("POS ") and display._pos_cb:
            p = rest.split()
            if len(p) == 3:
                nx, ny = int(p[1]), int(p[2])
                display._x, display._y = nx, ny
                GLib.idle_add(
                    display._invoke, display._pos_cb, nx, ny,
                    priority=_P,
                )
        elif rest == "MCLICK" and display._mclick_cb:
            GLib.idle_add(display._invoke, display._mclick_cb, priority=_P)
        elif rest.startswith("DRAGEND ") and display._dragend_cb:
            p = rest.split()
            if len(p) == 3:
                nx, ny = int(p[1]), int(p[2])
                display._x, display._y = nx, ny
                GLib.idle_add(
                    display._invoke, display._dragend_cb, nx, ny,
                    priority=_P,
                )
        elif rest == "ENTER" and display._enter_cb:
            GLib.idle_add(display._invoke, display._enter_cb, priority=_P)
        elif rest == "LEAVE" and display._leave_cb:
            GLib.idle_add(display._invoke, display._leave_cb, priority=_P)

    def _on_session_exited(self, session):
        with self._lock:
            if self._session is not session:
                return
            self._session = None
            if self._shutting_down or not self._displays or self._restart_scheduled:
                return
            now = time.monotonic()
            while self._restart_times and (now - self._restart_times[0]) > self._RESTART_WINDOW_S:
                self._restart_times.popleft()
            if len(self._restart_times) >= self._MAX_RESTARTS:
                print(
                    "[podsight] Wayland layer-shell helper exited repeatedly: "
                    "stopping automatic restarts.",
                    flush=True,
                )
                return
            self._restart_times.append(now)
            delay_ms = 100 if len(self._restart_times) == 1 else 500
            self._restart_scheduled = True
        print(
            "[podsight] Wayland layer-shell helper exited unexpectedly: "
            f"restarting in {delay_ms} ms.",
            flush=True,
        )
        GLib.timeout_add(delay_ms, self._restart_if_needed)

    def _restart_if_needed(self):
        with self._lock:
            self._restart_scheduled = False
            if self._shutting_down or not self._displays or self._session is not None:
                return False
            session = self._spawn_locked()
            displays = list(self._displays.values())
        for display in displays:
            if not display._destroyed:
                display._replay_state(session)
        return False


_DAEMON = None
_DAEMON_LOCK = _threading.Lock()


def get_daemon():
    """Return the process-wide shared _LayerShellDaemon singleton."""
    global _DAEMON
    with _DAEMON_LOCK:
        if _DAEMON is None:
            _DAEMON = _LayerShellDaemon()
        return _DAEMON


def shutdown_daemon(wait=False):
    """Shut down the shared Wayland layer-shell daemon if running."""
    with _DAEMON_LOCK:
        daemon = _DAEMON
    if daemon is not None:
        daemon.shutdown(wait=wait)


# ---------------------------------------------------------------------------
# Per-thumbnail handle backed by the shared daemon
# ---------------------------------------------------------------------------

class _LayerShellDisplay:
    """Handle for one thumbnail OVERLAY window hosted in the shared daemon."""

    def __init__(self, x, y, w, h, click_cb, ctrl_click_cb, pos_cb,
                 enter_cb=None, leave_cb=None, mclick_cb=None, dragend_cb=None,
                 xid=None, daemon=None):
        self._xid = format_xid(xid if xid is not None else f"thumb_{id(self)}")
        self._daemon = daemon if daemon is not None else get_daemon()
        self._destroyed = False

        # Cached state so a restarted helper can be restored seamlessly.
        self._x, self._y = int(x), int(y)
        self._w, self._h = int(w), int(h)
        self._visible = False
        self._is_active = False
        self._active_color = "#00FF00"
        self._active_width = 4
        self._opacity = 1.0
        self._title = ""
        self._hotkey = ""
        self._pinned = False
        self._snap_grid = 0
        self._snap_edge = False
        self._rects = []

        self._click_cb = click_cb
        self._ctrl_click_cb = ctrl_click_cb
        self._pos_cb = pos_cb
        self._enter_cb = enter_cb
        self._leave_cb = leave_cb
        self._mclick_cb = mclick_cb
        self._dragend_cb = dragend_cb

        self._daemon.register(self)

    @property
    def xid(self):
        return self._xid

    @property
    def pid(self):
        """PID of the live shared helper subprocess, or None if destroyed."""
        if self._destroyed:
            return None
        return self._daemon.pid

    def _invoke(self, cb, *args):
        """Run a callback on the GTK main thread if still alive."""
        if not self._destroyed and cb:
            cb(*args)
        return False

    def _send_add(self, session):
        session.send_ctrl(
            f"ADD {self._xid} {self._x} {self._y} {self._w} {self._h}\n".encode("utf-8")
        )

    def _replay_state(self, session):
        """Recreate this thumbnail's window and state on a restarted helper."""
        self._send_add(session)
        if self._title:
            session.send_ctrl(f"TITLE {self._xid} {self._title}\n".encode("utf-8"))
        if self._hotkey:
            session.send_ctrl(f"HOTKEY {self._xid} {self._hotkey}\n".encode("utf-8"))
        if self._pinned:
            session.send_ctrl(f"PINNED {self._xid} 1\n".encode("utf-8"))
        if self._snap_grid or self._snap_edge:
            session.send_ctrl(
                f"SNAP {self._xid} {self._snap_grid} {'1' if self._snap_edge else '0'}\n".encode("utf-8")
            )
        if self._rects:
            payload = ";".join(f"{x},{y},{w},{h}" for (x, y, w, h) in self._rects)
            session.send_ctrl(f"RECTS {self._xid} {payload}\n".encode("utf-8"))
        if self._is_active:
            session.send_ctrl(
                f"ACTIVE {self._xid} 1 {self._active_color} {self._active_width}\n".encode("utf-8")
            )
        session.send_ctrl(f"OPACITY {self._xid} {self._opacity:.2f}\n".encode("utf-8"))
        if self._visible:
            session.send_ctrl(f"SHOW {self._xid}\n".encode("utf-8"))

    def send_raw_frame(self, w, h, rowstride, data, has_alpha=False):
        if self._destroyed or not data:
            return
        header, payload = encode_binframe(
            self._xid, w, h, rowstride, has_alpha, data
        )
        self._daemon.send_frame(self._xid, header, payload)

    def send_frame(self, pixbuf):
        if not pixbuf or self._destroyed:
            return
        w, h, rs, has_alpha, raw = pixbuf_to_frame(pixbuf)
        self.send_raw_frame(w, h, rs, raw, has_alpha=has_alpha)

    def set_pos(self, x, y):
        if self._destroyed:
            return
        self._x, self._y = int(x), int(y)
        self._daemon.send_ctrl(f"POS {self._xid} {self._x} {self._y}")

    def set_size(self, w, h):
        if self._destroyed:
            return
        self._w, self._h = int(w), int(h)
        self._daemon.send_ctrl(f"SIZE {self._xid} {self._w} {self._h}")

    def send_active(self, is_active, color, width=4):
        if self._destroyed:
            return
        self._is_active = bool(is_active)
        self._active_color = color
        try:
            self._active_width = max(1, min(12, int(width)))
        except (TypeError, ValueError):
            self._active_width = 4
        self._daemon.send_ctrl(
            f"ACTIVE {self._xid} {'1' if self._is_active else '0'} {color} {self._active_width}"
        )

    def set_opacity(self, alpha):
        if self._destroyed:
            return
        self._opacity = max(0.2, min(1.0, float(alpha)))
        self._daemon.send_ctrl(f"OPACITY {self._xid} {self._opacity:.2f}")

    def send_title(self, title):
        if self._destroyed:
            return
        clean = _sanitize_text(title)
        self._title = clean
        self._daemon.send_ctrl(f"TITLE {self._xid} {clean}")

    def set_hotkey(self, text):
        if self._destroyed:
            return
        clean = _sanitize_text(text)
        self._hotkey = clean
        self._daemon.send_ctrl(f"HOTKEY {self._xid} {clean}")

    def set_pinned(self, pinned):
        if self._destroyed:
            return
        self._pinned = bool(pinned)
        self._daemon.send_ctrl(f"PINNED {self._xid} {'1' if self._pinned else '0'}")

    def set_snap(self, grid_px, edge=False):
        if self._destroyed:
            return
        self._snap_grid = int(grid_px)
        self._snap_edge = bool(edge)
        self._daemon.send_ctrl(
            f"SNAP {self._xid} {self._snap_grid} {'1' if self._snap_edge else '0'}"
        )

    def set_rects(self, rects):
        if self._destroyed:
            return
        self._rects = list(rects)
        payload = ";".join(f"{x},{y},{w},{h}" for (x, y, w, h) in self._rects)
        self._daemon.send_ctrl(f"RECTS {self._xid} {payload}")

    def show(self):
        if self._destroyed:
            return
        self._visible = True
        self._daemon.send_ctrl(f"SHOW {self._xid}")

    def hide(self):
        if self._destroyed:
            return
        self._visible = False
        self._daemon.send_ctrl(f"HIDE {self._xid}")

    def destroy(self):
        if self._destroyed:
            return
        self._destroyed = True
        self._daemon.unregister(self)
