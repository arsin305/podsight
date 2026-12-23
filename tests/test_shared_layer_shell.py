"""Unit tests for Milestone 3: shared Wayland helper daemon and binary frame IPC."""
import ast
import ctypes
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

from podsight_pkg import app as app_mod
from podsight_pkg import capture as capture_mod
from podsight_pkg import layer_shell as ls_mod
from podsight_pkg import stats as stats_mod
from podsight_pkg import thumbnail as thumb_mod


# Lightweight mock helper that speaks the exact Milestone 3 binary wire
# protocol and logs received commands/frames to a JSON-lines file so tests can
# verify real subprocess IPC without needing a Wayland compositor.
_MOCK_HELPER_SCRIPT = r"""
import json, sys

log_path = sys.argv[1]
emit_on_add = ("--emit-events" in sys.argv[2:])
buf = sys.stdin.buffer


def record(entry):
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def read_exact(n):
    chunks = []
    rem = n
    while rem > 0:
        c = buf.read(rem)
        if not c:
            return None
        chunks.append(c)
        rem -= len(c)
    return b"".join(chunks)


while True:
    raw = buf.readline()
    if not raw:
        break
    line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
    if not line:
        continue
    cmd, _, rest = line.partition(" ")
    if cmd == "BINFRAME":
        parts = rest.split(" ")
        xid, w, h, rs, alpha, nbytes = (
            parts[0], int(parts[1]), int(parts[2]), int(parts[3]),
            parts[4] == "1", int(parts[5]),
        )
        data = read_exact(nbytes)
        if data is None:
            break
        record({
            "cmd": "BINFRAME", "xid": xid, "w": w, "h": h, "rs": rs,
            "alpha": alpha, "len": len(data), "sample": list(data[:6]),
        })
    elif cmd == "QUIT":
        record({"cmd": "QUIT"})
        break
    else:
        record({"cmd": cmd, "rest": rest})
        if cmd == "ADD" and emit_on_add:
            xid = rest.split(" ")[0]
            sys.stdout.write(f"{xid} POS 123 456\n")
            sys.stdout.write(f"{xid} CLICK\n")
            sys.stdout.flush()
"""


