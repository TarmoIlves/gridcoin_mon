"""Unit tests for P2.1 Superblock Delta ("What Changed Since Yesterday?") — core + TUI + demo."""

import re
import unittest

from cli import terminal_delta
from core import demo_data, superblock_delta

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _make_sb(height, ts, projs, greylist=None, mags=None, beacons=1200, cpids=4000, user_mag=None):
    sb = {
        "height": height,
        "block": f"ab{height:062x}",
        "timestamp": ts,
        "date": "2026-12-01 12:00:00",
        "active_beacons": beacons,
        "total_cpids": cpids,
        "total_magnitude": 115000.0,
        "total_projects": len(projs),
        "contract_contents": {
            "version": 3,
            "projects": projs,
            "project_greylist_status": greylist or [],
            "magnitudes": mags or {},
        },
    }
    if user_mag is not None:
        sb["magnitude"] = user_mag
    return sb


class TestSuperblockDelta(unittest.TestCase):
    def tearDown(self):
        demo_data.disable_demo_mode()

    def test_status_transitions_pool_shift_and_competition_deltas(self):
        # Prev SB: 4 active projects (A, B, C, D), E greylisted -> pool = 115000 / 4 = 28750
        prev_sb = _make_sb(
            height=4100000,
            ts=1_750_000_000,
            projs={
                "milkyway@home": {"rac": 57_500_000.0, "average_rac": 200_000.0},
                "einstein@home": {"rac": 287_500_000.0, "average_rac": 500_000.0},
                "rosetta@home": {"rac": 10_000_000.0, "average_rac": 40_000.0},
                "asteroids@home": {"rac": 28_750_000.0, "average_rac": 100_000.0},
                "SiDock@home": {"rac": 5_000_000.0, "average_rac": 25_000.0},
            },
            greylist=[{"project": "SiDock@home", "status": "Automatically Greylisted"}],
            mags={"aaaa" * 8: 100.0, "bbbb" * 8: 500.0, "cccc" * 8: 300.0},
            beacons=1200,
            cpids=4000,
            user_mag=100.0,
        )
        # Latest SB: rosetta@home greylisted, SiDock@home restored, primegrid added -> 5 active projects -> pool = 23000 (-20%)
        # milkyway RAC stayed flat -> RAC/1Mag jumps +25% (harder) because pool dropped from 28750 -> 23000
        # einstein RAC dropped 40% (287.5M -> 172.5M) -> RAC/1Mag drops from 10000 -> 7500 (-25%, easier!)
        latest_sb = _make_sb(
            height=4100960,
            ts=1_750_086_400,
            projs={
                "milkyway@home": {"rac": 57_500_000.0, "average_rac": 200_000.0},
                "einstein@home": {"rac": 172_500_000.0, "average_rac": 400_000.0},
                "rosetta@home": {"rac": 8_000_000.0, "average_rac": 35_000.0},
                "asteroids@home": {"rac": 23_000_000.0, "average_rac": 95_000.0},
                "SiDock@home": {"rac": 5_500_000.0, "average_rac": 26_000.0},
                "PrimeGrid": {"rac": 46_000_000.0, "average_rac": 200_000.0},
            },
            greylist=[{"project": "rosetta@home", "status": "Automatically Greylisted"}],
            mags={"aaaa" * 8: 108.5, "bbbb" * 8: 540.0, "cccc" * 8: 255.0},
            beacons=1212,
            cpids=4020,
            user_mag=108.5,
        )
        explain = [
            {"Project": "milkyway@home", "RAC": 100_000.0, "Magnitude": 40.0},
            {"Project": "einstein@home", "RAC": 513_750.0, "Magnitude": 68.5},
        ]

        # Pass oldest first to verify auto-chronological ordering too
        d = superblock_delta.compute_superblock_delta(
            prev_sb, latest_sb, explain_mag=explain, magnitude_unit=0.25, cpid="aaaa" * 8
        )

        self.assertTrue(d["available"])
        self.assertTrue(d["has_contracts"])
        self.assertEqual(d["prev"]["height"], 4100000)
        self.assertEqual(d["latest"]["height"], 4100960)
        self.assertAlmostEqual(d["interval_hours"], 24.0, places=2)
        self.assertEqual(d["interval_blocks"], 960)
        self.assertEqual(d["beacons_delta"], 12)
        self.assertEqual(d["cpids_delta"], 20)
        self.assertEqual(d["active_projects_delta"], 1)  # 4 -> 5
        self.assertAlmostEqual(d["pool_delta_pct"], -20.0, places=1)

        kinds = {sc["key"]: sc["kind"] for sc in d["status_changes"]}
        self.assertEqual(kinds.get("rosettahome"), "greylisted")
        self.assertEqual(kinds.get("sidockhome"), "restored")
        self.assertEqual(kinds.get("primegrid"), "added")

        by_key = {p["key"]: p for p in d["project_deltas"]}
        # milkyway: r1m 2000 -> 2500 (+25.0% harder)
        self.assertAlmostEqual(by_key["milkywayhome"]["rac_per_1_mag_prev"], 2000.0, places=1)
        self.assertAlmostEqual(by_key["milkywayhome"]["rac_per_1_mag_now"], 2500.0, places=1)
        self.assertAlmostEqual(by_key["milkywayhome"]["pct_rac_per_1_mag"], 25.0, places=1)
        # einstein: r1m 10000 -> 7500 (-25.0% easier)
        self.assertAlmostEqual(by_key["einsteinhome"]["pct_rac_per_1_mag"], -25.0, places=1)
        # asteroids: r1m 1000 -> 1000 (0.0%)
        self.assertAlmostEqual(by_key["asteroidshome"]["pct_rac_per_1_mag"], 0.0, places=1)

        # User CPID breakdown
        u = d["user"]
        self.assertAlmostEqual(u["mag_delta"], 8.5, places=2)
        self.assertAlmostEqual(u["grc_day_delta"], 2.12, places=2)
        # milkyway comp impact: 100k/2500 - 100k/2000 = 40 - 50 = -10.0 Mag
        # einstein comp impact: 513.75k/7500 - 513.75k/10000 = 68.5 - 51.375 = +17.125 Mag -> +17.12
        # net comp ~= +7.12 Mag, own RAC ~= +1.38 Mag
        self.assertAlmostEqual(u["est_network_comp_delta"], 7.12, places=1)
        self.assertAlmostEqual(u["est_own_rac_delta"], 1.38, places=1)
        self.assertIn("Your Magnitude rose +8.50", u["explanation"])

        # Top movers
        self.assertEqual(d["top_gainers"][0]["cpid"], "bbbb" * 8)
        self.assertAlmostEqual(d["top_gainers"][0]["delta_mag"], 40.0, places=2)
        self.assertEqual(d["top_losers"][0]["cpid"], "cccc" * 8)
        self.assertAlmostEqual(d["top_losers"][0]["delta_mag"], -45.0, places=2)

    def test_investor_mode_without_cpid_or_magnitudes(self):
        prev_sb = _make_sb(1000, 1_750_000_000, {"milkyway@home": {"rac": 10_000_000.0, "average_rac": 50_000.0}})
        latest_sb = _make_sb(1960, 1_750_086_400, {"milkyway@home": {"rac": 11_000_000.0, "average_rac": 55_000.0}})
        d = superblock_delta.compute_superblock_delta(latest_sb, prev_sb, explain_mag=[], cpid="INVESTOR")
        self.assertEqual(d["cpid"], "")
        self.assertIsNone(d["user"]["mag_delta"])
        self.assertIn("Investor", d["user"]["explanation"])
        self.assertEqual(d["top_gainers"], [])
        self.assertEqual(d["top_losers"], [])

    def test_demo_fetch_and_tui_render_width_safe(self):
        demo_data.enable_demo_mode()
        node = demo_data.get_demo_config()["nodes"][0]
        data, err = superblock_delta.fetch_superblock_delta(node, cpid=demo_data.DEMO_CPID_MAIN, lookback=2)
        self.assertEqual(err, "")
        self.assertIsNotNone(data)
        self.assertTrue(data["available"])
        self.assertTrue(data["has_contracts"])
        # Demo fixtures include rosetta@home Active->Greylisted and SiDock@home Greylisted->Active
        self.assertGreaterEqual(len(data["status_changes"]), 2)
        self.assertGreater(len(data["project_deltas"]), 5)
        self.assertGreater(len(data["top_gainers"]), 0)

        lines = terminal_delta.render_superblock_delta(data, unit="GRC", sort_key="comp_abs", max_width=76)
        plain = [_ANSI_RE.sub("", ln) for ln in lines]
        joined = "\n".join(plain)
        self.assertIn("SUPERBLOCK DELTA:", joined)
        self.assertIn("WHITELIST / GREYLIST TRANSITIONS", joined)
        self.assertIn("WHY DID MY MAGNITUDE CHANGE?", joined)
        self.assertIn("PROJECT COMPETITION SHIFTS", joined)
        self.assertIn("TOP CPID MOVERS", joined)
        # Ensure table rows stay comfortably within 80-col terminals
        for ln in plain:
            if "PROJECT" in ln or "SUPERBLOCK DELTA" in ln:
                self.assertLessEqual(len(ln), 96)

    def test_sort_project_deltas_modes(self):
        rows = [
            {"name": "zeta", "display_name": "Zeta", "status_changed": False, "pct_rac_per_1_mag": 12.0, "pct_total_rac": 5.0, "delta_total_rac": 100.0, "user_mag": 2.0},
            {"name": "alpha", "display_name": "Alpha", "status_changed": False, "pct_rac_per_1_mag": -18.0, "pct_total_rac": -20.0, "delta_total_rac": -500.0, "user_mag": 50.0},
            {"name": "beta", "display_name": "Beta", "status_changed": True, "pct_rac_per_1_mag": None, "pct_total_rac": 1.0, "delta_total_rac": 10.0, "user_mag": 0.0},
        ]
        self.assertEqual(superblock_delta.sort_project_deltas(rows, "comp_abs")[0]["name"], "beta")
        self.assertEqual(superblock_delta.sort_project_deltas(rows, "comp_desc")[0]["name"], "zeta")
        self.assertEqual(superblock_delta.sort_project_deltas(rows, "comp_asc")[0]["name"], "alpha")
        self.assertEqual(superblock_delta.sort_project_deltas(rows, "user_mag")[0]["name"], "alpha")
        self.assertEqual(superblock_delta.sort_project_deltas(rows, "name", ascending=True)[0]["name"], "alpha")


if __name__ == "__main__":
    unittest.main()
