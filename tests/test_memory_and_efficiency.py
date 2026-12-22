"""Unit tests for Milestone 2: memory leak fixes, capture efficiency, and total RSS."""
from collections import OrderedDict
import io
import queue
import subprocess
import sys
import threading
import time
import types
import unittest
from unittest import mock

from podsight_pkg import app as app_mod
from podsight_pkg import capture as capture_mod
from podsight_pkg import layer_shell as ls_mod
from podsight_pkg import settings_dialog as sd_mod
from podsight_pkg import stats as stats_mod
from podsight_pkg import thumbnail as thumb_mod


class CaptureCacheTests(unittest.TestCase):
    def test_forget_drops_redirected_and_fmt_cache_entries(self):
        with mock.patch.object(capture_mod, "_redirected", {0x101, 0x202}), \
             mock.patch.object(capture_mod, "_fmt_cache", {0x101: 11, 0x202: 22}):
            capture_mod.forget(0x101)
            capture_mod.forget(0)
            capture_mod.forget(None)
            self.assertNotIn(0x101, capture_mod._redirected)
            self.assertNotIn(0x101, capture_mod._fmt_cache)
            self.assertIn(0x202, capture_mod._redirected)
            self.assertIn(0x202, capture_mod._fmt_cache)

    def test_dst_cache_evicts_lru_and_frees_server_resources(self):
        next_id = [100]
        freed_pixmaps = []
        freed_pictures = []

        fake_x11 = types.SimpleNamespace(
            XDefaultRootWindow=lambda _dpy: 1,
            XCreatePixmap=lambda _dpy, _root, w, h, _d: (next_id.__setitem__(0, next_id[0] + 1) or next_id[0]),
            XFreePixmap=lambda _dpy, pm: freed_pixmaps.append(pm),
        )
        fake_xrender = types.SimpleNamespace(
            XRenderFindStandardFormat=lambda _dpy, _fmt: 99,
            XRenderCreatePicture=lambda _dpy, pm, _fmt, _m, _a: pm + 1000,
            XRenderFreePicture=lambda _dpy, pic: freed_pictures.append(pic),
        )

        cache = OrderedDict()
        with mock.patch.object(capture_mod, "_dst_cache", cache), \
             mock.patch.object(capture_mod, "_DST_CACHE_MAX", 2), \
             mock.patch.object(capture_mod, "_dpy", 0xDEAD), \
             mock.patch.object(capture_mod, "_x11", fake_x11), \
             mock.patch.object(capture_mod, "_xrender", fake_xrender):
            pm1, pic1 = capture_mod._get_dst(320, 200)
            pm2, pic2 = capture_mod._get_dst(400, 250)
            # Touch (320, 200) so (400, 250) becomes the least recently used entry
            self.assertEqual(capture_mod._get_dst(320, 200), (pm1, pic1))
            pm3, pic3 = capture_mod._get_dst(480, 300)

            self.assertEqual(list(cache.keys()), [(320, 200), (480, 300)])
            self.assertEqual(freed_pixmaps, [pm2])
            self.assertEqual(freed_pictures, [pic2])

            capture_mod.clear_dst_cache()
            self.assertEqual(len(cache), 0)
            self.assertEqual(set(freed_pixmaps), {pm1, pm2, pm3})
            self.assertEqual(set(freed_pictures), {pic1, pic2, pic3})


