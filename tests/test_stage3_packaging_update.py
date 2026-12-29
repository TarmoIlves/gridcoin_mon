"""Unit tests for Stage 3-2: App update checker, version sync & packaging hygiene."""

import os
import re
import unittest

from core import update_check
from core.version import APP_VERSION

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestUpdateCheckerAndPackaging(unittest.TestCase):
    def test_version_matches_pyproject_toml(self):
        pp = os.path.join(ROOT_DIR, "pyproject.toml")
        self.assertTrue(os.path.isfile(pp))
        with open(pp, "r", encoding="utf-8") as fh:
            txt = fh.read()
        m = re.search(r'^version\s*=\s*"([^"]+)"', txt, re.MULTILINE)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), APP_VERSION)

    def test_semver_ordering_dev_vs_stable(self):
        self.assertTrue(update_check.is_newer_version("1.0.0", "0.9.1"))
        self.assertTrue(update_check.is_newer_version("1.1.0", "1.0.2"))
        self.assertFalse(update_check.is_newer_version("1.0.0", "1.0.0"))
        self.assertFalse(update_check.is_newer_version("1.0.0", "1.0.1"))
        # Prerelease tags should not be returned as stable latest
        self.assertIsNone(update_check.parse_version("v0.9.1-dev", allow_prerelease=False))
        self.assertEqual(update_check.parse_version("v0.9.1-dev", allow_prerelease=True), (0, 9, 1))

    def test_update_check_cache_and_dismiss(self):
        cfg = {"check_updates": True}
        called = {"n": 0}

        def _fake_fetch():
            called["n"] += 1
            return {"version": "1.0.0", "tag": "v1.0.0", "url": "https://example.invalid/v1.0.0", "name": "v1.0.0", "notes": ""}, None

        res1 = update_check.check_for_update(cfg, current_version="0.9.1", now=10000.0, fetcher=_fake_fetch)
        self.assertEqual(res1["status"], "update_available")
        self.assertTrue(res1["update_available"])
        self.assertEqual(called["n"], 1)
        cfg.update(res1["cache_patch"])

        # Cached within 24h -> no network refetch
        res2 = update_check.check_for_update(cfg, current_version="0.9.1", now=10500.0, fetcher=_fake_fetch)
        self.assertTrue(res2["from_cache"])
        self.assertEqual(called["n"], 1)

        # Dismiss suppresses automatic banner
        update_check.dismiss_update(cfg, "1.0.0")
        res3 = update_check.check_for_update(cfg, current_version="0.9.1", now=10600.0, fetcher=_fake_fetch)
        self.assertEqual(res3["status"], "dismissed")
        self.assertFalse(res3["update_available"])

    def test_executable_scripts_and_packaging_files_present(self):
        for rel in (
            "gridcoin_watch.py",
            "gridcoin_gtk.py",
            "core/ssh_askpass.py",
            "install.sh",
            "packaging/debian/build_deb.sh",
        ):
            p = os.path.join(ROOT_DIR, rel)
            self.assertTrue(os.path.isfile(p), f"Missing {rel}")
            if os.name == "posix":
                self.assertTrue(os.access(p, os.X_OK), f"Missing +x on {rel}")

        for rel in (
            "LICENSE",
            "README.md",
            "packaging/windows/gridcoin_gtk.spec",
            "packaging/windows/gridcoin_mon.iss",
            ".github/workflows/ci.yml",
            ".github/workflows/build-deb.yml",
            ".github/workflows/build-windows.yml",
        ):
            self.assertTrue(os.path.isfile(os.path.join(ROOT_DIR, rel)), f"Missing {rel}")


if __name__ == "__main__":
    unittest.main()