def _wait_for(predicate, timeout=2.5, step=0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(step)
    return predicate()


def _read_jsonl(path):
    if not os.path.exists(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


class RawRgbCaptureTests(unittest.TestCase):
    def _make_ximage(self, raw_bytes, w, h, stride, red_mask=0):
        buf = ctypes.create_string_buffer(raw_bytes, len(raw_bytes))
        img = capture_mod._XImage()
        img.width = w
        img.height = h
        img.bytes_per_line = stride
        img.bits_per_pixel = 32
        img.byte_order = capture_mod._LSBFirst
        img.red_mask = red_mask
        img.data = ctypes.addressof(buf)
        return img, buf

    def test_ximage_to_rgb_swizzles_bgrx_default_and_rgbx_override(self):
        # 2x1 pixels in BGRX: pixel0=(B=10,G=20,R=30,X=0), pixel1=(B=40,G=50,R=60,X=0)
        raw = bytes([10, 20, 30, 0, 40, 50, 60, 0])
        img, _keep = self._make_ximage(raw, w=2, h=1, stride=8, red_mask=0)
        res = capture_mod._ximage_to_rgb(ctypes.pointer(img))
        self.assertEqual(res, (2, 1, 6, bytes([30, 20, 10, 60, 50, 40])))

        # With red_mask=0x000000FF, channel order is RGBX.
        img2, _keep2 = self._make_ximage(raw, w=2, h=1, stride=8, red_mask=0x000000FF)
        res2 = capture_mod._ximage_to_rgb(ctypes.pointer(img2))
        self.assertEqual(res2, (2, 1, 6, bytes([10, 20, 30, 40, 50, 60])))

    def test_ximage_to_rgb_handles_padded_rowstride(self):
        # 1x2 image with stride=8 (4 bytes of padding per row)
        raw = bytes([1, 2, 3, 0, 99, 99, 99, 99, 4, 5, 6, 0, 88, 88, 88, 88])
        img, _keep = self._make_ximage(raw, w=1, h=2, stride=8, red_mask=0)
        res = capture_mod._ximage_to_rgb(ctypes.pointer(img))
        self.assertEqual(res, (1, 2, 3, bytes([3, 2, 1, 6, 5, 4])))

    def test_grab_scaled_rgb_guards_unavailable_and_zero_dimensions(self):
        with mock.patch.object(capture_mod, "AVAILABLE", False):
            self.assertIsNone(capture_mod.grab_scaled_rgb(0x1, 100, 100, 32, 20))
        with mock.patch.object(capture_mod, "AVAILABLE", True):
            self.assertIsNone(capture_mod.grab_scaled_rgb(0x1, 0, 100, 32, 20))
            self.assertIsNone(capture_mod.grab_scaled_rgb(0x1, 100, 100, 0, 20))

    def test_layer_shell_tick_uses_grab_scaled_rgb_directly(self):
        captured_cb = {}

        class _FakeSource:
            def set_priority(self, _p):
                pass
            def set_callback(self, cb):
                captured_cb["tick"] = cb
            def attach(self):
                return 42

        raw_sent = []
        fake_ls = types.SimpleNamespace(
            send_raw_frame=lambda w, h, rs, data, has_alpha=False: raw_sent.append(
                (w, h, rs, data, has_alpha)
            ),
            send_frame=mock.Mock(),
        )
        stats = stats_mod._Stats()
        dummy = types.SimpleNamespace(
            update_id=None,
            config=types.SimpleNamespace(settings={"refresh_fps": 10}),
            live_window=types.SimpleNamespace(
                get_width=lambda: 1920, get_height=lambda: 1080, is_viewable=lambda: True
            ),
            wnck_window=types.SimpleNamespace(
                get_name=lambda: "EVE - Pilot", is_minimized=lambda: False
            ),
            _destroyed=False,
            _hidden=False,
            _use_ls=True,
            _ls=fake_ls,
            _always_on_top=True,
            _capture_xid=0x555,
            _root_xid=0x555,
            _target_w=2,
            _target_h=1,
            _showing_fallback_key=(2, 1),
        )

        rgb_tuple = (2, 1, 6, b"\x01\x02\x03\x04\x05\x06")
        with mock.patch.object(thumb_mod.GLib, "timeout_source_new", return_value=_FakeSource()), \
             mock.patch.object(thumb_mod, "STATS", stats), \
             mock.patch.object(thumb_mod.capture, "grab_scaled_rgb", return_value=rgb_tuple) as rgb_mock, \
             mock.patch.object(thumb_mod.capture, "grab_scaled") as pb_mock:
            thumb_mod.ThumbnailWindow._start_live_timer(dummy)
            self.assertTrue(captured_cb["tick"]())

        rgb_mock.assert_called_once_with(0x555, 1920, 1080, 2, 1)
        pb_mock.assert_not_called()
        fake_ls.send_frame.assert_not_called()
        self.assertEqual(raw_sent, [(2, 1, 6, b"\x01\x02\x03\x04\x05\x06", False)])
        self.assertIsNone(dummy._showing_fallback_key)
        self.assertEqual(stats._per_thumb[id(dummy)]["frames"], 1)


class BinaryProtocolAndCoalescingTests(unittest.TestCase):
    def test_helper_script_compiles_and_uses_no_base64_or_add_alpha(self):
        compile(ls_mod._LAYER_SHELL_HELPER, "<layer_shell_helper>", "exec")
        self.assertNotIn("base64", ls_mod._LAYER_SHELL_HELPER)
        self.assertNotIn("add_alpha", ls_mod._LAYER_SHELL_HELPER)
        with open(ls_mod.__file__, "r", encoding="utf-8") as f:
            src = f.read()
        tree = ast.parse(src)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        self.assertNotIn("base64", imported)
        self.assertNotIn("add_alpha", src)

    def test_encode_binframe_and_pixbuf_to_frame(self):
        hdr, payload = ls_mod.encode_binframe("0xabc", 4, 2, 12, False, bytearray(24))
        self.assertEqual(hdr, b"BINFRAME 0xabc 4 2 12 0 24\n")
        self.assertIsInstance(payload, bytes)
        self.assertEqual(len(payload), 24)

        fake_pb = types.SimpleNamespace(
            get_width=lambda: 3,
            get_height=lambda: 2,
            get_rowstride=lambda: 12,
            get_has_alpha=lambda: True,
            get_pixels=lambda: b"A" * 24,
        )
        self.assertEqual(ls_mod.pixbuf_to_frame(fake_pb), (3, 2, 12, True, b"A" * 24))

    def test_proc_session_coalesces_per_xid_fairly_without_dropping_siblings(self):
        class _CaptureStream:
            def __init__(self):
                self.buf = bytearray()
                self.closed = False
                self._lock = threading.Lock()
            def write(self, data):
                with self._lock:
                    self.buf.extend(data)
            def flush(self):
                pass
            def close(self):
                self.closed = True
            def snapshot(self):
                with self._lock:
                    return bytes(self.buf)

        written = _CaptureStream()
        fake_proc = types.SimpleNamespace(stdin=written)
        session = ls_mod._ProcSession(fake_proc)

        # Queue 10 frames for each of two clients before the writer drains.
        for i in range(10):
            h1, p1 = ls_mod.encode_binframe("0x1", 1, 1, 3, False, bytes([1, 1, i]))
            h2, p2 = ls_mod.encode_binframe("0x2", 1, 1, 3, False, bytes([2, 2, i]))
            session.send_frame("0x1", h1, p1)
            session.send_frame("0x2", h2, p2)

        # Drain in a background thread, then stop once both frames are written.
        t = threading.Thread(target=session.write_loop, daemon=True)
        t.start()
        expected = (
            b"BINFRAME 0x1 1 1 3 0 3\n" + bytes([1, 1, 9]) +
            b"BINFRAME 0x2 1 1 3 0 3\n" + bytes([2, 2, 9])
        )
        ok = _wait_for(lambda: len(written.snapshot()) >= len(expected))
        session.close(send_quit=False)
        t.join(timeout=2.0)

        self.assertTrue(ok)
        self.assertTrue(written.closed)
        self.assertEqual(written.snapshot(), expected)

    def test_helper_idle_coalescing_schedules_once_per_xid_per_burst(self):
        # Exercise the exact coalescing pattern used inside _LAYER_SHELL_HELPER.
        ns = {}
        # Compile only the helper's coalescing functions with mocked Gtk/GLib.
        idle_calls = []
        applied = []

        class _FakeWin:
            def __init__(self, xid):
                self.xid = xid
            def set_frame(self, w, h, rs, has_alpha, data):
                applied.append((self.xid, w, h, has_alpha, data))

        ns["_thumbs"] = {"0x1": _FakeWin("0x1"), "0x2": _FakeWin("0x2")}
        ns["_frame_lock"] = threading.Lock()
        ns["_pending_frames"] = {}
        ns["_frame_scheduled"] = set()
        ns["GLib"] = types.SimpleNamespace(
            idle_add=lambda fn, *args: idle_calls.append((fn, args))
        )

        # Extract _drain_frame definition directly from _LAYER_SHELL_HELPER so
        # this test stays coupled to the real helper implementation.
        start = ls_mod._LAYER_SHELL_HELPER.index("def _drain_frame(xid):")
        end = ls_mod._LAYER_SHELL_HELPER.index("def _cmd_add(")
        exec(ls_mod._LAYER_SHELL_HELPER[start:end], ns)
        drain_frame = ns["_drain_frame"]

        for i in range(20):
            for xid in ("0x1", "0x2"):
                with ns["_frame_lock"]:
                    ns["_pending_frames"][xid] = (2, 2, 6, False, bytes([i]))
                    if xid not in ns["_frame_scheduled"]:
                        ns["_frame_scheduled"].add(xid)
                        ns["GLib"].idle_add(drain_frame, xid)

        # Burst of 40 frames across 2 windows must schedule exactly 2 idles.
        self.assertEqual(len(idle_calls), 2)

        for fn, args in idle_calls:
            self.assertFalse(fn(*args))

        self.assertEqual(applied, [
            ("0x1", 2, 2, False, bytes([19])),
            ("0x2", 2, 2, False, bytes([19])),
        ])
        self.assertEqual(ns["_frame_scheduled"], set())
        self.assertEqual(ns["_pending_frames"], {})


class SharedDaemonIntegrationTests(unittest.TestCase):
    def test_multiple_displays_share_one_helper_multiplex_and_auto_shutdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = os.path.join(tmp, "ipc.jsonl")
            daemon = ls_mod._LayerShellDaemon(
                helper_cmd=[
                    sys.executable, "-c", _MOCK_HELPER_SCRIPT,
                    log_path, "--emit-events",
                ]
            )
            events = []

            def fake_idle_add(fn, *args, **_kwargs):
                fn(*args)
                return 1

            with mock.patch.object(ls_mod.GLib, "idle_add", side_effect=fake_idle_add):
                d1 = ls_mod._LayerShellDisplay(
                    10, 20, 320, 200,
                    click_cb=lambda: events.append(("click", "d1")),
                    ctrl_click_cb=None,
                    pos_cb=lambda x, y: events.append(("pos", "d1", x, y)),
                    xid=0x101, daemon=daemon,
                )
                d2 = ls_mod._LayerShellDisplay(
                    350, 20, 320, 200,
                    click_cb=lambda: events.append(("click", "d2")),
                    ctrl_click_cb=None,
                    pos_cb=lambda x, y: events.append(("pos", "d2", x, y)),
                    xid=0x202, daemon=daemon,
                )
                d3 = ls_mod._LayerShellDisplay(
                    690, 20, 320, 200,
                    click_cb=lambda: events.append(("click", "d3")),
                    ctrl_click_cb=None,
                    pos_cb=lambda x, y: events.append(("pos", "d3", x, y)),
                    xid=0x303, daemon=daemon,
                )

                # Exactly ONE shared subprocess PID across all 3 displays.
                shared_pid = daemon.pid
                self.assertIsNotNone(shared_pid)
                self.assertEqual(d1.pid, shared_pid)
                self.assertEqual(d2.pid, shared_pid)
                self.assertEqual(d3.pid, shared_pid)
                proc = daemon._session.proc

                d1.send_title("Pilot One")
                d1.send_raw_frame(2, 1, 6, bytes([11, 22, 33, 44, 55, 66]), has_alpha=False)
                d2.send_raw_frame(1, 1, 4, bytes([7, 8, 9, 255]), has_alpha=True)
                d1.show()

                self.assertTrue(_wait_for(
                    lambda: len([e for e in _read_jsonl(log_path) if e["cmd"] == "BINFRAME"]) >= 2
                ))
                self.assertTrue(_wait_for(lambda: len(events) >= 6))

                # Helper-emitted POS must also update display's cached coords.
                self.assertEqual((d1._x, d1._y), (123, 456))
                self.assertIn(("click", "d1"), events)
                self.assertIn(("click", "d2"), events)
                self.assertIn(("click", "d3"), events)

                # Removing two displays keeps the shared helper running.
                d1.destroy()
                d2.destroy()
                self.assertEqual(daemon.pid, shared_pid)
                self.assertIsNone(d1.pid)
                self.assertIsNone(d2.pid)
                self.assertEqual(d3.pid, shared_pid)

                # Removing the last display shuts down and reaps the helper.
                d3.destroy()
                self.assertIsNone(daemon.pid)
                self.assertTrue(_wait_for(lambda: proc.poll() is not None))
                self.assertEqual(proc.poll(), 0)

            records = _read_jsonl(log_path)
            cmds = [r["cmd"] for r in records]
            self.assertEqual(cmds.count("ADD"), 3)
            self.assertEqual(cmds.count("REMOVE"), 3)
            self.assertIn("QUIT", cmds)
            frames = {r["xid"]: r for r in records if r["cmd"] == "BINFRAME"}
            self.assertEqual(frames["0x101"]["alpha"], False)
            self.assertEqual(frames["0x101"]["sample"], [11, 22, 33, 44, 55, 66])
            self.assertEqual(frames["0x202"]["alpha"], True)
            self.assertEqual(frames["0x202"]["sample"], [7, 8, 9, 255])

    def test_daemon_restarts_after_unexpected_exit_and_replays_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = os.path.join(tmp, "restart.jsonl")
            daemon = ls_mod._LayerShellDaemon(
                helper_cmd=[sys.executable, "-c", _MOCK_HELPER_SCRIPT, log_path]
            )
            restart_timers = []

            def fake_timeout_add(delay_ms, fn):
                restart_timers.append((delay_ms, fn))
                return 1

            try:
                d1 = ls_mod._LayerShellDisplay(
                    50, 60, 320, 200,
                    click_cb=None, ctrl_click_cb=None, pos_cb=None,
                    xid=0xAAA, daemon=daemon,
                )
                d1.send_title("Decrosi")
                d1.set_hotkey("Ctrl+Alt+1")
                d1.set_pinned(True)
                d1.set_snap(32, True)
                d1.set_rects([(400, 60, 320, 200)])
                d1.send_active(True, "#00FF00")
                d1.show()

                first_pid = daemon.pid
                first_proc = daemon._session.proc
                self.assertTrue(_wait_for(
                    lambda: any(r["cmd"] == "SHOW" for r in _read_jsonl(log_path))
                ))

                # Clear log before crashing the helper so we observe ONLY replay.
                open(log_path, "w", encoding="utf-8").close()

                with mock.patch.object(ls_mod.GLib, "timeout_add", side_effect=fake_timeout_add):
                    first_proc.kill()
                    self.assertTrue(_wait_for(lambda: len(restart_timers) == 1))

                self.assertIsNotNone(first_proc.poll())
                # Trigger the scheduled restart callback on the main thread.
                _delay, restart_fn = restart_timers[0]
                self.assertFalse(restart_fn())

                second_pid = daemon.pid
                self.assertIsNotNone(second_pid)
                self.assertNotEqual(second_pid, first_pid)

                self.assertTrue(_wait_for(
                    lambda: any(r["cmd"] == "SHOW" for r in _read_jsonl(log_path))
                ))
                replayed = _read_jsonl(log_path)
                replay_cmds = [r["cmd"] for r in replayed]
                for expected_cmd in ("ADD", "TITLE", "HOTKEY", "PINNED", "SNAP", "RECTS", "ACTIVE", "SHOW"):
                    self.assertIn(expected_cmd, replay_cmds)
            finally:
                daemon.shutdown(wait=True)

    def test_daemon_stops_restarting_after_crash_limit(self):
        daemon = ls_mod._LayerShellDaemon()
        fake_session = types.SimpleNamespace(proc=None, stopped=False)
        daemon._displays["0x1"] = object()
        scheduled = []

        with mock.patch.object(ls_mod.GLib, "timeout_add", side_effect=lambda d, fn: scheduled.append(d)):
            for _ in range(daemon._MAX_RESTARTS + 2):
                daemon._session = fake_session
                daemon._restart_scheduled = False
                daemon._on_session_exited(fake_session)

        self.assertEqual(len(scheduled), daemon._MAX_RESTARTS)


class AppDestroyCleanupTests(unittest.TestCase):
    def test_app_destroy_tears_down_thumbnails_and_shuts_down_daemon(self):
        disconnected = []
        win = types.SimpleNamespace(disconnect=lambda hid: disconnected.append(hid))
        t1, t2 = mock.Mock(), mock.Mock()
        dummy_app = types.SimpleNamespace(
            _row_name_watches={0x1: (win, 11)},
            _pending_watches={0x2: (win, 22)},
            thumbnails={0x1: t1, 0x2: t2},
        )
        dummy_app._disconnect_watch = lambda w: app_mod.EVEOPreview._disconnect_watch(dummy_app, w)

        with mock.patch.object(app_mod.layer_shell, "shutdown_daemon") as shutdown_mock:
            app_mod.EVEOPreview._on_app_destroy(dummy_app)

        self.assertEqual(disconnected, [11, 22])
        t1.destroy.assert_called_once()
        t2.destroy.assert_called_once()
        self.assertEqual(dummy_app.thumbnails, {})
        shutdown_mock.assert_called_once_with(wait=True)


if __name__ == "__main__":
    unittest.main()
