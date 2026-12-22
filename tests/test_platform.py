"""Unit tests for distro install hints and X11 error handler routing."""
import unittest

from podsight_pkg import platform as platform_mod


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

    def test_install_hint_per_distro(self):
        self.assertIn("dnf install", platform_mod.install_hint("core", family="fedora"))
        self.assertIn("apt install", platform_mod.install_hint("core", family="debian"))
        self.assertIn("python-gobject", platform_mod.install_hint("core", family="arch"))
        self.assertIn("libayatana-appindicator", platform_mod.install_hint("tray", family="arch"))

    def test_install_hint_unknown_lists_all_three(self):
        hint = platform_mod.install_hint("tray", family="unknown")
        self.assertIn("Fedora:", hint)
        self.assertIn("Ubuntu/Debian:", hint)
        self.assertIn("Arch:", hint)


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
