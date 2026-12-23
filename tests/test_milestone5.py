"""Unit tests for Milestone 5 (Issues #7, #4, #6, #5)."""
import os
import types
import unittest
from unittest import mock

from podsight_pkg import app as app_mod
from podsight_pkg import layer_shell as ls_mod
from podsight_pkg import platform as platform_mod
from podsight_pkg import thumbnail as thumb_mod


def _load_helper_monitor_funcs():
    """Extract real monitor-mapping functions directly from _LAYER_SHELL_HELPER."""
    src = ls_mod._LAYER_SHELL_HELPER
    start = src.index("def _get_monitors():")
    end = src.index("class _Thumb(Gtk.Window):")
    ns = {}
    exec(src[start:end], ns)
    return ns["_map_global_to_monitor"], ns["_monitors_bounds"]


class MultiMonitorLayerShellTests(unittest.TestCase):
    def setUp(self):
        self.map_pos, self.monitors_bounds = _load_helper_monitor_funcs()

    def test_non_zero_origin_primary_monitor_translates_to_local_margins(self):
        # Exact reproduction from Issue #7:
        # DP-1 at +0+0 (2560x1440), DP-2 (primary) at +2560+0 (2560x1440).
        dp1 = object()
        dp2 = object()
        monitors = [
            (dp1, 0, 0, 2560, 1440),
            (dp2, 2560, 0, 2560, 1440),
        ]
        mon, lx, ly, gx, gy = self.map_pos(2572, 12, 320, 200, monitors)
        self.assertIs(mon, dp2)
        self.assertEqual((lx, ly), (12, 12))
        self.assertEqual((gx, gy), (2572, 12))

        mon1, lx1, ly1, gx1, gy1 = self.map_pos(12, 12, 320, 200, monitors)
        self.assertIs(mon1, dp1)
        self.assertEqual((lx1, ly1), (12, 12))
        self.assertEqual((gx1, gy1), (12, 12))

    def test_vertical_stacked_monitors_subtract_y_origin(self):
        top = object()
        bottom = object()
        monitors = [
            (top, 0, 0, 1920, 1080),
            (bottom, 0, 1080, 1920, 1080),
        ]
        mon, lx, ly, gx, gy = self.map_pos(100, 1100, 320, 200, monitors)
        self.assertIs(mon, bottom)
        self.assertEqual((lx, ly), (100, 20))
        self.assertEqual((gx, gy), (100, 1100))

    def test_out_of_bounds_or_unplugged_monitor_clamps_visible(self):
        dp1 = object()
        monitors = [(dp1, 0, 0, 2560, 1440)]
        mon, lx, ly, gx, gy = self.map_pos(3200, 1600, 320, 200, monitors)
        self.assertIs(mon, dp1)
        self.assertEqual((lx, ly), (2240, 1240))
        self.assertEqual((gx, gy), (2240, 1240))

    def test_fractional_scale_overflow_clamps_inside_nearest_output(self):
        dp1 = object()
        dp2 = object()
        # Logical Wayland outputs at 125% scale: 2048x1152 each.
        monitors = [
            (dp1, 0, 0, 2048, 1152),
            (dp2, 2048, 0, 2048, 1152),
        ]
        # Stale/physical XWayland coord past right edge of DP-2 -> stays on DP-2.
        mon, lx, ly, gx, gy = self.map_pos(4500, 50, 320, 200, monitors)
        self.assertIs(mon, dp2)
        self.assertEqual((lx, ly), (2048 - 320, 50))
        self.assertEqual((gx, gy), (2048 + 2048 - 320, 50))

    def test_monitors_bounds_returns_union_rect(self):
        monitors = [
            (object(), 0, 0, 2560, 1440),
            (object(), 2560, 100, 1920, 1080),
        ]
        self.assertEqual(self.monitors_bounds(monitors), (0, 0, 4480, 1440))
        self.assertIsNone(self.monitors_bounds([]))

    def test_thumb_set_pos_binds_monitor_once_and_defers_switch_during_drag(self):
        # Extract _Thumb.set_pos directly from _LAYER_SHELL_HELPER to verify
        # GtkLayerShell.set_monitor() and set_margin() calls.
        src = ls_mod._LAYER_SHELL_HELPER
        start = src.index("def _map_global_to_monitor(")
        end = src.index("def _monitors_bounds(")
        set_pos_start = src.index("    def set_pos(self, x, y, allow_monitor_switch=True):")
        set_pos_end = src.index("    def set_size(self, w, h):")

        dp1 = object()
        dp2 = object()
        monitors = [(dp1, 0, 0, 2560, 1440), (dp2, 2560, 0, 2560, 1440)]
        mon_calls = []
        margin_calls = []

        class _FakeEdge:
            LEFT = "LEFT"
            TOP = "TOP"

        fake_ls = types.SimpleNamespace(
            Edge=_FakeEdge,
            set_monitor=lambda _w, m: mon_calls.append(m),
            set_margin=lambda _w, edge, val: margin_calls.append((edge, val)),
        )
        ns = {
            "_get_monitors": lambda: monitors,
            "GtkLayerShell": fake_ls,
        }
        exec(src[start:end], ns)
        set_pos_src = "\n".join(line[4:] for line in src[set_pos_start:set_pos_end].splitlines())
        exec(set_pos_src, ns)
        set_pos = ns["set_pos"]

        win = types.SimpleNamespace(
            _monitor=None, _w=320, _h=200, _mx=0, _my=0,
            get_size=lambda: (320, 200),
        )

        # Initial placement on DP-2 at global (2572, 12) binds DP-2 with local (12, 12).
        set_pos(win, 2572, 12)
        self.assertEqual(mon_calls, [dp2])
        self.assertEqual(margin_calls[-2:], [("LEFT", 12), ("TOP", 12)])
        self.assertEqual((win._mx, win._my), (2572, 12))

        # Subsequent move within DP-2 updates margins without re-calling set_monitor().
        set_pos(win, 2800, 60)
        self.assertEqual(mon_calls, [dp2])
        self.assertEqual(margin_calls[-2:], [("LEFT", 240), ("TOP", 60)])

        # Drag crossing onto DP-1 with allow_monitor_switch=False stays on DP-2
        # (so pointer grab is preserved) while recording target global coords.
        set_pos(win, 500, 100, allow_monitor_switch=False)
        self.assertEqual(mon_calls, [dp2])
        self.assertEqual((win._mx, win._my), (500, 100))
        self.assertEqual(margin_calls[-2:], [("LEFT", 0), ("TOP", 100)])

        # Releasing the drag (allow_monitor_switch=True) switches cleanly to DP-1.
        set_pos(win, 500, 100, allow_monitor_switch=True)
        self.assertEqual(mon_calls, [dp2, dp1])
        self.assertEqual(margin_calls[-2:], [("LEFT", 500), ("TOP", 100)])

    def test_place_thumb_clamps_within_primary_monitor(self):
        moved = []
        fake_geo = types.SimpleNamespace(x=2560, y=0, width=800, height=300)
        fake_screen = types.SimpleNamespace(
            get_primary_monitor=lambda: 1,
            get_monitor_geometry=lambda idx: fake_geo,
        )
        dummy_app = types.SimpleNamespace(
            config=types.SimpleNamespace(settings={
                "thumbnail_width": 320,
                "thumbnail_height": 200,
            }),
            # 10 thumbnails would overflow 300px height vertically without clamping.
            thumbnails={i: object() for i in range(10)},
        )
        thumb = types.SimpleNamespace(move=lambda x, y: moved.append((x, y)))
        with mock.patch.object(app_mod.Gdk.Screen, "get_default", return_value=fake_screen):
            app_mod.EVEOPreview._place_thumb(dummy_app, thumb)

        self.assertEqual(len(moved), 1)
        x, y = moved[0]
        self.assertGreaterEqual(x, 2560)
        self.assertLessEqual(x, 2560 + 800 - 320)
        self.assertGreaterEqual(y, 0)
        self.assertLessEqual(y, 300 - 200)


