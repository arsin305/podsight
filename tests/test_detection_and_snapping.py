"""Unit tests for EVE window detection, snapping math, and thumbnail ordering."""
import types
import unittest
from unittest import mock

from podsight_pkg import app as app_mod
from podsight_pkg import thumbnail as thumb_mod


class _FakeWindow:
    def __init__(self, name, pid=12345, xid=0x100):
        self._name = name
        self._pid = pid
        self._xid = xid

    def get_name(self):
        return self._name

    def get_pid(self):
        return self._pid

    def get_xid(self):
        return self._xid


class DetectionTests(unittest.TestCase):
    def test_rejects_self_pid_and_podsight_titles(self):
        self.assertFalse(app_mod.is_eve_window_steamaware(
            _FakeWindow("EVE - Main", pid=app_mod.SELF_PID)
        ))
        self.assertFalse(app_mod.is_eve_window_steamaware(
            _FakeWindow("PodSight", pid=99999)
        ))
        self.assertFalse(app_mod.is_eve_window_steamaware(
            _FakeWindow("EVE-O Preview", pid=99999)
        ))

    def test_accepts_resolved_character_title_even_with_launcher_like_cmdline(self):
        # Regression: "EVE - <Character>" must short-circuit before cmdline checks
        # so random substrings in JWT ssoToken arguments can never reject a client.
        win = _FakeWindow("EVE - Decrosi", pid=55555)
        with mock.patch.object(app_mod, "_proc_cmdline_contains", return_value=True):
            self.assertTrue(app_mod.is_eve_window_steamaware(win))

    def test_rejects_launcher_and_transient_titles(self):
        for title in ("EVE Launcher", "Untitled window", "Wine desktop", "EVE", "EVE Online", ""):
            win = _FakeWindow(title, pid=55555)
            with mock.patch.object(app_mod, "_proc_cmdline_contains", return_value=False):
                self.assertFalse(
                    app_mod.is_eve_window_steamaware(win),
                    f"Expected {title!r} to be rejected",
                )

    def test_rejects_qtwebengine_launcher_process(self):
        win = _FakeWindow("EVE Online Client", pid=55555)
        def fake_cmdline(_pid, needles):
            return "qtwebengine" in needles
        with mock.patch.object(app_mod, "_proc_cmdline_contains", side_effect=fake_cmdline):
            self.assertFalse(app_mod.is_eve_window_steamaware(win))

    def test_accepts_exefile_cmdline_fallback_for_non_generic_title(self):
        win = _FakeWindow("Character Select", pid=55555)
        def fake_cmdline(_pid, needles):
            return "exefile.exe" in needles
        with mock.patch.object(app_mod, "_proc_cmdline_contains", side_effect=fake_cmdline):
            self.assertTrue(app_mod.is_eve_window_steamaware(win))


class SnappingAndOrderingTests(unittest.TestCase):
    def _make_dummy_thumb(self, settings, rects=None, w=320, h=200):
        cfg = types.SimpleNamespace(
            settings=dict(settings),
            snap_rects_provider=(lambda exclude=None: list(rects or [])),
        )
        return types.SimpleNamespace(config=cfg, _target_w=w, _target_h=h)

    def test_grid_snap_quantizes_to_grid_size(self):
        t = self._make_dummy_thumb({"snap_to_grid": True, "grid_size": 32, "edge_snap": False})
        self.assertEqual(thumb_mod.ThumbnailWindow._snap_position(t, 47, 81), (32, 96))
        self.assertEqual(thumb_mod.ThumbnailWindow._snap_position(t, -10, 15), (0, 0))

    def test_edge_snap_clicks_flush_and_aligns_top_edge(self):
        # Sibling sits at (100, 100) with size 320x200 -> right edge is 420.
        t = self._make_dummy_thumb(
            {"snap_to_grid": False, "edge_snap": True},
            rects=[(100, 100, 320, 200)],
        )
        # Drop near x=426 (within 12px of 420) and y=105 (within 12px of 100).
        self.assertEqual(thumb_mod.ThumbnailWindow._snap_position(t, 426, 105), (420, 100))

    def test_ordered_xids_sorts_left_to_right_then_top_to_bottom(self):
        dummy_app = types.SimpleNamespace(
            thumbnails={
                0x3: types.SimpleNamespace(get_screen_pos=lambda: (400, 100)),
                0x1: types.SimpleNamespace(get_screen_pos=lambda: (100, 250)),
                0x2: types.SimpleNamespace(get_screen_pos=lambda: (100, 50)),
            }
        )
        self.assertEqual(app_mod.EVEOPreview._ordered_xids(dummy_app), [0x2, 0x1, 0x3])

    def test_default_layout_picks_first_saved_layout_and_next_free_slot(self):
        t1 = types.SimpleNamespace(get_screen_pos=lambda: (100, 50))
        t2 = types.SimpleNamespace(get_screen_pos=lambda: (0, 0))
        dummy_app = types.SimpleNamespace(
            config=types.SimpleNamespace(settings={
                "layouts": {
                    "Mining": [[100, 50], [430, 50]],
                    "Alt": [[10, 10], [20, 20]],
                }
            }),
            thumbnails={0x1: t1, 0x2: t2},
        )
        dummy_app._default_layout_entry = (
            lambda: app_mod.EVEOPreview._default_layout_entry(dummy_app)
        )

        # First layout in insertion order is "Mining", not alphabetical "Alt".
        self.assertEqual(dummy_app._default_layout_entry()[0], "Mining")
        # Slot 0 (100, 50) is occupied by t1, so t2 gets slot 1 (430, 50).
        self.assertEqual(
            app_mod.EVEOPreview._next_default_layout_pos(dummy_app, exclude=t2),
            (430, 50),
        )
        # Once both slots are occupied, returns None so fallback placement runs.
        t2.get_screen_pos = lambda: (430, 50)
        t3 = types.SimpleNamespace(get_screen_pos=lambda: (0, 0))
        dummy_app.thumbnails[0x3] = t3
        self.assertIsNone(
            app_mod.EVEOPreview._next_default_layout_pos(dummy_app, exclude=t3)
        )

    def test_poll_thumbnail_order_marks_layout_dirty_on_user_move(self):
        pos = [100, 50]
        t1 = types.SimpleNamespace(get_screen_pos=lambda: tuple(pos))
        dirty_calls = []
        dummy_app = types.SimpleNamespace(
            thumbnails={0x1: t1},
            config=types.SimpleNamespace(settings={"edge_snap": False}),
            _last_order=((0x1, 100, 50),),
            _suppress_move_prompt_until=0.0,
            _refresh_hotkey_labels=mock.Mock(),
            _set_layout_dirty=lambda v: dirty_calls.append(v),
        )
        dummy_app._ordered_xids = lambda: app_mod.EVEOPreview._ordered_xids(dummy_app)

        # Tiny 2px jitter should not trigger the reminder.
        pos[:] = [102, 50]
        app_mod.EVEOPreview._poll_thumbnail_order(dummy_app)
        self.assertEqual(dirty_calls, [])

        # Larger user drag triggers the save-layout reminder.
        pos[:] = [250, 120]
        app_mod.EVEOPreview._poll_thumbnail_order(dummy_app)
        self.assertEqual(dirty_calls, [True])


if __name__ == "__main__":
    unittest.main()
