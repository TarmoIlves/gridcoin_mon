"""Unit tests for Stage 2E: On-Chain Statistics & Analytics engine (zero local DB)."""

import unittest
from unittest.mock import patch

from core import analytics, coin_control, config_manager


class TestOnChainAnalyticsEngine(unittest.TestCase):
    def test_earnings_series_pos_vs_por_from_block_rewards_and_frequency(self):
        now = 1_760_000_000
        txs = [
            {
                "time": now - 6 * 86400,
                "type": "Staked",
                "category": "generate",
                "amount": 35.0,
                "confirmations": 1000,
                "blockhash": "h1",
                "raw": {},
            },
            {
                "time": now - 4 * 86400,
                "type": "Staked",
                "category": "generate",
                "amount": 10.0,
                "confirmations": 800,
                "blockhash": "h2",
                "raw": {},
            },
            {
                "time": now - 2 * 86400,
                "type": "Staked",
                "category": "generate",
                "amount": 25.0,
                "confirmations": 400,
                "blockhash": "h3",
                "raw": {},
            },
            {"time": now - 1 * 86400, "type": "Orphan", "category": "orphan", "amount": 10.0, "confirmations": -1, "raw": {}},
            {"time": now - 1 * 86400, "type": "Immature", "category": "immature", "amount": 10.0, "confirmations": 2, "raw": {}},
        ]
        block_rewards = {
            "h1": {"pos": 10.0, "por": 25.0},
            "h2": {"pos": 10.0, "por": 0.0},
            "h3": {"pos": 10.0, "por": 15.0},
        }
        earn = analytics.build_earnings_series(txs, days=7, block_rewards=block_rewards, now_ts=now)
        self.assertEqual(earn["granularity"], "day")
        self.assertEqual(earn["total_stakes"], 3)
        self.assertAlmostEqual(earn["total_grc"], 70.0)
        self.assertAlmostEqual(earn["total_pos_grc"], 30.0)
        self.assertAlmostEqual(earn["total_por_grc"], 40.0)
        self.assertAlmostEqual(earn["cumulative_vals"][-1], 70.0)

        freq = analytics.build_stake_frequency(txs, days=7, expected_time_sec=86400, block_rewards=block_rewards, now_ts=now)
        self.assertEqual(freq["total_stakes"], 3)
        self.assertAlmostEqual(freq["avg_interval_sec"], 172800.0)
        self.assertAlmostEqual(freq["median_interval_sec"], 172800.0)
        self.assertEqual(freq["expected_time_sec"], 86400.0)

    def test_utxo_histogram_and_staking_health(self):
        utxos = coin_control.normalize_utxos([
            {"txid": "a" * 64, "vout": 0, "amount": 50.0, "confirmations": 700, "spendable": True},
            {"txid": "b" * 64, "vout": 0, "amount": 60.0, "confirmations": 540, "spendable": True},
            {"txid": "c" * 64, "vout": 0, "amount": 2500.0, "confirmations": 900, "spendable": True},
        ])
        hist = analytics.build_utxo_histogram(utxos)
        b_10_100 = hist["buckets"][1]
        self.assertEqual(b_10_100["mature_count"], 1)
        self.assertEqual(b_10_100["immature_count"], 1)
        self.assertAlmostEqual(b_10_100["total_grc"], 110.0)
        self.assertEqual(hist["buckets"][3]["mature_count"], 1)

        hl = hist["health"]
        # Mature = 2550 / 2610 = 97.7%
        self.assertAlmostEqual(hl["mature_pct"], 97.7, places=1)
        # Immature has 540 conf -> 100 blocks left * 90s = 9000s
        self.assertEqual(hl["next_mature_sec"], 9000)

    def test_on_chain_trends_and_project_breakdown(self):
        now = 1_760_000_000
        # Superblocks returned newest-first by daemon
        sbs = [
            {"height": "3002000", "date": "2025-10-08 12:00:00", "active_beacons": 1200, "total_magnitude": 115000.0, "magnitude": 55.5},
            {"height": "3001000", "date": "2025-10-07 12:00:00", "active_beacons": 1190, "total_magnitude": 114900.0, "magnitude": 52.0},
            {"height": "3000000", "date": "2025-10-06 12:00:00", "active_beacons": 1185, "total_magnitude": 115000.0, "magnitude": 50.0},
        ]
        blk_samples = [
            {"height": 3000000, "time": now - 2 * 86400, "difficulty": 1.25, "magnitude_unit": 0.25},
            {"height": 3001000, "time": now - 1 * 86400, "difficulty": 1.40, "magnitude_unit": 0.26},
            {"height": 3002000, "time": now, "difficulty": 1.35, "magnitude_unit": 0.255},
        ]
        trends = analytics.build_chain_trends(sbs, blk_samples, days=30, now_ts=now)
        self.assertTrue(trends["has_cpid_magnitude"])
        self.assertEqual(trends["cpid_magnitude"]["values"], [50.0, 52.0, 55.5])
        self.assertEqual(trends["active_beacons"]["values"], [1185.0, 1190.0, 1200.0])
        self.assertEqual(trends["difficulty"]["values"], [1.25, 1.40, 1.35])
        self.assertEqual(trends["magnitude_unit"]["latest"], 0.255)

        proj = analytics.build_project_breakdown(
            [
                {"project": "MilkyWay@home", "rac": 50000.0, "magnitude": 30.0},
                {"project": "Einstein@Home", "rac": 25000.0, "magnitude": 20.0},
                {"project": "Total", "rac": 75000.0, "magnitude": 50.0},
            ],
            magnitude_unit=0.25,
        )
        self.assertEqual(len(proj["projects"]), 2)
        self.assertEqual(proj["projects"][0]["project"], "MilkyWay@home")
        self.assertAlmostEqual(proj["projects"][0]["share_pct"], 60.0)
        self.assertAlmostEqual(proj["projects"][0]["est_daily_grc"], 7.5)
        self.assertAlmostEqual(proj["total_daily_grc"], 12.5)

    def test_fetch_analytics_bundle_mocked_on_chain_rpcs(self):
        node = config_manager.default_node("Local", "127.0.0.1")
        now = 1_760_000_000
        cpid = "a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6"

        def _fake_batch(_cfg, calls, timeout=12.0):
            out = {}
            for i, (method, params) in enumerate(calls):
                if method == "listtransactions":
                    out[i] = ([{
                        "time": now - 86400,
                        "category": "generate",
                        "generated": True,
                        "amount": 32.5,
                        "confirmations": 700,
                        "txid": "t" * 64,
                        "blockhash": "b1",
                    }], None)
                elif method == "listunspent":
                    out[i] = ([{"txid": "u" * 64, "vout": 0, "amount": 1000.0, "confirmations": 800, "spendable": True}], None)
                elif method == "getnettotals":
                    out[i] = ({"totalbytesrecv": 204800, "totalbytessent": 102400}, None)
                elif method == "getstakinginfo":
                    out[i] = ({"expectedtime": 43200}, None)
                elif method == "getblockchaininfo":
                    out[i] = ({"chain": "main", "blocks": 3500000}, None)
                elif method == "getmininginfo":
                    out[i] = ({"CPID": cpid, "current_magnitude": 45.0, "Magnitude Unit": 0.25}, None)
                elif method == "explainmagnitude":
                    out[i] = ([{"project": "NFS@Home", "rac": 10000.0, "magnitude": 45.0}], None)
                elif method == "magnitude":
                    out[i] = ({
                        "CPID": cpid,
                        "Magnitude (Last Superblock)": 45.0,
                        "Current Magnitude Unit": 0.25,
                        "Expected Earnings (Daily)": 11.25,
                        "Lifetime Research Paid": 1234.5,
                    }, None)
                elif method == "superblocks":
                    out[i] = ([
                        {"height": "3499500", "date": "2025-10-08 12:00:00", "active_beacons": 1100, "magnitude": 45.0},
                        {"height": "3498500", "date": "2025-10-07 12:00:00", "active_beacons": 1095, "magnitude": 44.0},
                    ], None)
                elif method == "getblock":
                    out[i] = ({
                        "height": 3499000,
                        "time": now - 86400,
                        "mint": 32.5,
                        "difficulty": 1.8,
                        "claim": {"block_subsidy": 10.0, "research_subsidy": 22.5, "magnitude": 45.0, "magnitude_unit": 0.25},
                    }, None)
                elif method == "getblockbynumber":
                    h = params[0]
                    out[i] = ({
                        "height": h,
                        "time": now - (3500000 - h) * 90,
                        "difficulty": 1.5,
                        "claim": {"magnitude_unit": 0.25},
                    }, None)
            return out

        analytics._STAKE_BLOCK_CACHE.clear()
        analytics._HEIGHT_SAMPLE_CACHE.clear()
        with patch("core.gridcoin_rpc.rpc_batch", side_effect=_fake_batch):
            bundle, err = analytics.fetch_analytics_bundle(node, days=7)
        self.assertEqual(err, "")
        self.assertIsNotNone(bundle)
        self.assertIn("b1", bundle["block_rewards"])
        self.assertAlmostEqual(bundle["block_rewards"]["b1"]["por"], 22.5)
        self.assertAlmostEqual(bundle["block_rewards"]["b1"]["pos"], 10.0)
        self.assertEqual(len(bundle["superblocks"]), 2)
        self.assertGreaterEqual(len(bundle["block_samples"]), 4)
        self.assertAlmostEqual(bundle["projections"]["expected_daily_grc"], 11.25)
        self.assertAlmostEqual(bundle["projections"]["lifetime_research_paid"], 1234.5)

    def test_network_traffic_and_unicode_charts(self):
        nkey = "test-traffic-node:15715:main"
        s1 = analytics.record_traffic_sample(nkey, 100_000, 50_000, now_ts=1000.0)
        self.assertEqual(len(s1), 1)
        s2 = analytics.record_traffic_sample(nkey, 110_240, 55_120, now_ts=1010.0)
        self.assertEqual(len(s2), 2)
        self.assertAlmostEqual(s2[-1]["rx_kbs"], 1.0, places=2)
        self.assertAlmostEqual(s2[-1]["tx_kbs"], 0.5, places=2)

        sp = analytics.render_unicode_sparkline([0, 10, 20, 50, 100, 30], width=20)
        self.assertEqual(len(sp), 6)
        sp_ds = analytics.render_unicode_sparkline(list(range(200)), width=30)
        self.assertEqual(len(sp_ds), 30)

        bars = analytics.render_unicode_bars(
            ["12-25", "12-26", "12-27"],
            [12.5, 40.0, 25.25],
            max_width=72,
            unit="GRC",
        )
        self.assertEqual(len(bars), 3)
        for ln in bars:
            self.assertLessEqual(len(ln), 72)

    def test_btop_tui_braille_and_tty1_charts_within_strict_bounds(self):
        from cli import terminal_box, terminal_charts

        # Verify BrailleCanvas sets exact 2x4 dot bitmasks
        cv = terminal_charts.BrailleCanvas(10, 4)
        cv.fill_column_up(0, 16)
        cv.fill_column_up(1, 16)
        rows = cv.render_rows(gradient="cyan", truecolor=True)
        self.assertEqual(len(rows), 4)
        self.assertIn("⣿", terminal_box.strip_ansi(rows[0]))

        now = 1_760_000_000
        node = config_manager.default_node("TestNode", "127.0.0.1")
        cfg = config_manager.DEFAULT_CONFIG
        bundle = {
            "chain": "main",
            "is_testnet": False,
            "unit": "GRC",
            "best_height": 3500000,
            "txs": [
                {"time": now - d * 86400, "type": "Staked", "category": "generate", "amount": 25.0 + d, "confirmations": 700, "blockhash": f"h{d}", "raw": {}}
                for d in range(1, 10)
            ],
            "utxos": coin_control.normalize_utxos([
                {"txid": "a" * 64, "vout": 0, "amount": 50.0, "confirmations": 700, "spendable": True},
                {"txid": "b" * 64, "vout": 0, "amount": 500.0, "confirmations": 120, "spendable": True},
                {"txid": "c" * 64, "vout": 0, "amount": 3200.0, "confirmations": 1200, "spendable": True},
            ]),
            "staking_info": {"expectedtime": 43200},
            "expected_time": 43200,
            "block_rewards": {f"h{d}": {"pos": 10.0, "por": 15.0 + d} for d in range(1, 10)},
            "superblocks": [
                {"height": str(3499000 + i * 960), "date": f"2025-10-0{i + 1} 12:00:00", "active_beacons": 1100 + i, "magnitude": 40.0 + i * 2.5}
                for i in range(6)
            ],
            "block_samples": [
                {"height": 3499000 + i * 960, "time": now - (5 - i) * 86400, "difficulty": 1.2 + i * 0.1, "magnitude_unit": 0.25}
                for i in range(6)
            ],
            "explain_magnitude": [
                {"project": "MilkyWay@home", "rac": 50000.0, "magnitude": 30.0},
                {"project": "Einstein@Home", "rac": 25000.0, "magnitude": 20.0},
            ],
            "projections": {
                "is_cruncher": True,
                "current_magnitude": 50.0,
                "magnitude_unit": 0.25,
                "expected_daily_grc": 12.5,
                "expected_monthly_grc": 375.0,
                "lifetime_research_paid": 2400.0,
            },
            "bytes_recv": 1_500_000_000,
            "bytes_sent": 600_000_000,
            "traffic": [
                {"ts": 1000 + i * 3, "time_lbl": f"12:00:{i*3:02d}", "rx_kbs": 5.0 + i * 2.0, "tx_kbs": 2.0 + i}
                for i in range(8)
            ],
        }

        for w, h in ((76, 22), (80, 24), (120, 36)):
            for use_braille, tc in ((True, True), (False, False)):
                for view, t5 in (("1", "projects"), ("2", "projects"), ("3", "projects"), ("4", "projects"), ("5", "projects"), ("5", "traffic")):
                    st = {
                        "view": view,
                        "tf": "30d",
                        "trend_idx": 0,
                        "tab5_mode": t5,
                        "earn_split": True,
                        "loading": False,
                        "err": "",
                    }
                    lines, hitboxes = terminal_charts.build_charts_frame(
                        node, cfg, bundle, st, width=w, height=h, use_braille=use_braille, truecolor=tc
                    )
                    self.assertGreaterEqual(len(hitboxes), 9)  # 5 tabs + 4 timeframe pills
                    for ln in lines:
                        self.assertLessEqual(
                            terminal_box.visible_len(ln),
                            w,
                            f"Line overflow at {w}x{h} view={view} t5={t5} braille={use_braille}",
                        )
                    if view == "5" and t5 == "traffic":
                        joined = "\n".join(terminal_box.strip_ansi(l) for l in lines)
                        self.assertIn("0 KB/s", joined)


if __name__ == "__main__":
    unittest.main()
