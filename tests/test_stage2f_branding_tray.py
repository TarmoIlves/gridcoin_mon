"""Unit tests for Stage 2F-1: Variant A Purple Hexagon Branding, Tray Status & TUI Header."""

import os
import unittest

from cli import terminal_box, terminal_views
from core import config_manager

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestVariantABrandingAndTuiHeader(unittest.TestCase):
    def test_svg_and_windows_ico_assets_exist_and_valid(self):
        svg_dir = os.path.join(ROOT_DIR, "gui", "icons", "hicolor", "scalable", "apps")
        for fname in (
            "gridcoin-mon.svg",
            "gridcoin-mon-green.svg",
            "gridcoin-mon-yellow.svg",
            "gridcoin-mon-red.svg",
        ):
            p = os.path.join(svg_dir, fname)
            self.assertTrue(os.path.isfile(p), f"Missing SVG asset: {p}")
            with open(p, "r", encoding="utf-8") as fh:
                txt = fh.read()
            self.assertIn("<svg", txt)
            self.assertIn("viewBox=\"0 0 64 64\"", txt)

        for rel in (
            os.path.join("packaging", "windows", "gridcoin-mon.ico"),
            os.path.join("gui", "icons", "gridcoin-mon.ico"),
            os.path.join("gui", "icons", "gridcoin-mon-green.ico"),
            os.path.join("gui", "icons", "gridcoin-mon-yellow.ico"),
            os.path.join("gui", "icons", "gridcoin-mon-red.ico"),
        ):
            p = os.path.join(ROOT_DIR, rel)
            self.assertTrue(os.path.isfile(p), f"Missing ICO asset: {p}")
            with open(p, "rb") as fh:
                hdr = fh.read(6)
            # Standard ICO header: reserved=0, type=1, count>=4
            self.assertEqual(hdr[:4], b"\x00\x00\x01\x00")
            self.assertGreaterEqual(int.from_bytes(hdr[4:6], "little"), 4)

    def test_tui_hexagon_header_fits_strict_box_bounds(self):
        cfg = config_manager.DEFAULT_CONFIG
        snap = {
            "online": True,
            "summary": {
                "chain": "main",
                "blocks": 3500000,
                "connections": 10,
                "staking": True,
                "syncing": False,
                "total": 1234.56,
                "balance": 1234.56,
                "stake": 0.0,
                "unconfirmed": 0.0,
                "immature": 0.0,
                "pending_reward": 12.34,
                "subversion": "/Halford:5.5.0.0/",
                "uptime_str": "2d 4h",
            },
            "blocks": [],
            "transactions": [],
            "peers": [],
            "research": {},
            "polls": [],
            "log_entries": [],
        }
        for w, h in ((76, 20), (80, 24), (120, 32)):
            frame = terminal_views.build_dashboard(cfg, 0, 0, 0, snap, term_width=w, term_height=h)
            plain = terminal_box.strip_ansi(frame)
            self.assertIn("⬢ GRIDCOIN MONITOR", plain)
            for ln in frame.splitlines():
                self.assertLessEqual(terminal_box.visible_len(ln), w)

    def test_tray_status_dot_logic_and_pixmap(self):
        try:
            from gui import gtk_tray
        except Exception:
            self.skipTest("GTK/Gio not available in headless environment")
        self.assertEqual(gtk_tray.compute_tray_status(False, {}), "red")
        self.assertEqual(
            gtk_tray.compute_tray_status(True, {"staking": True, "syncing": False}, {"status": "mandatory_update"}),
            "red",
        )
        self.assertEqual(gtk_tray.compute_tray_status(True, {"staking": True, "syncing": False}), "green")
        self.assertEqual(gtk_tray.compute_tray_status(True, {"staking": True, "syncing": True}), "yellow")
        self.assertEqual(gtk_tray.compute_tray_status(True, {"staking": False, "syncing": False}), "yellow")

        pix = gtk_tray.render_hexagon_pixmap(32, status="green")
        self.assertEqual(len(pix), 1)
        self.assertEqual(pix[0][0], 32)
        self.assertEqual(pix[0][1], 32)
        self.assertEqual(len(pix[0][2]), 32 * 32 * 4)


if __name__ == "__main__":
    unittest.main()