class KWinActivationTests(unittest.TestCase):
    def test_build_kwin_script_escapes_special_characters(self):
        js = platform_mod._build_kwin_activate_script('EVE - "O\'Brien" \\ Pilot', 4321)
        self.assertIn('var targetTitle = "EVE - \\"O\'Brien\\" \\\\ Pilot";', js)
        self.assertIn("var targetPid = 4321;", js)
        self.assertIn("workspace.activeWindow = w;", js)

    def test_kwin_activate_caches_false_when_kwin_not_on_bus(self):
        calls = []

        class _FakeBus:
            def call_sync(self, dest, path, iface, method, *_args):
                calls.append((dest, method))
                return types.SimpleNamespace(unpack=lambda: (False,))

        with mock.patch.object(platform_mod, "_WAYLAND_SESSION", True), \
             mock.patch.object(platform_mod, "_kwin_dbus_supported", None), \
             mock.patch.object(platform_mod.Gio, "bus_get_sync", return_value=_FakeBus()):
            self.assertFalse(platform_mod._kwin_activate_window("EVE - Decrosi", 123))
            # Second call hits cached False without touching D-Bus again.
            self.assertFalse(platform_mod._kwin_activate_window("EVE - Decrosi", 123))

        self.assertEqual(calls, [("org.freedesktop.DBus", "NameHasOwner")])

    def test_kwin_activate_runs_script_unloads_and_deletes_temp_file(self):
        calls = []
        created_paths = []
        existed_at_load = []

        class _FakeBus:
            def call_sync(self, dest, path, iface, method, params, *_args):
                calls.append((dest, path, iface, method))
                if method == "NameHasOwner":
                    return types.SimpleNamespace(unpack=lambda: (True,))
                if method == "loadScript":
                    script_path, _name = params.unpack()
                    created_paths.append(script_path)
                    existed_at_load.append(os.path.exists(script_path))
                    return types.SimpleNamespace(unpack=lambda: (7,))
                return None

        with mock.patch.object(platform_mod, "_WAYLAND_SESSION", True), \
             mock.patch.object(platform_mod, "_kwin_dbus_supported", None), \
             mock.patch.object(platform_mod.Gio, "bus_get_sync", return_value=_FakeBus()):
            ok = platform_mod._kwin_activate_window("EVE - Decrosi", 999)

        self.assertTrue(ok)
        self.assertEqual(existed_at_load, [True])
        self.assertEqual(len(created_paths), 1)
        self.assertFalse(os.path.exists(created_paths[0]))
        self.assertEqual(
            [c[3] for c in calls],
            ["NameHasOwner", "unloadScript", "loadScript", "run", "unloadScript"],
        )
        self.assertEqual(calls[3][1], "/Scripting/Script7")

    def test_kwin_activate_falls_back_to_scripting_start_if_script_run_fails(self):
        methods = []

        class _FakeBus:
            def call_sync(self, dest, path, iface, method, *_args):
                methods.append(method)
                if method == "NameHasOwner":
                    return types.SimpleNamespace(unpack=lambda: (True,))
                if method == "loadScript":
                    return types.SimpleNamespace(unpack=lambda: (3,))
                if method == "run":
                    raise RuntimeError("no Script3 object")
                return None

        with mock.patch.object(platform_mod, "_WAYLAND_SESSION", True), \
             mock.patch.object(platform_mod, "_kwin_dbus_supported", None), \
             mock.patch.object(platform_mod.Gio, "bus_get_sync", return_value=_FakeBus()):
            self.assertTrue(platform_mod._kwin_activate_window("EVE - Decrosi", 0))

        self.assertEqual(
            methods,
            ["NameHasOwner", "unloadScript", "loadScript", "run", "start", "unloadScript"],
        )

    def test_activate_client_uses_kwin_and_net_activate_without_spawning_wmctrl(self):
        wnck = types.SimpleNamespace(
            get_xid=lambda: 0xAA00001,
            get_name=lambda: "EVE - Decrosi",
            get_pid=lambda: 4242,
            is_minimized=lambda: False,
        )
        dummy = types.SimpleNamespace(
            _capture_xid=0xAA00001,
            wnck_window=wnck,
            _warned_missing_tools=set(),
            on_activate_callback=mock.Mock(),
        )
        with mock.patch.object(thumb_mod, "_WAYLAND_SESSION", True), \
             mock.patch.object(thumb_mod.GdkX11, "x11_get_server_time", return_value=12345), \
             mock.patch.object(thumb_mod, "_get_xlib", return_value=None), \
             mock.patch.object(thumb_mod, "_xlib_display", return_value=None), \
             mock.patch.object(thumb_mod, "_kwin_activate_window", return_value=True) as kwin_mock, \
             mock.patch.object(thumb_mod, "_net_activate_window", return_value=True) as net_mock, \
             mock.patch.object(thumb_mod.subprocess, "run") as subproc_mock:
            thumb_mod.ThumbnailWindow.activate_client(dummy, debounce=False)

        kwin_mock.assert_called_once_with("EVE - Decrosi", 4242)
        net_mock.assert_called_once_with(0xAA00001, 12345)
        subproc_mock.assert_not_called()

    def test_activate_client_falls_back_to_wmctrl_when_kwin_unavailable(self):
        wnck = types.SimpleNamespace(
            get_xid=lambda: 0xBB00001,
            get_name=lambda: "EVE - Arsin Dekro",
            get_pid=lambda: 5151,
            is_minimized=lambda: False,
        )
        dummy = types.SimpleNamespace(
            _capture_xid=0xBB00001,
            wnck_window=wnck,
            _warned_missing_tools=set(),
            on_activate_callback=mock.Mock(),
        )
        ok_res = types.SimpleNamespace(returncode=0)
        with mock.patch.object(thumb_mod, "_WAYLAND_SESSION", True), \
             mock.patch.object(thumb_mod.GdkX11, "x11_get_server_time", return_value=12345), \
             mock.patch.object(thumb_mod, "_get_xlib", return_value=None), \
             mock.patch.object(thumb_mod, "_xlib_display", return_value=None), \
             mock.patch.object(thumb_mod, "_kwin_activate_window", return_value=False), \
             mock.patch.object(thumb_mod.shutil, "which", side_effect=lambda c: f"/usr/bin/{c}"), \
             mock.patch.object(thumb_mod.subprocess, "run", return_value=ok_res) as subproc_mock:
            thumb_mod.ThumbnailWindow.activate_client(dummy, debounce=False)

        self.assertGreaterEqual(subproc_mock.call_count, 1)
        self.assertEqual(subproc_mock.call_args_list[0][0][0][0], "wmctrl")


