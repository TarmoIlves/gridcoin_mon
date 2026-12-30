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

        # 2. CPID Inspector (must exclude summary "Total" row from explainmagnitude)
        rtype, cpid_data, err = block_explorer.universal_lookup(main_node, demo_data.DEMO_CPID_MAIN)
        self.assertEqual(err, "")
        self.assertEqual(rtype, "cpid")
        self.assertEqual(cpid_data["beacon"]["status"], "active")
        self.assertAlmostEqual(cpid_data["magnitude"], 142.5, places=1)
        self.assertFalse(any(p["project"].lower() == "total" for p in cpid_data["projects"]))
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

    def test_real_nested_currentcontractaverage_projects_calculator_and_leaderboard(self):
        # Exact real Gridcoin 5.4/5.5 nested `currentcontractaverage` schema
        user_cpid = "deadbeef00112233445566778899aabb"
        mags = {f"{i:032x}": float(1000 - i * 10) for i in range(1, 31)}
        mags[user_cpid] = 855.0  # should rank near top (above 850, below 860)

        contract_avg = {
            "contract": {
                "version": 3,
                "magnitudes": mags,
                "projects": {
                    "Amicable_Numbers": {
                        "average_rac": 250000.0,
                        "rac": 150_000_000.0,
                        "total_credit": 300_000_000_000.0,
                    },
                    "einstein@home": {
                        "average_rac": 500000.0,
                        "rac": 400_000_000.0,
                        "total_credit": 400_000_000_000.0,
                    },
                    "rosetta@home": {
                        "average_rac": 40000.0,
                        "rac": 10_000_000.0,
                        "total_credit": 50_000_000_000.0,
                    },
                },
                "beacons": [],
                "project_greylist_status": [
                    {"project": "rosetta@home", "status": "Automatically Greylisted"},
                ],
                "project_all_cpid_total_credits": [
                    {"project": "Amicable_Numbers", "all_cpid_total_credit": 1_000_000_000_000.0},
                    {"project": "einstein@home", "all_cpid_total_credit": 2_000_000_000_000.0},
                ],
            },
            "beacon_count": 1352,
            "avg_mag": 96.4,
            "beacon_participant_count": 31,
            "superblock_valid": True,
            "quorum_hash": "306bb0af8f4bd9e5217d6062837eac6bc3266926e4980f03039d775946197193",
            "size": 21433,
        }
        pmap = {
            "Amicable_Numbers": {
                "display_name": "Amicable Numbers",
                "display_url": "https://sech.me/boinc/Amicable/",
                "stats_url": "https://sech.me/boinc/Amicable/stats/",
                "gdpr_controls": False,
                "requires_external_adapter": False,
                "time": "2026-12-01 22:03:40 UTC",
                "status": "Active by Greylist Override",
            },
            "einstein@home": {
                "display_name": "einstein@home",
                "display_url": "https://einstein.phys.uwm.edu/",
                "stats_url": "https://einstein.phys.uwm.edu/stats/",
                "gdpr_controls": True,
                "requires_external_adapter": False,
                "time": "2026-05-31 22:01:09 UTC",
                "status": "Active by Greylist Override",
            },
        }
        emag = [{"project": "Amicable_Numbers", "rac": 1_500_000.0, "magnitude": 575.0}]

        res = block_explorer.analyze_superblocks(
            [],
            contract_avg=contract_avg,
            explain_mag=emag,
            projects_map=pmap,
            cpid=user_cpid,
            magnitude_unit=0.25,
        )

        # 2 active projects -> pool = 115000 / 2 = 57500 mag each; rosetta@home is Auto-Greylisted
        self.assertEqual(res["active_project_count"], 2)
        by_name = {p["name"]: p for p in res["projects"]}
        am = by_name["Amicable_Numbers"]
        self.assertEqual(am["display_name"], "Amicable Numbers")
        self.assertEqual(am["cpid_count"], 600)
        self.assertAlmostEqual(am["gridcoin_credit_share_pct"], 30.0, places=2)
        self.assertAlmostEqual(am["project_mag_pool"], 57500.0, places=1)
        self.assertAlmostEqual(am["rac_per_1_mag"], 150_000_000.0 / 57500.0, places=0)
        self.assertAlmostEqual(am["rac_per_1_grc_day"], (150_000_000.0 / 57500.0) / 0.25, places=0)
        self.assertAlmostEqual(am["user_rac_share_pct"], 1.0, places=3)
        self.assertEqual(am["gdpr_controls"], False)
        self.assertEqual(by_name["einstein@home"]["gdpr_controls"], True)
        self.assertFalse(by_name["rosetta@home"]["is_active"])
        self.assertEqual(by_name["rosetta@home"]["project_mag_pool"], 0.0)

        # What-If RAC Calculator (replacing user's 1.5M RAC with 1.5M RAC gives 1% of 57500 = 575 mag)
        est = block_explorer.estimate_project_rac_rewards(am, 1_500_000.0, magnitude_unit=0.25)
        self.assertAlmostEqual(est["est_mag"], 575.0, places=2)
        self.assertAlmostEqual(est["est_daily_grc"], 143.75, places=2)
        self.assertAlmostEqual(est["est_monthly_grc"], 4312.5, places=1)
        self.assertAlmostEqual(est["est_share_pct"], 1.0, places=3)

        # Inactive/greylisted project yields 0 in calculator
        est_g = block_explorer.estimate_project_rac_rewards(by_name["rosetta@home"], 500_000.0, magnitude_unit=0.25)
        self.assertEqual(est_g["est_mag"], 0.0)
        self.assertFalse(est_g["is_active"])

        # Network Leaderboard + User Rank + Raw JSON Summarization (no 31-entry raw dump)
        lb = res["leaderboard"]
        self.assertTrue(lb["available"])
        self.assertEqual(lb["total_participants"], 31)
        self.assertEqual(lb["user_rank"], 15)  # 990..860 = 14 CPIDs above 855.0
        self.assertEqual(lb["user_mag"], 855.0)
        self.assertTrue(any(item["is_user"] and item["rank"] == 15 for item in lb["top_cpids"]))

        raw_ca = res["raw"]["currentcontractaverage"]["contract"]
        self.assertNotIn("magnitudes", raw_ca)
        self.assertEqual(raw_ca["magnitudes_count"], 31)
        self.assertEqual(len(raw_ca["top_15_magnitudes"]), 15)

        # Demo mode live end-to-end check for fetch_project_detail + leaderboard
        demo_data.enable_demo_mode()
        cfg = demo_data.get_demo_config()
        main_node = cfg["nodes"][0]
        sb_demo, err = block_explorer.fetch_superblock_analysis(main_node, lookback=14)
        self.assertEqual(err, "")
        self.assertTrue(sb_demo["leaderboard"]["available"])
        self.assertIsNotNone(sb_demo["leaderboard"]["user_rank"])
        self.assertGreater(sb_demo["leaderboard"]["total_participants"], 50)

        pdet, mu, perr = block_explorer.fetch_project_detail(main_node, "einstein@home")
        self.assertEqual(perr, "")
        self.assertGreater(mu, 0.0)
        self.assertEqual(pdet["display_name"], "Einstein@Home")
        self.assertGreater(pdet["cpid_count"], 100)
        self.assertGreater(pdet["rac_per_1_mag"], 0.0)
        self.assertGreater(pdet["gridcoin_credit_share_pct"], 0.0)

    def test_onchain_project_history_14_30_60_90_and_trends(self):
        # Pure synthetic test matching real Gridcoin 5.4/5.5 `superblocks [N, True]` (`contract_contents` + MM-DD-YYYY date)
        sbs = [
            {
                "height": "4176498",
                "date": "12-30-2026 12:42:40",
                "total_projects": 10,
                "contract_contents": {
                    "projects": {
                        "einstein@home": {"average_rac": 600000.0, "rac": 600_000_000.0, "total_credit": 400e9},
                    }
                },
            },
            {
                "height": "4175538",
                "date": "12-29-2026 12:42:40",
                "total_projects": 10,
                "contract_contents": {
                    "projects": {
                        "einstein@home": {"average_rac": 550000.0, "rac": 550_000_000.0, "total_credit": 399e9},
                    }
                },
            },
            {
                "height": "4174578",
                "date": "12-28-2026 12:42:40",
                "total_projects": 10,
                "contract_contents": {
                    "projects": {
                        "einstein@home": {"average_rac": 500000.0, "rac": 500_000_000.0, "total_credit": 398e9},
                    }
                },
            },
        ]
        hist = block_explorer.analyze_project_history(sbs, "Einstein@Home", user_rac=6_000_000.0)
        self.assertEqual(hist["count"], 3)
        self.assertEqual(hist["history"][0]["height"], 4176498)
        self.assertEqual(hist["history"][0]["short_date"], "12-30")
        self.assertEqual(hist["history"][0]["cpid_count"], 1000)
        self.assertAlmostEqual(hist["history"][0]["rac_per_1_mag"], 600_000_000.0 / 11500.0, places=0)
        self.assertAlmostEqual(hist["history"][0]["user_share_at_current_rac"], 1.0, places=2)
        self.assertAlmostEqual(hist["history"][0]["delta_total_rac"], 50_000_000.0, places=1)
        self.assertEqual(hist["trends"]["total_rac"]["direction"], "rising")

        # Demo mode end-to-end across 14 / 30 / 60 / 90 superblock windows
        demo_data.enable_demo_mode()
        cfg = demo_data.get_demo_config()
        main_node = cfg["nodes"][0]
        for lb in block_explorer.SB_LOOKBACK_CHOICES:
            h_demo, err = block_explorer.fetch_project_history(main_node, "einstein@home", lookback=lb, user_rac=142200.0)
            self.assertEqual(err, "")
            self.assertEqual(h_demo["count"], lb)
            self.assertGreater(h_demo["history"][0]["total_rac"], 0.0)
            self.assertGreater(h_demo["history"][0]["cpid_count"], 0)
            self.assertGreater(h_demo["history"][0]["rac_per_1_mag"], 0.0)
            self.assertIsNotNone(h_demo["history"][0]["user_share_at_current_rac"])

        # Verify TUI Braille chart imports and zoomed area rendering work cleanly
        from cli.terminal_charts import render_area_chart, supports_braille, supports_truecolor
        self.assertIsInstance(supports_braille(), bool)
        self.assertIsInstance(supports_truecolor(), bool)
        lines = render_area_chart(
            [100.0, 102.5, 104.0, 106.5],
            ["12-27", "12-28", "12-29", "12-30"],
            width=72,
            height=10,
            gradient="cyan",
            use_braille=True,
            truecolor=True,
            zoom_y=True,
        )
        self.assertEqual(len(lines), 10)


if __name__ == "__main__":
    unittest.main()
