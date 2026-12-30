"""Unit tests for core.block_explorer (Arbitrary Block Lookup & Superblock Analysis)."""

import unittest
from unittest.mock import patch

from cli.terminal_box import MIN_BOX_WIDTH, visible_len
from cli.terminal_views import build_dashboard
from core import block_explorer, demo_data, gridcoin_rpc


class TestBlockExplorer(unittest.TestCase):
    def tearDown(self):
        demo_data.disable_demo_mode()

    def test_parse_block_query_variants(self):
        self.assertEqual(block_explorer.parse_block_query("3400000"), ("height", 3400000, ""))
        self.assertEqual(block_explorer.parse_block_query("#3,400,000"), ("height", 3400000, ""))
        self.assertEqual(block_explorer.parse_block_query("0"), ("height", 0, ""))
        self.assertEqual(block_explorer.parse_block_query("latest"), ("latest", None, ""))
        self.assertEqual(block_explorer.parse_block_query("TIP"), ("latest", None, ""))
        self.assertEqual(block_explorer.parse_block_query("superblock"), ("superblock", None, ""))
        self.assertEqual(block_explorer.parse_block_query("SB"), ("superblock", None, ""))

        h64 = "AB" * 32
        self.assertEqual(block_explorer.parse_block_query(h64), ("hash", h64.lower(), ""))

        k, v, err = block_explorer.parse_block_query("")
        self.assertIsNone(k)
        self.assertTrue(err)

        k2, v2, err2 = block_explorer.parse_block_query("not-a-block")
        self.assertIsNone(k2)
        self.assertTrue(err2)

    def test_lookup_block_demo_height_hash_latest_superblock(self):
        demo_data.enable_demo_mode()
        cfg = demo_data.get_demo_config()
        main_node = cfg["nodes"][0]

        # Arbitrary historical height
        blk, err = block_explorer.lookup_block(main_node, "123456")
        self.assertEqual(err, "")
        self.assertEqual(blk["height"], 123456)
        self.assertTrue(blk["prev_hash"])
        self.assertTrue(blk["next_hash"])
        self.assertGreaterEqual(len(blk["txids"]), 2)

        # Lookup by 64-char hash
        blk2, err2 = block_explorer.lookup_block(main_node, blk["hash"])
        self.assertEqual(err2, "")
        self.assertEqual(blk2["height"], 123456)

        # Latest tip
        tip_blk, err3 = block_explorer.lookup_block(main_node, "latest")
        self.assertEqual(err3, "")
        self.assertEqual(tip_blk["next_hash"], "")
        self.assertGreater(tip_blk["height"], 3_000_000)

        # Superblock keyword
        sb_blk, err4 = block_explorer.lookup_block(main_node, "superblock")
        self.assertEqual(err4, "")
        self.assertTrue(sb_blk["is_superblock"])
        self.assertEqual(sb_blk["type"], "Superblock")
        self.assertTrue(sb_blk["quorum_hash"])

        pairs = block_explorer.build_block_summary_pairs(sb_blk, is_testnet=False)
        keys = [k for k, _v in pairs]
        self.assertIn("Superblock Quorum Hash", keys)
        self.assertIn("Next Block Hash", keys)
        self.assertIn("Merkle Root", keys)

    def test_lookup_block_fallback_from_getblockbynumber(self):
        fake_blk = {
            "height": 42,
            "hash": "aa" * 32,
            "previousblockhash": "99" * 32,
            "nextblockhash": "bb" * 32,
            "time": 1700000000,
            "confirmations": 100,
            "difficulty": 1.25,
            "mint": 10.0,
            "tx": ["11" * 32],
            "flags": "proof-of-stake",
        }

        def _fake_rpc(_cfg, method, params=None, timeout=10.0):
            if method == "getblockbynumber":
                raise RuntimeError("Method not found")
            if method == "getblockhash":
                return "aa" * 32
            if method == "getblock":
                return fake_blk
            raise AssertionError(f"Unexpected RPC {method}")

        with patch.object(gridcoin_rpc, "rpc_call", side_effect=_fake_rpc):
            blk, err = block_explorer.lookup_block({"host": "127.0.0.1"}, "42")
        self.assertEqual(err, "")
        self.assertEqual(blk["height"], 42)
        self.assertEqual(blk["next_hash"], "bb" * 32)
        self.assertEqual(blk["txids"], ["11" * 32])

    def test_analyze_superblocks_intervals_deltas_and_convergence(self):
        sbs = [
            {
                "height": "3642240",
                "block": "aa" * 32,
                "date": "2026-12-30 06:00:00",
                "wallet_version": "5.5.0.0",
                "total_cpids": 4120,
                "active_beacons": 1250,
                "total_magnitude": 115000.0,
                "average_magnitude": 92.0,
                "total_projects": 14,
                "magnitude": 145.5,
            },
            {
                "height": "3641280",
                "block": "bb" * 32,
                "date": "2026-12-29 06:00:00",
                "wallet_version": "5.5.0.0",
                "total_cpids": 4110,
                "active_beacons": 1240,
                "total_magnitude": 114500.0,
                "average_magnitude": 92.3,
                "total_projects": 14,
                "magnitude": 142.0,
            },
            {
                "height": "3640320",
                "block": "cc" * 32,
                "date": "2026-12-28 00:00:00",  # 30h gap -> late!
                "wallet_version": "5.5.0.0",
                "total_cpids": 4100,
                "active_beacons": 1235,
                "total_magnitude": 114000.0,
                "average_magnitude": 92.3,
                "total_projects": 13,
                "magnitude": 140.0,
            },
        ]
        sb_age = {
            "Superblock Block Number": 3642240,
            "Pending Superblock Height": 3643200,
            "Superblock Age": 30 * 3600,  # > 28h -> overdue
            "Superblock Timestamp": "2026-12-30 06:00:00",
        }
        conv_raw = {
            "superblock_well_formed": True,
            "convergence_timestamp": 1798625679,
            "convergence_datetime": "12/30/26 10:14:39 UTC",
            "excluded_projects": ["denis@home"],
            "greylisted_projects": [
                {"project_name": "TN-Grid", "status": "Automatically Greylisted"},
                {"project_name": "rosetta@home", "status": "Automatically Greylisted"},
            ],
            "included_scrapers": [
                "RxKVQ1SGpgyUfMv1zdygmiLi24mxG34k6f",
                "S2wGoFavFzTnpaxn6XqLmJDE9FppHiMrCn",
                "SA48uv72G9nWcdUG4cnd6EsuqKsyfW6EEN",
            ],
            "excluded_scrapers": ["SBadScraper00000000000000000000000"],
            "scrapers_not_publishing": [],
            "converged_projects": ["MilkyWay@home", "Einstein@Home", "TN-Grid", "rosetta@home"],
        }
        cavg = {
            "MilkyWay@home": {"avg_rac": 150000.0, "total_rac": 50000000.0, "cpid_count": 333},
            "Einstein@Home": {"avg_rac": 200000.0, "total_rac": 80000000.0, "cpid_count": 400},
        }
        emag = [
            {"project": "MilkyWay@home", "rac": 180000.0, "magnitude": 90.0},
            {"project": "Einstein@Home", "rac": 120000.0, "magnitude": 55.5},
        ]
        pmap = {
            "MilkyWay@home": {"status": "Active"},
            "Einstein@Home": {"status": "Active"},
            "GreylistProj": {"status": "Greylisted"},
        }

        manifests_raw = {
            "m1": {
                "scraper (manifest) address": "RxKVQ1SGpgyUfMv1zdygmiLi24mxG34k6f",
                "manifest datetime": "2026-12-30 10:10:22 UTC",
                "manifest content hash": "77a7f8de70112799713f717d70083fc2",
            },
            "m2": {
                "scraper (manifest) address": "RxKVQ1SGpgyUfMv1zdygmiLi24mxG34k6f",
                "manifest datetime": "2026-12-29 10:10:22 UTC",
                "manifest content hash": "00000000000000000000000000000000",
            },
        }
        res = block_explorer.analyze_superblocks(
            sbs,
            superblock_age=sb_age,
            convergence_raw=conv_raw,
            contract_avg=cavg,
            explain_mag=emag,
            projects_map=pmap,
            cpid="deadbeef",
            manifests_raw=manifests_raw,
        )
        self.assertTrue(res["is_overdue"])
        self.assertIn("OVERDUE", res["health_status"])
        self.assertEqual(res["late_count"], 1)
        self.assertAlmostEqual(res["avg_interval_hours"], 27.0, places=2)
        self.assertEqual(res["beacon_window_delta"], 15)
        self.assertAlmostEqual(res["user_mag_window_delta"], 5.5, places=2)

        diff = res["diff"]
        self.assertEqual(diff["beacons_delta"], 10)
        self.assertEqual(diff["cpids_delta"], 10)
        self.assertAlmostEqual(diff["user_mag_delta"], 3.5, places=2)
        self.assertEqual(diff["interval_blocks"], 960)

        self.assertTrue(res["convergence"]["available"])
        self.assertTrue(res["convergence"]["converged"])
        self.assertEqual(res["convergence"]["converged_scrapers"], 3)
        self.assertEqual(res["convergence"]["active_scrapers"], 4)
        self.assertEqual(res["convergence"]["excluded_scrapers_count"], 1)
        self.assertEqual(len(res["convergence"]["scrapers"]), 4)
        self.assertEqual(res["convergence"]["excluded_projects"], ["denis@home"])
        self.assertEqual(len(res["convergence"]["greylisted_projects"]), 2)
        self.assertEqual(res["convergence"]["convergence_datetime"], "12/30/26 10:14:39 UTC")
        self.assertEqual(res["convergence"]["manifests_count"], 2)
        self.assertEqual(res["convergence"]["scrapers"][0]["last_seen"], "2026-12-30 10:10:22 UTC")
        self.assertEqual(res["convergence"]["scrapers"][0]["hash"], "77a7f8de70112799")

        # Projects sorted by user magnitude desc & enriched with Excluded / Auto-Greylisted
        self.assertEqual(res["projects"][0]["name"], "MilkyWay@home")
        self.assertAlmostEqual(res["projects"][0]["user_share_pct"], 90.0 / 145.5 * 100.0, places=1)
        by_name = {p["name"]: p["status"] for p in res["projects"]}
        self.assertEqual(by_name["denis@home"], "Excluded")
        self.assertEqual(by_name["TN-Grid"], "Auto-Greylisted")

    def test_fetch_superblock_analysis_demo_and_tui_width(self):
        demo_data.enable_demo_mode()
        cfg = demo_data.get_demo_config()
        main_node = cfg["nodes"][0]

        data, err = block_explorer.fetch_superblock_analysis(main_node, lookback=14)
        self.assertEqual(err, "")
        self.assertEqual(data["count"], 14)
        self.assertTrue(data["convergence"]["converged"])
        self.assertGreaterEqual(len(data["projects"]), 6)
        self.assertEqual(data["late_count"], 1)  # Demo injects 1 late SB for realistic display

        # Verify TUI blocks & research tabs never exceed MIN_BOX_WIDTH (76 cols)
        snap = gridcoin_rpc.poll_node_snapshot(main_node, active_tab="blocks")
        for tab_i in (0, 3):
            frame = build_dashboard(cfg, 0, tab_i, 0, snap, term_width=MIN_BOX_WIDTH, term_height=28)
            for line in frame.splitlines():
                self.assertLessEqual(visible_len(line), MIN_BOX_WIDTH)

    def test_universal_lookup_cpid_date_txid_and_decoded_contracts(self):
        demo_data.enable_demo_mode()
        cfg = demo_data.get_demo_config()
        main_node = cfg["nodes"][0]

        # 1. Query parsing: CPID & ISO Dates
        k_cpid, v_cpid, e_cpid = block_explorer.parse_block_query(demo_data.DEMO_CPID_MAIN)
        self.assertEqual((k_cpid, v_cpid, e_cpid), ("cpid", demo_data.DEMO_CPID_MAIN, ""))
        k_dt, v_dt, e_dt = block_explorer.parse_block_query("2026-12-25 12:30")
        self.assertEqual(k_dt, "date")
        self.assertEqual(e_dt, "")
        self.assertGreater(v_dt, 1_700_000_000)

        # 2. CPID Inspector
        rtype, cpid_data, err = block_explorer.universal_lookup(main_node, demo_data.DEMO_CPID_MAIN)
        self.assertEqual(err, "")
        self.assertEqual(rtype, "cpid")
        self.assertEqual(cpid_data["beacon"]["status"], "active")
        self.assertGreater(cpid_data["magnitude"], 0.0)
        self.assertGreater(cpid_data["est_daily_grc"], 0.0)
        self.assertGreaterEqual(len(cpid_data["projects"]), 3)
        self.assertEqual(len(cpid_data["history"]), 30)

        # 3. Binary search by UTC date (yesterday)
        tip_blk, _ = block_explorer.lookup_block(main_node, "latest")
        target_ts = int(tip_blk["time"]) - 86400
        import datetime
        dt_str = datetime.datetime.fromtimestamp(target_ts, tz=datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        rtype_d, dt_blk, err_d = block_explorer.universal_lookup(main_node, dt_str)
        self.assertEqual(err_d, "")
        self.assertEqual(rtype_d, "block")
        self.assertLessEqual(abs(int(dt_blk["time"]) - target_ts), 180)

        # 4. Decode block transactions & Gridcoin contracts (`getblock ..., true`)
        sb_blk, _ = block_explorer.lookup_block(main_node, "superblock")
        txs, terr = block_explorer.fetch_block_transactions(main_node, sb_blk)
        self.assertEqual(terr, "")
        self.assertGreaterEqual(len(txs), 2)
        self.assertTrue(txs[0]["is_coinbase"])
        self.assertTrue(any(t["contracts"] and t["contracts"][0]["type"] == "superblock" for t in txs))

        # 5. Universal lookup auto-falls back from Block Hash -> TxID
        txid_sample = txs[1]["txid"]
        rtype_tx, tx_data, err_tx = block_explorer.universal_lookup(main_node, txid_sample)
        self.assertEqual(err_tx, "")
        self.assertEqual(rtype_tx, "tx")
        self.assertEqual(tx_data["txid"], txid_sample)
        self.assertEqual(tx_data["blockhash"], sb_blk["hash"])

        # 6. Adjacent Superblock navigation & Any-2 Superblock diff
        prev_sb, perr = block_explorer.find_adjacent_superblock(main_node, sb_blk["height"], direction=-1)
        self.assertEqual(perr, "")
        self.assertEqual(prev_sb, sb_blk["height"] - 960)
        next_sb, nerr = block_explorer.find_adjacent_superblock(main_node, prev_sb, direction=1)
        self.assertEqual(nerr, "")
        self.assertEqual(next_sb, sb_blk["height"])

        sb_data, _ = block_explorer.fetch_superblock_analysis(main_node, lookback=14)
        diff = block_explorer.compare_superblock_rows(sb_data["history"][7], sb_data["history"][0])
        self.assertEqual(diff["latest_height"], sb_data["history"][0]["height"])
        self.assertEqual(diff["prev_height"], sb_data["history"][7]["height"])
        self.assertGreater(diff["interval_blocks"], 0)
        self.assertGreater(diff["interval_hours"], 100.0)

    def test_compute_linear_trend_directions_and_edge_cases(self):
        # Rising
        t_up = block_explorer.compute_linear_trend([100.0, 105.0, 110.0, 115.0], step_unit="SB", unit_label="mag")
        self.assertEqual(t_up["direction"], "rising")
        self.assertAlmostEqual(t_up["slope"], 5.0, places=3)
        self.assertEqual(len(t_up["trend_points"]), 4)
        self.assertIn("Rising", t_up["summary"])

        # Falling
        t_dn = block_explorer.compute_linear_trend([120.0, 110.0, 100.0, 90.0], step_unit="SB", unit_label="mag")
        self.assertEqual(t_dn["direction"], "falling")
        self.assertAlmostEqual(t_dn["slope"], -10.0, places=3)

        # Flat / stable
        t_fl = block_explorer.compute_linear_trend([100.0, 100.1, 99.9, 100.0], step_unit="SB", unit_label="mag")
        self.assertEqual(t_fl["direction"], "flat")

        # Empty & single point
        self.assertEqual(block_explorer.compute_linear_trend([])["count"], 0)
        self.assertEqual(block_explorer.compute_linear_trend([42.0])["count"], 1)


if __name__ == "__main__":
    unittest.main()