class LayerShellCleanupTests(unittest.TestCase):
    def test_helper_script_has_no_dead_x11_connection(self):
        self.assertNotIn("_X11Ptr", ls_mod._LAYER_SHELL_HELPER)
        self.assertNotIn("XOpenDisplay", ls_mod._LAYER_SHELL_HELPER)

    def test_destroy_sends_quit_closes_stdin_and_reaps_child(self):
        # Spawn a tiny python subprocess that exits cleanly upon reading QUIT.
        helper_code = (
            "import sys\n"
            "for line in sys.stdin:\n"
            "    if line.strip() == 'QUIT':\n"
            "        sys.stdout.write('BYE\\n')\n"
            "        sys.stdout.flush()\n"
            "        break\n"
        )
        disp = object.__new__(ls_mod._LayerShellDisplay)
        disp._destroyed = False
        disp._ctrl_queue = queue.Queue()
        disp._frame_queue = queue.Queue(maxsize=1)
        disp._click_cb = disp._ctrl_click_cb = disp._pos_cb = None
        disp._enter_cb = disp._leave_cb = disp._mclick_cb = disp._dragend_cb = None
        disp._proc = subprocess.Popen(
            [sys.executable, "-c", helper_code],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        writer = threading.Thread(target=disp._writer, daemon=True)
        reader = threading.Thread(target=disp._reader, daemon=True)
        writer.start()
        reader.start()

        self.assertEqual(disp.pid, disp._proc.pid)
        disp.destroy()
        # Calling destroy() twice must be a safe no-op.
        disp.destroy()
        self.assertIsNone(disp.pid)

        writer.join(timeout=2.0)
        reader.join(timeout=2.0)
        self.assertFalse(writer.is_alive())
        self.assertFalse(reader.is_alive())

        # Reaper thread should collect the child's exit code promptly (no zombie).
        deadline = time.monotonic() + 2.0
        while disp._proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(disp._proc.poll(), 0)


class ThumbnailEfficiencyAndCleanupTests(unittest.TestCase):
    def test_update_border_style_reuses_single_css_provider(self):
        loads = []
        fake_css = types.SimpleNamespace(load_from_data=lambda data: loads.append(data))
        style_ctx = mock.Mock()
        dummy = types.SimpleNamespace(
            is_active=True,
            config=types.SimpleNamespace(settings={"active_border_color": "#00FFFF"}),
            _border_css=fake_css,
            border_frame=types.SimpleNamespace(get_style_context=lambda: style_ctx),
        )
        thumb_mod.ThumbnailWindow._update_border_style(dummy)
        dummy.is_active = False
        thumb_mod.ThumbnailWindow._update_border_style(dummy)
        dummy.is_active = True
        thumb_mod.ThumbnailWindow._update_border_style(dummy)

        self.assertEqual(len(loads), 3)
        self.assertIn(b"#00FFFF", loads[0])
        self.assertIn(b"rgba(60, 60, 60, 0.5)", loads[1])
        style_ctx.add_provider.assert_not_called()

    def test_cleanup_resources_releases_timers_signals_stats_and_capture(self):
        removed_sources = []
        disconnected = []
        destroyed_ls = []
        forgotten = []
        unregistered = []

        fake_wnck = types.SimpleNamespace(
            get_name=lambda: "EVE - Pilot",
            disconnect=lambda hid: disconnected.append(hid),
        )
        fake_ls = types.SimpleNamespace(destroy=lambda: destroyed_ls.append(True))
        fake_cfg = types.SimpleNamespace(settings={}, save=mock.Mock())
        fake_stats = types.SimpleNamespace(unregister=lambda t: unregistered.append(t))

        dummy = types.SimpleNamespace(
            _destroyed=False,
            _use_ls=True,
            _ls_x=100,
            _ls_y=200,
            wnck_window=fake_wnck,
            config=fake_cfg,
            update_id=11,
            _ls_save_timer=22,
            _ls_leave_timer=33,
            _title_poll_id=44,
            _name_changed_hid=55,
            _ls=fake_ls,
            _root_xid=0xAAA,
            _capture_xid=0xBBB,
            live_window=object(),
            _fallback_icon_pb=object(),
            _fallback_icon_key=(320, 200),
            _showing_fallback_key=(320, 200),
        )
        dummy._cancel_timer = lambda attr: thumb_mod.ThumbnailWindow._cancel_timer(dummy, attr)

        with mock.patch.object(thumb_mod.GLib, "source_remove", side_effect=removed_sources.append), \
             mock.patch.object(thumb_mod.capture, "forget", side_effect=forgotten.append), \
             mock.patch.object(thumb_mod, "STATS", fake_stats):
            thumb_mod.ThumbnailWindow._cleanup_resources(dummy)
            # Second call must be idempotent
            thumb_mod.ThumbnailWindow._cleanup_resources(dummy)

        self.assertEqual(removed_sources, [11, 22, 33, 44])
        self.assertEqual(disconnected, [55])
        self.assertEqual(destroyed_ls, [True])
        self.assertEqual(forgotten, [0xAAA, 0xBBB])
        self.assertEqual(unregistered, [dummy])
        self.assertIsNone(dummy.live_window)
        self.assertIsNone(dummy._ls)
        self.assertEqual(fake_cfg.settings["thumbnail_positions"]["EVE - Pilot"], [100, 200])
        fake_cfg.save.assert_called_once()

    def test_hidden_thumbnail_skips_capture_ticks(self):
        captured_cb = {}

        class _FakeSource:
            def set_priority(self, _p):
                pass
            def set_callback(self, cb):
                captured_cb["tick"] = cb
            def attach(self):
                return 99

        stats = stats_mod._Stats()
        fake_live = types.SimpleNamespace(
            get_width=lambda: 1920,
            get_height=lambda: 1080,
            is_viewable=lambda: True,
        )
        fake_wnck = types.SimpleNamespace(
            get_name=lambda: "EVE - Pilot",
            is_minimized=lambda: False,
        )
        dummy = types.SimpleNamespace(
            update_id=None,
            config=types.SimpleNamespace(settings={"refresh_fps": 10}),
            live_window=fake_live,
            wnck_window=fake_wnck,
            _destroyed=False,
            _hidden=True,
            _use_ls=False,
            _always_on_top=False,
            _capture_xid=0x123,
            _root_xid=0x123,
            _target_w=320,
            _target_h=200,
            _showing_fallback_key=None,
            image=mock.Mock(),
        )

        with mock.patch.object(thumb_mod.GLib, "timeout_source_new", return_value=_FakeSource()), \
             mock.patch.object(thumb_mod, "STATS", stats), \
             mock.patch.object(thumb_mod.capture, "grab_scaled", return_value="PB") as grab_mock:
            thumb_mod.ThumbnailWindow._start_live_timer(dummy)
            tick = captured_cb["tick"]

            # While hidden, tick must return True without grabbing or recording frames.
            self.assertTrue(tick())
            self.assertTrue(tick())
            grab_mock.assert_not_called()
            self.assertEqual(stats._per_thumb[id(dummy)]["frames"], 0)

            # Once shown, tick captures normally and records frames.
            dummy._hidden = False
            self.assertTrue(tick())
            grab_mock.assert_called_once_with(0x123, 1920, 1080, 320, 200)
            self.assertEqual(stats._per_thumb[id(dummy)]["frames"], 1)

    def test_icon_fallback_caches_scaled_pixbuf_and_supports_layer_shell(self):
        scale_calls = []

        class _FakeIcon:
            def scale_simple(self, w, h, _interp):
                scale_calls.append((w, h))
                return f"scaled-{w}x{h}"

        sent_frames = []
        dummy = types.SimpleNamespace(
            _target_w=320,
            _target_h=200,
            _fallback_icon_key=None,
            _fallback_icon_pb=None,
            _showing_fallback_key=None,
            _use_ls=True,
            _ls=types.SimpleNamespace(send_frame=lambda pb: sent_frames.append(pb)),
            image=mock.Mock(),
            wnck_window=types.SimpleNamespace(get_icon=lambda: _FakeIcon()),
        )

        # Repeated calls at the same size scale once and send once.
        thumb_mod.ThumbnailWindow._set_icon_fallback(dummy)
        thumb_mod.ThumbnailWindow._set_icon_fallback(dummy)
        self.assertEqual(scale_calls, [(320, 200)])
        self.assertEqual(sent_frames, ["scaled-320x200"])

        # After a live frame resets _showing_fallback_key, cached pixbuf is reused without rescaling.
        dummy._showing_fallback_key = None
        thumb_mod.ThumbnailWindow._set_icon_fallback(dummy)
        self.assertEqual(scale_calls, [(320, 200)])
        self.assertEqual(sent_frames, ["scaled-320x200", "scaled-320x200"])

        # Resizing (e.g. hover zoom) rescales once for the new dimensions.
        dummy._target_w, dummy._target_h = 400, 250
        thumb_mod.ThumbnailWindow._set_icon_fallback(dummy)
        self.assertEqual(scale_calls, [(320, 200), (400, 250)])
        self.assertEqual(sent_frames[-1], "scaled-400x250")

    def test_resize_rescales_displayed_pixbuf_before_gtk_window_shrink(self):
        events = []

        class _FakePixbuf:
            def __init__(self, w, h):
                self._w, self._h = w, h
            def get_width(self):
                return self._w
            def get_height(self):
                return self._h
            def scale_simple(self, w, h, _interp):
                events.append(("scale", w, h))
                return _FakePixbuf(w, h)

        class _FakeImage:
            def __init__(self, pb):
                self._pb = pb
            def get_pixbuf(self):
                return self._pb
            def set_from_pixbuf(self, pb):
                self._pb = pb
                events.append(("set_pixbuf", pb.get_width(), pb.get_height()))

        class _FakeThumb(thumb_mod.ThumbnailWindow):
            def __init__(self):
                self._use_ls = False
                self._ls = None
                self._target_w = 400
                self._target_h = 250
                self._showing_fallback_key = (400, 250)
                self.image = _FakeImage(_FakePixbuf(400, 250))

        t = _FakeThumb()
        with mock.patch.object(
            thumb_mod.Gtk.Window,
            "resize",
            side_effect=lambda w, h: events.append(("gtk_resize", w, h)),
        ):
            t.resize(320, 200)

        self.assertEqual(events, [
            ("scale", 320, 200),
            ("set_pixbuf", 320, 200),
            ("gtk_resize", 320, 200),
        ])
        self.assertIsNone(t._showing_fallback_key)

    def test_hide_resets_hover_zoom_state(self):
        resized = []
        dummy = types.SimpleNamespace(
            _hidden=False,
            _use_ls=True,
            _ls=mock.Mock(),
            _ls_leave_timer=77,
            is_hovering=True,
            original_size=(320, 200),
            resize=lambda w, h: resized.append((w, h)),
        )
        dummy._cancel_timer = lambda attr: thumb_mod.ThumbnailWindow._cancel_timer(dummy, attr)

        with mock.patch.object(thumb_mod.GLib, "source_remove") as remove_mock:
            thumb_mod.ThumbnailWindow.hide(dummy)

        remove_mock.assert_called_once_with(77)
        self.assertTrue(dummy._hidden)
        self.assertFalse(dummy.is_hovering)
        self.assertEqual(resized, [(320, 200)])
        dummy._ls.hide.assert_called_once()


class AppRemoveThumbTests(unittest.TestCase):
    def test_remove_thumb_disconnects_watches_and_forgets_capture(self):
        disconnected = []
        win = types.SimpleNamespace(disconnect=lambda hid: disconnected.append(hid))
        thumb = mock.Mock()
        row = mock.Mock()
        dummy_app = types.SimpleNamespace(
            _row_name_watches={0x55: (win, 10)},
            _pending_watches={0x55: (win, 20)},
            thumbnails={0x55: thumb},
            client_rows={0x55: row},
            _set_layout_dirty=mock.Mock(),
            _update_status=mock.Mock(),
            _refresh_hotkey_labels=mock.Mock(),
        )
        dummy_app._disconnect_watch = lambda w: app_mod.EVEOPreview._disconnect_watch(dummy_app, w)

        with mock.patch.object(app_mod.capture, "forget") as forget_mock:
            app_mod.EVEOPreview._remove_thumb(dummy_app, 0x55)

        self.assertEqual(disconnected, [10, 20])
        thumb.destroy.assert_called_once()
        row.destroy.assert_called_once()
        forget_mock.assert_called_once_with(0x55)
        dummy_app._set_layout_dirty.assert_called_once_with(False)
        self.assertEqual(dummy_app._row_name_watches, {})
        self.assertEqual(dummy_app._pending_watches, {})


class SettingsDialogCssTests(unittest.TestCase):
    def test_apply_styles_registers_screen_css_only_once(self):
        fake_screen = object()
        with mock.patch.object(sd_mod, "_SCREEN_CSS_PROVIDER", None), \
             mock.patch.object(sd_mod.Gdk.Screen, "get_default", return_value=fake_screen), \
             mock.patch.object(sd_mod.Gtk.StyleContext, "add_provider_for_screen") as add_mock:
            for _ in range(20):
                sd_mod.SettingsDialog._apply_styles(None)
            add_mock.assert_called_once()


class StatsMemoryTests(unittest.TestCase):
    def test_memory_summary_and_report_include_main_and_unique_helpers(self):
        stats = stats_mod._Stats()
        t1 = types.SimpleNamespace(
            wnck_window=types.SimpleNamespace(get_name=lambda: "EVE - Alpha"),
            config=types.SimpleNamespace(settings={"refresh_fps": 10}),
            helper_pid=lambda: 1001,
        )
        t2 = types.SimpleNamespace(
            wnck_window=types.SimpleNamespace(get_name=lambda: "EVE - Beta"),
            config=types.SimpleNamespace(settings={"refresh_fps": 10}),
            helper_pid=lambda: 1002,
        )
        # Simulate a third thumbnail sharing helper PID 1002 (dedup check).
        t3 = types.SimpleNamespace(
            wnck_window=types.SimpleNamespace(get_name=lambda: "EVE - Gamma"),
            config=types.SimpleNamespace(settings={"refresh_fps": 10}),
            helper_pid=lambda: 1002,
        )
        stats.register(t1)
        stats.register(t2)
        stats.register(t3)

        rss_map = {"self": 80.0, 1001: 45.0, 1002: 50.0}
        buf = io.StringIO()
        with mock.patch.object(stats_mod._Stats, "_pid_rss_mb", side_effect=lambda p="self": rss_map.get(p)), \
             mock.patch.object(stats_mod.os.sys, "stderr", buf):
            main_mb, helpers_mb, helper_count, total_mb = stats._memory_summary()
            self.assertEqual((main_mb, helpers_mb, helper_count, total_mb), (80.0, 95.0, 2, 175.0))
            stats._report()

        out = buf.getvalue()
        self.assertIn("[stats] rss=80MB helpers=95MB(2) total=175MB thumbnails=3", out)


if __name__ == "__main__":
    unittest.main()
