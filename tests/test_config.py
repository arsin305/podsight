"""Unit tests for configuration load, merge, XDG support, and legacy migration."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from podsight_pkg import config as config_mod


def _without_xdg_env():
    env = os.environ.copy()
    env.pop("XDG_CONFIG_HOME", None)
    return mock.patch.dict(os.environ, env, clear=True)


class ConfigTests(unittest.TestCase):
    def test_creates_defaults_when_no_config_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            fake_old = fake_home / ".config" / "eve-o-preview-linux" / "config.json"
            with _without_xdg_env(), \
                 mock.patch.object(config_mod._Path, "home", return_value=fake_home), \
                 mock.patch.object(config_mod, "_OLD_CONFIG", fake_old):
                cfg = config_mod.Config()
                self.assertEqual(cfg.settings["thumbnail_width"], 320)
                self.assertEqual(cfg.settings["refresh_fps"], 10)
                self.assertTrue(cfg.config_dir.is_dir())

    def test_merges_partial_user_config_over_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            cfg_dir = fake_home / ".config" / "podsight"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "config.json").write_text(
                json.dumps({"refresh_fps": 25, "snap_to_grid": True}),
                encoding="utf-8",
            )
            fake_old = fake_home / ".config" / "eve-o-preview-linux" / "config.json"
            with _without_xdg_env(), \
                 mock.patch.object(config_mod._Path, "home", return_value=fake_home), \
                 mock.patch.object(config_mod, "_OLD_CONFIG", fake_old):
                cfg = config_mod.Config()
                self.assertEqual(cfg.settings["refresh_fps"], 25)
                self.assertTrue(cfg.settings["snap_to_grid"])
                # Unspecified keys still receive defaults
                self.assertEqual(cfg.settings["thumbnail_width"], 320)
                self.assertEqual(cfg.settings["active_border_color"], "#00FF00")

    def test_migrates_legacy_config_by_copying(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            old_file = fake_home / ".config" / "eve-o-preview-linux" / "config.json"
            old_file.parent.mkdir(parents=True)
            old_file.write_text(json.dumps({"opacity": 0.75}), encoding="utf-8")

            with _without_xdg_env(), \
                 mock.patch.object(config_mod._Path, "home", return_value=fake_home), \
                 mock.patch.object(config_mod, "_OLD_CONFIG", old_file):
                cfg = config_mod.Config()
                self.assertEqual(cfg.settings["opacity"], 0.75)
                self.assertTrue(cfg.config_file.exists())
                # Legacy file is preserved (copied, not moved)
                self.assertTrue(old_file.exists())

    def test_corrupt_json_falls_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            cfg_dir = fake_home / ".config" / "podsight"
            cfg_dir.mkdir(parents=True)
            (cfg_dir / "config.json").write_text("{not valid json", encoding="utf-8")
            fake_old = fake_home / ".config" / "eve-o-preview-linux" / "config.json"

            with _without_xdg_env(), \
                 mock.patch.object(config_mod._Path, "home", return_value=fake_home), \
                 mock.patch.object(config_mod, "_OLD_CONFIG", fake_old):
                cfg = config_mod.Config()
                self.assertEqual(cfg.settings["thumbnail_width"], 320)

    def test_respects_xdg_config_home_and_migrates_within_xdg(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            fake_xdg = Path(tmp) / "xdg-config"
            old_xdg = fake_xdg / "eve-o-preview-linux" / "config.json"
            old_xdg.parent.mkdir(parents=True)
            old_xdg.write_text(json.dumps({"refresh_fps": 30}), encoding="utf-8")

            fake_default_old = fake_home / ".config" / "eve-o-preview-linux" / "config.json"
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(fake_xdg)}), \
                 mock.patch.object(config_mod._Path, "home", return_value=fake_home), \
                 mock.patch.object(config_mod, "_OLD_CONFIG", fake_default_old):
                cfg = config_mod.Config()
                self.assertEqual(cfg.config_dir, fake_xdg / "podsight")
                self.assertEqual(cfg.settings["refresh_fps"], 30)
                self.assertTrue((fake_xdg / "podsight" / "config.json").exists())
                self.assertFalse((fake_home / ".config" / "podsight").exists())


if __name__ == "__main__":
    unittest.main()
