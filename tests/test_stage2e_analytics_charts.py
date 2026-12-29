"""Unit tests for Stage 2E: Statistics & Analytics engine, metrics_history.jsonl & Unicode charts."""

import os
import stat
import tempfile
import unittest

from core import analytics, coin_control, config_manager


class TestAnalyticsEngine(unittest.TestCase):
    def test_earnings_series_and_stake_frequency(self):
        now = 1_760_000_000
        txs = [
            {"time": now - 6 * 86400, "type": "Staked", "category": "generate", "amount": 20.0, "confirmations": 1000, "raw": {"research_subsidy": 10.0}},
            {"time": now - 4 * 86400, "type": "Staked", "category": "generate", "amount": 15.0, "confirmations": 800, "raw": {}},
            {"time": now - 2 * 86400, "type": "Staked", "category": "generate", "amount": 25.0, "confirmations": 400, "raw": {}},
            {"time": now - 1 * 86400, "type": "Orphan", "category": "orphan", "amount": 10.0, "confirmations": -1, "raw": {}},
            {"time": now - 1 * 86400, "type": "Immature", "category": "immature", "amount": 10.0, "confirmations": 2, "raw": {}},
        ]
        earn = analytics.build_earnings_series(txs, days=7, now_ts=now)
        self.assertEqual(earn["granularity"], "day")
        self.assertEqual(earn["total_stakes"], 3)
        self.assertAlmostEqual(earn["total_grc"], 60.0)
        self.assertAlmostEqual(earn["cumulative_vals"][-1], 60.0)
        self.assertAlmostEqual(sum(earn["por_vals"]), 10.0)

        freq = analytics.build_stake_frequency(txs, days=7, expected_time_sec=86400, now_ts=now)
        self.assertEqual(freq["total_stakes"], 3)
        # Gaps between -6d, -4d, -2d are both 2 days (172800s)
        self.assertAlmostEqual(freq["avg_interval_sec"], 172800.0)
        self.assertAlmostEqual(freq["median_interval_sec"], 172800.0)
        self.assertEqual(freq["expected_time_sec"], 86400.0)

    def test_utxo_histogram_mature_vs_immature(self):
        utxos = coin_control.normalize_utxos([
            {"txid": "a" * 64, "vout": 0, "amount": 50.0, "confirmations": 700, "spendable": True},
            {"txid": "b" * 64, "vout": 0, "amount": 60.0, "confirmations": 100, "spendable": True},
            {"txid": "c" * 64, "vout": 0, "amount": 2500.0, "confirmations": 900, "spendable": True},
        ])
        hist = analytics.build_utxo_histogram(utxos)
        b_10_100 = hist["buckets"][1]
        self.assertEqual(b_10_100["mature_count"], 1)
        self.assertEqual(b_10_100["immature_count"], 1)
        self.assertAlmostEqual(b_10_100["total_grc"], 110.0)
        self.assertEqual(hist["buckets"][3]["mature_count"], 1)

    def test_network_traffic_rate_and_metrics_ring_log(self):
        nkey = "test-traffic-node:15715:main"
        s1 = analytics.record_traffic_sample(nkey, 100_000, 50_000, now_ts=1000.0)
        self.assertEqual(len(s1), 1)
        s2 = analytics.record_traffic_sample(nkey, 110_240, 55_120, now_ts=1010.0)
        self.assertEqual(len(s2), 2)
        self.assertAlmostEqual(s2[-1]["rx_kbs"], 1.0, places=2)
        self.assertAlmostEqual(s2[-1]["tx_kbs"], 0.5, places=2)

        node = config_manager.default_node("Local", "127.0.0.1")
        with tempfile.TemporaryDirectory() as td:
            mpath = os.path.join(td, "metrics_history.jsonl")
            analytics._LAST_SAMPLE_TS.clear()
            ok1 = analytics.record_metrics_sample(
                node,
                {"chain": "main", "blocks": 100, "magnitude": 42.5, "pending_reward": 12.0, "difficulty": 1.2, "net_weight": 500000.0},
                path=mpath,
                min_interval_sec=900,
                max_entries=3,
                now_ts=1_760_000_000,
            )
            self.assertTrue(ok1)
            # Rate-limited within 900s
            ok_skip = analytics.record_metrics_sample(
                node,
                {"chain": "main", "blocks": 101, "magnitude": 43.0},
                path=mpath,
                min_interval_sec=900,
                max_entries=3,
                now_ts=1_760_000_100,
            )
            self.assertFalse(ok_skip)

            # Write 3 more spaced samples -> ring caps at 3
            for i in range(1, 4):
                analytics.record_metrics_sample(
                    node,
                    {"chain": "main", "blocks": 100 + i, "magnitude": 42.5 + i, "pending_reward": 12.0 + i},
                    path=mpath,
                    min_interval_sec=900,
                    max_entries=3,
                    now_ts=1_760_000_000 + i * 1000,
                )

            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(os.stat(mpath).st_mode), 0o600)

            loaded = analytics.load_metrics_series(node, chain="main", days=30, path=mpath, now_ts=1_760_005_000)
            self.assertEqual(loaded["count"], 3)
            self.assertEqual(loaded["magnitude"], [43.5, 44.5, 45.5])

    def test_unicode_sparkline_and_bars_width_bounds(self):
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


if __name__ == "__main__":
    unittest.main()
