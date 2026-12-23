"""Unit tests for Milestone 4 Phase 4.1: cross-backend feature parity & CLI."""
import json
import os
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

from podsight_pkg import __version__
from podsight_pkg import app as app_mod
from podsight_pkg import layer_shell as ls_mod
from podsight_pkg import thumbnail as thumb_mod


_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PODSIGHT_SCRIPT = os.path.join(_REPO_ROOT, "podsight.py")


class EarlyCliTests(unittest.TestCase):
    def _run_headless(self, *args):
        env = os.environ.copy()
        env.pop("DISPLAY", None)
        env.pop("WAYLAND_DISPLAY", None)
        env["XDG_SESSION_TYPE"] = "wayland"
        return subprocess.run(
            [sys.executable, _PODSIGHT_SCRIPT, *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=5,
        )

    def test_version_flag_runs_headless_without_platform_banner(self):
        for flag in ("--version", "-V"):
            res = self._run_headless(flag)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(res.stdout.strip(), f"PodSight {__version__}")
            self.assertNotIn("[podsight]", res.stdout)

    def test_help_flag_runs_headless_and_lists_options(self):
        for flag in ("--help", "-h"):
            res = self._run_headless(flag)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("Usage: podsight", res.stdout)
            self.assertIn("--debug", res.stdout)
            self.assertIn("--stats", res.stdout)
            self.assertIn("--version", res.stdout)
            self.assertNotIn("\u2014", res.stdout)
            self.assertNotIn("[podsight]", res.stdout)


class TitleOverlayParityTests(unittest.TestCase):
    def test_extract_char_name_strips_prefix_and_bracket_suffix(self):
        self.assertEqual(thumb_mod.extract_char_name("EVE - Decrosi"), "Decrosi")
        self.assertEqual(
            thumb_mod.extract_char_name("EVE - A & B <Pilot> [Omega]"),
            "A & B <Pilot>",
        )
        self.assertEqual(thumb_mod.extract_char_name("  EVE  "), "EVE")
        self.assertEqual(thumb_mod.extract_char_name(""), "")

    def test_x11_title_overlay_escapes_markup_and_toggles_visibility(self):
        label = mock.Mock()
        dummy = types.SimpleNamespace(
            _use_ls=False,
            _ls=None,
            label=label,
            config=types.SimpleNamespace(settings={"show_overlay": True}),
            wnck_window=types.SimpleNamespace(
                get_name=lambda: "EVE - Alpha & <Beta>"
            ),
        )
        thumb_mod.ThumbnailWindow.refresh_title_overlay(dummy)
        label.set_markup.assert_called_once_with("<b>Alpha &amp; &lt;Beta&gt;</b>")
        label.show.assert_called_once()
        label.hide.assert_not_called()

        label.reset_mock()
        dummy.config.settings["show_overlay"] = False
        thumb_mod.ThumbnailWindow.refresh_title_overlay(dummy)
        label.hide.assert_called_once()
        label.show.assert_not_called()

    def test_layer_shell_title_overlay_clears_and_restores_title(self):
        sent = []
        dummy = types.SimpleNamespace(
            _use_ls=True,
            _ls=types.SimpleNamespace(send_title=lambda t: sent.append(t)),
            config=types.SimpleNamespace(settings={"show_overlay": True}),
            wnck_window=types.SimpleNamespace(get_name=lambda: "EVE - Decrosi"),
        )
        thumb_mod.ThumbnailWindow.refresh_title_overlay(dummy)
        dummy.config.settings["show_overlay"] = False
        thumb_mod.ThumbnailWindow.refresh_title_overlay(dummy)
        dummy.config.settings["show_overlay"] = True
        thumb_mod.ThumbnailWindow.refresh_title_overlay(dummy)
        self.assertEqual(sent, ["Decrosi", "", "Decrosi"])


class BorderOpacityAndAlwaysOnTopTests(unittest.TestCase):
    def test_refresh_border_style_resends_color_on_layer_shell_while_active(self):
        sent = []
        dummy = types.SimpleNamespace(
            _use_ls=True,
            _ls=types.SimpleNamespace(
                send_active=lambda active, color, width=4: sent.append((active, color, width))
            ),
            is_active=True,
            config=types.SimpleNamespace(settings={"active_border_color": "#00FFFF"}),
        )
        dummy.set_active_state = (
            lambda active, force=False: thumb_mod.ThumbnailWindow.set_active_state(
                dummy, active, force=force
            )
        )
        # Normal unchanged call is a no-op; refresh_border_style forces resend.
        thumb_mod.ThumbnailWindow.set_active_state(dummy, True)
        self.assertEqual(sent, [])
        thumb_mod.ThumbnailWindow.refresh_border_style(dummy)
        self.assertEqual(sent, [(True, "#00FFFF", 4)])

    def test_apply_opacity_works_on_both_backends_and_clamps(self):
        ls_calls = []
        ls_thumb = types.SimpleNamespace(
            _use_ls=True,
            _ls=types.SimpleNamespace(set_opacity=lambda a: ls_calls.append(a)),
            is_active=False,
            config=types.SimpleNamespace(settings={"opacity": 0.75}),
        )
        thumb_mod.ThumbnailWindow.apply_opacity(ls_thumb)
        thumb_mod.ThumbnailWindow.apply_opacity(ls_thumb, is_active=True)
        ls_thumb.config.settings["opacity"] = 0.05
        thumb_mod.ThumbnailWindow.apply_opacity(ls_thumb, is_active=False)
        self.assertEqual(ls_calls, [0.75, 1.0, 0.2])

        x11_calls = []
        x11_thumb = types.SimpleNamespace(
            _use_ls=False,
            _ls=None,
            is_active=False,
            config=types.SimpleNamespace(settings={"opacity": 0.8}),
            set_opacity=lambda a: x11_calls.append(a),
        )
        thumb_mod.ThumbnailWindow.apply_opacity(x11_thumb)
        thumb_mod.ThumbnailWindow.apply_opacity(x11_thumb, is_active=True)
        self.assertEqual(x11_calls, [0.8, 1.0])

    def test_set_always_on_top_updates_flag_and_gtk_on_x11(self):
        class _FakeThumb(thumb_mod.ThumbnailWindow):
            def __init__(self, use_ls):
                self._use_ls = use_ls
                self._always_on_top = True

        x11_t = _FakeThumb(use_ls=False)
        ls_t = _FakeThumb(use_ls=True)
        with mock.patch.object(thumb_mod.Gtk.Window, "set_keep_above") as keep_mock:
            x11_t.set_always_on_top(False)
            ls_t.set_always_on_top(False)
        self.assertFalse(x11_t._always_on_top)
        self.assertFalse(ls_t._always_on_top)
        keep_mock.assert_called_once_with(False)

    def test_layer_shell_opacity_command_and_replay(self):
        helper_code = (
            "import json, sys\n"
            "log = sys.argv[1]\n"
            "for raw in sys.stdin.buffer:\n"
            "    line = raw.decode('utf-8').strip()\n"
            "    if not line:\n"
            "        continue\n"
            "    with open(log, 'a', encoding='utf-8') as f:\n"
            "        f.write(json.dumps(line) + '\\n')\n"
            "    if line == 'QUIT':\n"
            "        break\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            log_path = os.path.join(tmp, "opacity.jsonl")
            daemon = ls_mod._LayerShellDaemon(
                helper_cmd=[sys.executable, "-c", helper_code, log_path]
            )
            try:
                disp = ls_mod._LayerShellDisplay(
                    0, 0, 320, 200,
                    click_cb=None, ctrl_click_cb=None, pos_cb=None,
                    xid=0x77, daemon=daemon,
                )
                disp.set_opacity(0.65)
                disp.show()

                deadline = time.monotonic() + 2.0
                lines = []
                while time.monotonic() < deadline:
                    if os.path.exists(log_path):
                        with open(log_path, "r", encoding="utf-8") as f:
                            lines = [json.loads(l) for l in f if l.strip()]
                        if any(l.startswith("SHOW ") for l in lines):
                            break
                    time.sleep(0.02)
                self.assertIn("OPACITY 0x77 0.65", lines)

                # Replay sends cached opacity into a new session.
                replayed = []
                fake_session = types.SimpleNamespace(
                    send_ctrl=lambda b: replayed.append(b.decode("utf-8").strip())
                )
                disp._replay_state(fake_session)
                self.assertIn("OPACITY 0x77 0.65", replayed)
            finally:
                daemon.shutdown(wait=True)

    def test_apply_settings_to_thumbnails_updates_all_live_settings(self):
        t_x11 = mock.Mock(_use_ls=False, live_window=object(), _hidden=False)
        t_ls = mock.Mock(_use_ls=True, live_window=object(), _hidden=False)
        active_win = types.SimpleNamespace(get_xid=lambda: 0x1)
        dummy_app = types.SimpleNamespace(
            config=types.SimpleNamespace(settings={
                "thumbnail_width": 360,
                "thumbnail_height": 220,
                "always_on_top": False,
                "hide_active_client": False,
            }),
            thumbnails={0x1: t_x11, 0x2: t_ls},
            screen=types.SimpleNamespace(get_active_window=lambda: active_win),
            _last_polled_active_xid=None,
            _refresh_hotkey_labels=mock.Mock(),
            _apply_active_borders=mock.Mock(),
        )
        app_mod.EVEOPreview.apply_settings_to_thumbnails(dummy_app)

        for t in (t_x11, t_ls):
            self.assertEqual(t.original_size, (360, 220))
            self.assertFalse(t.is_hovering)
            t.resize.assert_called_once_with(360, 220)
            t.apply_snap_settings.assert_called_once()
            t.set_always_on_top.assert_called_once_with(False)
            t.refresh_title_overlay.assert_called_once()
            t.apply_opacity.assert_called_once()
            t.refresh_border_style.assert_called_once()
            t._start_live_timer.assert_called_once()
        dummy_app._refresh_hotkey_labels.assert_called_once()
        dummy_app._apply_active_borders.assert_called_once_with(0x1)


class X11SnappingAndInputParityTests(unittest.TestCase):
    def test_configure_event_schedules_snap_unless_suppressed(self):
        scheduled = []
        dummy = types.SimpleNamespace(
            _use_ls=False,
            _destroyed=False,
            _hidden=False,
            _ls_x=10,
            _ls_y=20,
            _x11_snap_timer=None,
            _suppress_x11_snap_until=time.monotonic() + 5.0,
            _on_x11_move_settled=mock.Mock(),
        )
        dummy._cancel_timer = lambda attr: thumb_mod.ThumbnailWindow._cancel_timer(dummy, attr)

        ev = types.SimpleNamespace(x=47, y=81)
        with mock.patch.object(thumb_mod.GLib, "timeout_add", side_effect=lambda ms, fn: scheduled.append((ms, fn)) or 99):
            # Suppressed programmatic move updates cached coords but does not schedule snap.
            self.assertFalse(thumb_mod.ThumbnailWindow._on_configure_event(dummy, None, ev))
            self.assertEqual((dummy._ls_x, dummy._ls_y), (47, 81))
            self.assertEqual(scheduled, [])

            # Unsuppressed user drag schedules settle timer.
            dummy._suppress_x11_snap_until = 0.0
            ev2 = types.SimpleNamespace(x=50, y=85)
            self.assertFalse(thumb_mod.ThumbnailWindow._on_configure_event(dummy, None, ev2))
            self.assertEqual(len(scheduled), 1)
            self.assertEqual(scheduled[0][0], 150)
            self.assertEqual(dummy._x11_snap_timer, 99)

    def test_x11_move_settled_waits_while_held_then_snaps_and_saves(self):
        moved = []
        saved = []
        held = [True]
        cfg = types.SimpleNamespace(
            settings={"snap_to_grid": True, "grid_size": 32, "edge_snap": False},
            snap_rects_provider=None,
        )
        dummy = types.SimpleNamespace(
            _use_ls=False,
            _destroyed=False,
            _x11_snap_timer=99,
            _ls_x=47,
            _ls_y=81,
            _target_w=320,
            _target_h=200,
            config=cfg,
            _is_drag_button_held=lambda: held[0],
            get_position=lambda: (47, 81),
            move=lambda x, y: moved.append((x, y)),
            _schedule_pos_save=lambda: saved.append(True),
        )
        dummy._snap_position = lambda x, y: thumb_mod.ThumbnailWindow._snap_position(dummy, x, y)

        # While button is still held, keep waiting (return True).
        self.assertTrue(thumb_mod.ThumbnailWindow._on_x11_move_settled(dummy))
        self.assertEqual(moved, [])
        self.assertEqual(saved, [])

        # Once released, snap (47, 81) -> (32, 96), move, and schedule save.
        held[0] = False
        self.assertFalse(thumb_mod.ThumbnailWindow._on_x11_move_settled(dummy))
        self.assertEqual(moved, [(32, 96)])
        self.assertEqual(saved, [True])
        self.assertIsNone(dummy._x11_snap_timer)

    def test_x11_ctrl_click_minimizes_on_release_unless_dragged(self):
        wnck = mock.Mock()
        dummy = types.SimpleNamespace(
            pinned=False,
            _press_pos=None,
            _ctrl_press=False,
            _dragging=False,
            _drag_threshold=6,
            _suppress_x11_snap_until=99.0,
            wnck_window=wnck,
            activate_client=mock.Mock(),
            begin_move_drag=mock.Mock(),
            toggle_pin=mock.Mock(),
        )
        press_ctrl = types.SimpleNamespace(
            button=1,
            state=thumb_mod.Gdk.ModifierType.CONTROL_MASK,
            x_root=100,
            y_root=100,
            time=1,
        )
        rel = types.SimpleNamespace(button=1)
        thumb_mod.ThumbnailWindow._on_button_press(dummy, None, press_ctrl)
        wnck.minimize.assert_not_called()
        thumb_mod.ThumbnailWindow._on_button_release(dummy, None, rel)
        wnck.minimize.assert_called_once()
        dummy.activate_client.assert_not_called()

        # Plain left-click activates on release.
        press_plain = types.SimpleNamespace(button=1, state=0, x_root=100, y_root=100, time=2)
        thumb_mod.ThumbnailWindow._on_button_press(dummy, None, press_plain)
        thumb_mod.ThumbnailWindow._on_button_release(dummy, None, rel)
        dummy.activate_client.assert_called_once_with(debounce=True)


if __name__ == "__main__":
    unittest.main()