class ActiveBorderWidthTests(unittest.TestCase):
    def test_clamp_border_width_bounds_and_invalid_values(self):
        self.assertEqual(thumb_mod.clamp_border_width(1), 1)
        self.assertEqual(thumb_mod.clamp_border_width(8), 8)
        self.assertEqual(thumb_mod.clamp_border_width(0), 1)
        self.assertEqual(thumb_mod.clamp_border_width(-5), 1)
        self.assertEqual(thumb_mod.clamp_border_width(99), 12)
        self.assertEqual(thumb_mod.clamp_border_width("invalid"), 4)

    def test_x11_border_style_uses_configured_width(self):
        loads = []
        dummy = types.SimpleNamespace(
            is_active=True,
            config=types.SimpleNamespace(settings={
                "active_border_color": "#FF00FF",
                "active_border_width": 8,
            }),
            _border_css=types.SimpleNamespace(load_from_data=lambda d: loads.append(d)),
        )
        thumb_mod.ThumbnailWindow._update_border_style(dummy)
        self.assertEqual(len(loads), 1)
        self.assertIn(b"border: 8px solid #FF00FF;", loads[0])

    def test_layer_shell_send_active_includes_width_and_replays_it(self):
        sent = []
        fake_daemon = types.SimpleNamespace(
            register=lambda _d: None,
            send_ctrl=lambda msg: sent.append(msg),
        )
        disp = ls_mod._LayerShellDisplay(
            0, 0, 320, 200,
            click_cb=None, ctrl_click_cb=None, pos_cb=None,
            xid=0x55, daemon=fake_daemon,
        )
        disp.send_active(True, "#00FFFF", 9)
        self.assertIn("ACTIVE 0x55 1 #00FFFF 9", sent)

        replayed = []
        fake_session = types.SimpleNamespace(
            send_ctrl=lambda b: replayed.append(b.decode("utf-8").strip())
        )
        disp._replay_state(fake_session)
        self.assertIn("ACTIVE 0x55 1 #00FFFF 9", replayed)


