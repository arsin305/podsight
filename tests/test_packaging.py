"""Unit tests for Milestone 4 Phase 4.3: native packaging, metainfo, and AppImage."""
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from podsight_pkg import __version__


_REPO_ROOT = Path(__file__).resolve().parent.parent


class MetadataValidationTests(unittest.TestCase):
    def test_metainfo_xml_structure_and_no_em_dashes(self):
        path = _REPO_ROOT / "assets" / "podsight.metainfo.xml"
        text = path.read_text(encoding="utf-8")
        self.assertNotIn("\u2014", text)

        root = ET.fromstring(text)
        self.assertEqual(root.tag, "component")
        self.assertEqual(root.attrib.get("type"), "desktop-application")
        self.assertEqual(root.findtext("id"), "io.github.arsin305.podsight")
        self.assertEqual(root.findtext("project_license"), "MIT")
        launchable = root.find("launchable")
        self.assertIsNotNone(launchable)
        self.assertEqual(launchable.text, "podsight.desktop")

    def test_packaging_versions_and_metainfo_release_match_package_version(self):
        spec = (_REPO_ROOT / "packaging" / "rpm" / "podsight.spec").read_text(encoding="utf-8")
        self.assertIn(f"pkg_version {__version__}", spec)

        pkgbuild = (_REPO_ROOT / "packaging" / "arch" / "PKGBUILD").read_text(encoding="utf-8")
        self.assertIn(f"pkgver={__version__}", pkgbuild)

        meta = ET.fromstring(
            (_REPO_ROOT / "assets" / "podsight.metainfo.xml").read_text(encoding="utf-8")
        )
        releases = meta.findall("./releases/release")
        self.assertTrue(releases, "Expected at least one <release> entry")
        self.assertEqual(releases[0].attrib.get("version"), __version__)

        app_src = (_REPO_ROOT / "podsight_pkg" / "app.py").read_text(encoding="utf-8")
        self.assertIn("v{__version__}", app_src)

    def test_appstreamcli_validates_metainfo(self):
        if not shutil.which("appstreamcli"):
            self.skipTest("appstreamcli not installed")
        res = subprocess.run(
            ["appstreamcli", "validate", "--no-net", str(_REPO_ROOT / "assets" / "podsight.metainfo.xml")],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_desktop_entry_validates_after_launcher_substitution(self):
        if not shutil.which("desktop-file-validate"):
            self.skipTest("desktop-file-validate not installed")
        src = (_REPO_ROOT / "assets" / "podsight.desktop").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            desktop = Path(tmp) / "podsight.desktop"
            desktop.write_text(src.replace("@LAUNCHER@", "/usr/bin/podsight"), encoding="utf-8")
            res = subprocess.run(
                ["desktop-file-validate", str(desktop)],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


class PackagingDefinitionsTests(unittest.TestCase):
    def test_packaging_shell_scripts_and_pkgbuild_pass_bash_syntax(self):
        scripts = [
            "packaging/podsight-launcher.sh",
            "packaging/deb/build-deb.sh",
            "packaging/rpm/build-rpm.sh",
            "packaging/arch/PKGBUILD",
            "packaging/appimage/AppRun",
            "packaging/appimage/build-appimage.sh",
        ]
        for rel in scripts:
            path = _REPO_ROOT / rel
            self.assertTrue(path.exists(), f"Missing {rel}")
            res = subprocess.run(
                ["bash", "-n", str(path)],
                capture_output=True, text=True, timeout=5,
            )
            self.assertEqual(res.returncode, 0, f"{rel}: {res.stderr}")

    def test_rpm_spec_and_pkgbuild_declare_expected_dependencies(self):
        spec = (_REPO_ROOT / "packaging" / "rpm" / "podsight.spec").read_text(encoding="utf-8")
        for req in ("python3 >= 3.8", "python3-gobject", "gtk3", "libwnck3"):
            self.assertIn(req, spec)
        for rec in ("wmctrl", "xdotool", "libayatana-appindicator-gtk3", "gtk-layer-shell"):
            self.assertIn(rec, spec)
        self.assertNotIn("\u2014", spec)

        pkgbuild = (_REPO_ROOT / "packaging" / "arch" / "PKGBUILD").read_text(encoding="utf-8")
        for dep in ("'python'", "'python-gobject'", "'gtk3'", "'libwnck3'"):
            self.assertIn(dep, pkgbuild)
        for opt in ("wmctrl:", "xdotool:", "gtk-layer-shell:", "libayatana-appindicator:"):
            self.assertIn(opt, pkgbuild)
        self.assertNotIn("\u2014", pkgbuild)

    def test_deb_build_creates_valid_archive_without_pycache(self):
        if not shutil.which("dpkg-deb"):
            self.skipTest("dpkg-deb not installed")
        with tempfile.TemporaryDirectory() as tmp:
            res = subprocess.run(
                ["bash", str(_REPO_ROOT / "packaging" / "deb" / "build-deb.sh"), tmp],
                capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            deb_path = Path(tmp) / f"podsight_{__version__}_all.deb"
            self.assertTrue(deb_path.exists(), f"Expected {deb_path}")

            contents = subprocess.run(
                ["dpkg-deb", "--contents", str(deb_path)],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(contents.returncode, 0, contents.stderr)
            out = contents.stdout
            for expected in (
                "./usr/bin/podsight",
                "./usr/share/podsight/podsight.py",
                "./usr/share/podsight/podsight_pkg/app.py",
                "./usr/share/applications/podsight.desktop",
                "./usr/share/icons/hicolor/scalable/apps/podsight.svg",
                "./usr/share/metainfo/io.github.arsin305.podsight.metainfo.xml",
                "./usr/share/doc/podsight/copyright",
            ):
                self.assertIn(expected, out)
            self.assertNotIn("__pycache__", out)
            self.assertNotIn(".pyc", out)

            info = subprocess.run(
                ["dpkg-deb", "--info", str(deb_path)],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(info.returncode, 0, info.stderr)
            self.assertIn(f"Version: {__version__}", info.stdout)
            self.assertIn("gir1.2-gtk-3.0", info.stdout)
            self.assertIn("gir1.2-wnck-3.0", info.stdout)

    def test_appimage_dir_only_stages_valid_appdir_and_runs_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = subprocess.run(
                ["bash", str(_REPO_ROOT / "packaging" / "appimage" / "build-appimage.sh"), "--dir-only", tmp],
                capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            appdir = Path(tmp) / "PodSight.AppDir"
            for rel in (
                "AppRun",
                "podsight.desktop",
                "podsight.svg",
                ".DirIcon",
                "usr/share/podsight/podsight.py",
                "usr/share/metainfo/io.github.arsin305.podsight.metainfo.xml",
            ):
                self.assertTrue((appdir / rel).exists(), f"Missing {rel} in AppDir")

            ver = subprocess.run(
                [str(appdir / "AppRun"), "--version"],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(ver.returncode, 0, ver.stderr)
            self.assertEqual(ver.stdout.strip(), f"PodSight {__version__}")

            if shutil.which("desktop-file-validate"):
                dv = subprocess.run(
                    ["desktop-file-validate", str(appdir / "podsight.desktop")],
                    capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(dv.returncode, 0, dv.stdout + dv.stderr)


if __name__ == "__main__":
    unittest.main()
