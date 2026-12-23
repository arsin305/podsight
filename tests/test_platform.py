"""Unit tests for distro install hints, installer parity, and X11 error routing."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from podsight_pkg import __version__
from podsight_pkg import platform as platform_mod


_REPO_ROOT = Path(__file__).resolve().parent.parent


class DistroHintTests(unittest.TestCase):
    def test_detect_fedora_family(self):
        self.assertEqual(
            platform_mod.detect_distro_family('ID=fedora\nVERSION_ID=44\n'),
            "fedora",
        )
        self.assertEqual(
            platform_mod.detect_distro_family('ID=bazzite\nID_LIKE="fedora"\n'),
            "fedora",
        )

    def test_detect_atomic_fedora_variants(self):
        self.assertTrue(platform_mod.is_ostree_fedora('ID=bazzite\nID_LIKE="fedora"\n'))
        self.assertTrue(platform_mod.is_ostree_fedora('ID=fedora\nVARIANT_ID=kinoite\n'))
        self.assertTrue(platform_mod.is_ostree_fedora('ID=fedora\nVARIANT_ID=silverblue\n'))
        self.assertFalse(platform_mod.is_ostree_fedora('ID=fedora\nVARIANT_ID=kde\n'))
        self.assertFalse(platform_mod.is_ostree_fedora('ID=ubuntu\nID_LIKE=debian\n'))

    def test_detect_debian_ubuntu_family(self):
        self.assertEqual(
            platform_mod.detect_distro_family('ID=ubuntu\nID_LIKE=debian\n'),
            "debian",
        )
        self.assertEqual(
            platform_mod.detect_distro_family('ID=pop\nID_LIKE="ubuntu debian"\n'),
            "debian",
        )

    def test_detect_arch_family(self):
        self.assertEqual(
            platform_mod.detect_distro_family('ID=arch\n'),
            "arch",
        )
        self.assertEqual(
            platform_mod.detect_distro_family('ID=cachyos\nID_LIKE=arch\n'),
            "arch",
        )

    def test_detect_unknown_returns_none(self):
        self.assertIsNone(platform_mod.detect_distro_family('ID=gentoo\n'))

    def test_install_hint_per_distro_and_atomic_fedora(self):
        self.assertIn("dnf install", platform_mod.install_hint("core", family="fedora"))
        self.assertIn(
            "rpm-ostree install python3 python3-gobject gtk3 libwnck3",
            platform_mod.install_hint("core", family="fedora", atomic=True),
        )
        self.assertIn("apt install", platform_mod.install_hint("core", family="debian"))
        self.assertIn("python-gobject", platform_mod.install_hint("core", family="arch"))
        self.assertIn("libayatana-appindicator", platform_mod.install_hint("tray", family="arch"))

    def test_install_hint_unknown_lists_all_three(self):
        hint = platform_mod.install_hint("tray", family="unknown")
        self.assertIn("Fedora:", hint)
        self.assertIn("Ubuntu/Debian:", hint)
        self.assertIn("Arch:", hint)

    def test_installer_package_names_match_platform_hints(self):
        script = (_REPO_ROOT / "install.sh").read_text(encoding="utf-8")
        # Core packages across all 3 families
        self.assertIn("python3 python3-gobject gtk3 libwnck3", script)
        self.assertIn("python3 python3-gi gir1.2-gtk-3.0 gir1.2-wnck-3.0", script)
        self.assertIn("python python-gobject gtk3 libwnck3", script)
        # Optional distro package mappings must stay aligned with platform.py
        for feature in ("layer_shell", "tray", "focus_tools"):
            for fam in ("fedora", "debian", "arch"):
                cmd = platform_mod._INSTALL_COMMANDS[feature][fam]
                pkgs = cmd.split()[3:] if cmd.startswith("sudo ") else cmd.split()[2:]
                for pkg in pkgs:
                    self.assertIn(pkg, script, f"{pkg} ({feature}/{fam}) missing from install.sh")


class InstallerSandboxTests(unittest.TestCase):
    def test_install_and_uninstall_scripts_syntax_and_xdg_roundtrip(self):
        for name in ("install.sh", "uninstall.sh"):
            res = subprocess.run(
                ["bash", "-n", str(_REPO_ROOT / name)],
                capture_output=True, text=True, timeout=5,
            )
            self.assertEqual(res.returncode, 0, res.stderr)

        with tempfile.TemporaryDirectory() as tmp:
            # Include '&' in HOME path to prove .desktop Exec substitution is safe.
            fake_home = Path(tmp) / "user&home"
            fake_data = Path(tmp) / "xdg-data"
            fake_cfg = Path(tmp) / "xdg-config"
            fake_state = Path(tmp) / "xdg-state"
            fake_home.mkdir()
            (fake_cfg / "podsight").mkdir(parents=True)
            cfg_marker = fake_cfg / "podsight" / "config.json"
            cfg_marker.write_text('{"refresh_fps": 15}', encoding="utf-8")

            env = os.environ.copy()
            env["HOME"] = str(fake_home)
            env["XDG_DATA_HOME"] = str(fake_data)
            env["XDG_CONFIG_HOME"] = str(fake_cfg)
            env["XDG_STATE_HOME"] = str(fake_state)

            inst = subprocess.run(
                ["bash", str(_REPO_ROOT / "install.sh")],
                capture_output=True, text=True, env=env, timeout=15,
            )
            self.assertEqual(inst.returncode, 0, inst.stdout + inst.stderr)

            launcher = fake_home / ".local" / "bin" / "podsight"
            desktop = fake_data / "applications" / "podsight.desktop"
            icon = fake_data / "icons" / "hicolor" / "scalable" / "apps" / "podsight.svg"
            app_py = fake_data / "podsight" / "podsight.py"

            for path in (launcher, desktop, icon, app_py):
                self.assertTrue(path.exists(), f"Expected installed file: {path}")

            desktop_text = desktop.read_text(encoding="utf-8")
            self.assertNotIn("@LAUNCHER@", desktop_text)
            self.assertIn(f"Exec={launcher}", desktop_text)

            # Installed launcher must pass --version directly to stdout (not log file).
            ver = subprocess.run(
                [str(launcher), "--version"],
                capture_output=True, text=True, env=env, timeout=5,
            )
            self.assertEqual(ver.returncode, 0, ver.stderr)
            self.assertEqual(ver.stdout.strip(), f"PodSight {__version__}")

            uninst = subprocess.run(
                ["bash", str(_REPO_ROOT / "uninstall.sh")],
                capture_output=True, text=True, env=env, timeout=10,
            )
            self.assertEqual(uninst.returncode, 0, uninst.stdout + uninst.stderr)
            for path in (launcher, desktop, icon, fake_data / "podsight"):
                self.assertFalse(path.exists(), f"Expected removed path: {path}")
            # User config must survive uninstall.
            self.assertTrue(cfg_marker.exists())


class XErrorDispatcherTests(unittest.TestCase):
    def test_routes_errors_by_display_pointer_without_collision(self):
        hits_a = []
        hits_b = []
        dpy_a = 0x10001
        dpy_b = 0x20002
        try:
            platform_mod._x_error_callbacks[dpy_a] = lambda d, e: hits_a.append((d, e))
            platform_mod._x_error_callbacks[dpy_b] = lambda d, e: hits_b.append((d, e))

            platform_mod._dispatch_x_error(dpy_a, 42)
            platform_mod._dispatch_x_error(dpy_b, 99)
            platform_mod._dispatch_x_error(0x30003, 7)

            self.assertEqual(hits_a, [(dpy_a, 42)])
            self.assertEqual(hits_b, [(dpy_b, 99)])
        finally:
            platform_mod.unregister_x_error_handler(dpy_a)
            platform_mod.unregister_x_error_handler(dpy_b)


if __name__ == "__main__":
    unittest.main()