class CharacterHotkeyPinningTests(unittest.TestCase):
    def _make_dummy_app(self, clients, char_hotkeys=None):
        """clients: list of (xid, title, (x, y))"""
        thumbs = {}
        rows = {}
        for xid, title, pos in clients:
            thumbs[xid] = types.SimpleNamespace(
                wnck_window=types.SimpleNamespace(get_name=lambda t=title: t),
                get_screen_pos=lambda p=pos: p,
                activate_client=mock.Mock(),
                set_hotkey_label=mock.Mock(),
            )
            rows[xid] = types.SimpleNamespace(
                _hotkey_label=mock.Mock(),
                _hotkey_button=mock.Mock(),
            )
        cfg = types.SimpleNamespace(
            settings={
                "hotkeys_enabled": True,
                "character_hotkeys": dict(char_hotkeys or {}),
            },
            save=mock.Mock(),
        )
        dummy = types.SimpleNamespace(
            thumbnails=thumbs,
            client_rows=rows,
            config=cfg,
            _last_polled_active_xid=None,
        )
        dummy._ordered_xids = lambda: app_mod.EVEOPreview._ordered_xids(dummy)
        dummy._client_char_name = lambda xid: app_mod.EVEOPreview._client_char_name(dummy, xid)
        dummy._hotkey_slot_map = lambda: app_mod.EVEOPreview._hotkey_slot_map(dummy)
        dummy._hotkey_cycle_order = lambda: app_mod.EVEOPreview._hotkey_cycle_order(dummy)
        dummy._refresh_hotkey_labels = lambda: app_mod.EVEOPreview._refresh_hotkey_labels(dummy)
        return dummy

    def test_pinned_slots_override_screen_order_and_drive_cycle_order(self):
        # Screen order is Alpha (x=0), Beta (x=350), Gamma (x=700).
        # Pin Gamma -> 1, Alpha -> 3; Beta auto-fills slot 2.
        app = self._make_dummy_app(
            [
                (0x1, "EVE - Alpha", (0, 0)),
                (0x2, "EVE - Beta", (350, 0)),
                (0x3, "EVE - Gamma [Omega]", (700, 0)),
            ],
            char_hotkeys={"Gamma": 1, "Alpha": 3},
        )
        slot_to_xid, xid_to_slot, pinned = app._hotkey_slot_map()
        self.assertEqual(slot_to_xid, {1: 0x3, 2: 0x2, 3: 0x1})
        self.assertEqual(xid_to_slot, {0x3: 1, 0x2: 2, 0x1: 3})
        self.assertEqual(pinned, {0x3, 0x1})
        # Cycling follows assigned slot order (1 -> 2 -> 3).
        self.assertEqual(app._hotkey_cycle_order(), [0x3, 0x2, 0x1])

        app._last_polled_active_xid = 0x3  # slot 1
        app_mod.EVEOPreview.focus_client_by_offset(app, +1)
        app.thumbnails[0x2].activate_client.assert_called_once()

    def test_offline_pinned_slots_stay_reserved_and_do_not_shift_others(self):
        # OfflinePilot holds slot 1; Beta holds slot 2; unpinned Alt must get slot 3.
        app = self._make_dummy_app(
            [
                (0x2, "EVE - Beta", (0, 0)),
                (0x9, "EVE - Alt", (350, 0)),
            ],
            char_hotkeys={"OfflinePilot": 1, "Beta": 2},
        )
        slot_to_xid, xid_to_slot, pinned = app._hotkey_slot_map()
        self.assertEqual(slot_to_xid, {2: 0x2, 3: 0x9})
        self.assertEqual(xid_to_slot, {0x2: 2, 0x9: 3})
        self.assertEqual(pinned, {0x2})

        # Ctrl+Alt+1 (index 0) is reserved for OfflinePilot -> no-op.
        app_mod.EVEOPreview.focus_client_by_index(app, 0)
        app.thumbnails[0x2].activate_client.assert_not_called()
        app.thumbnails[0x9].activate_client.assert_not_called()

        # Ctrl+Alt+2 (index 1) focuses Beta; Ctrl+Alt+3 (index 2) focuses Alt.
        app_mod.EVEOPreview.focus_client_by_index(app, 1)
        app.thumbnails[0x2].activate_client.assert_called_once()
        app_mod.EVEOPreview.focus_client_by_index(app, 2)
        app.thumbnails[0x9].activate_client.assert_called_once()

    def test_assign_and_clear_character_hotkeys_enforce_one_to_one_mapping(self):
        app = self._make_dummy_app(
            [
                (0x1, "EVE - Alpha", (0, 0)),
                (0x2, "EVE - Beta", (350, 0)),
            ],
            char_hotkeys={"Alpha": 1},
        )
        # Reassigning slot 1 to Beta clears Alpha's claim on slot 1.
        app_mod.EVEOPreview.assign_character_hotkey(app, "Beta", 1)
        self.assertEqual(app.config.settings["character_hotkeys"], {"Beta": 1})
        app.config.save.assert_called_once()
        app.thumbnails[0x2].set_hotkey_label.assert_called_with("Ctrl+Alt+1")
        app.thumbnails[0x1].set_hotkey_label.assert_called_with("Ctrl+Alt+2")

        # Assigning None returns Beta to Auto.
        app_mod.EVEOPreview.assign_character_hotkey(app, "Beta", None)
        self.assertEqual(app.config.settings["character_hotkeys"], {})

        # Clear all wipes every pinned slot.
        app.config.settings["character_hotkeys"] = {"Alpha": 4, "Beta": 5}
        app_mod.EVEOPreview.clear_all_character_hotkeys(app)
        self.assertEqual(app.config.settings["character_hotkeys"], {})


if __name__ == "__main__":
    unittest.main()
