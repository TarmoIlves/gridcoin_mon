"""Unit tests for P2.4 Governance Polls Depth & Wallet Address Balance Map."""

import re
import time
import unittest

from cli import terminal_wallet
from core import address_map, demo_data, gridcoin_rpc, poll_utils

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


class TestPollsDepthAndAddressMap(unittest.TestCase):
    def tearDown(self):
        demo_data.disable_demo_mode()
        poll_utils.clear_voted_cache()

    def test_poll_countdown_formatting_and_severity(self):
        now = 1_750_000_000.0
        # 5 days 3 hours remaining -> accent
        s1, d1, sev1 = poll_utils.format_poll_countdown(now + 5 * 86400 + 3 * 3600, now_ts=now)
        self.assertEqual(s1, "5d 3h left")
        self.assertIn("Closes in 5d 3h", d1)
        self.assertEqual(sev1, "accent")

        # 14 hours remaining -> warn
        s2, _d2, sev2 = poll_utils.format_poll_countdown(now + 14 * 3600 + 600, now_ts=now)
        self.assertEqual(s2, "14h 10m left")
        self.assertEqual(sev2, "warn")

        # 35 minutes remaining -> err
        s3, _d3, sev3 = poll_utils.format_poll_countdown(now + 35 * 60, now_ts=now)
        self.assertEqual(s3, "35m left")
        self.assertEqual(sev3, "err")

        # Expired 3 days ago -> muted
        s4, _d4, sev4 = poll_utils.format_poll_countdown(now - 3 * 86400, now_ts=now, expired=True)
        self.assertEqual(s4, "Ended 3d ago")
        self.assertEqual(sev4, "muted")

    def test_poll_quorum_thresholds_and_progress(self):
        # Project poll requires 20% AVW -> 10% AVW = 50% progress
        q1 = poll_utils.assess_poll_quorum("Project", 10.0, validated=False, expired=False)
        self.assertEqual(q1["required_avw_pct"], 20.0)
        self.assertAlmostEqual(q1["progress_fraction"], 0.5, places=2)
        self.assertFalse(q1["quorum_met"])
        self.assertEqual(q1["severity"], "warn")

        # Protocol poll requires 40% AVW -> 42% AVW = met
        q2 = poll_utils.assess_poll_quorum("Protocol", 42.0, validated=True, expired=False)
        self.assertEqual(q2["required_avw_pct"], 40.0)
        self.assertAlmostEqual(q2["progress_fraction"], 1.0, places=2)
        self.assertTrue(q2["quorum_met"])
        self.assertEqual(q2["severity"], "ok")

        # Expired & unvalidated -> err
        q3 = poll_utils.assess_poll_quorum("Development", 12.0, validated=False, expired=True)
        self.assertEqual(q3["severity"], "err")
        self.assertIn("Not Reached", q3["status_label"])

        # Survey -> no quorum required
        q4 = poll_utils.assess_poll_quorum("Survey", 5.0)
        self.assertEqual(q4["required_avw_pct"], 0.0)
        self.assertTrue(q4["quorum_met"])

    def test_already_voted_detection_cache_and_wallet_txs(self):
        node = {"host": "127.0.0.1", "rpc_port": 15715, "network": "mainnet"}
        pid = "abcdef1234567890" * 4

        self.assertFalse(poll_utils.detect_poll_voted(node, pid)["voted"])
        poll_utils.mark_poll_voted(node, pid, [0])
        v = poll_utils.detect_poll_voted(node, pid)
        self.assertTrue(v["voted"])
        self.assertEqual(v["choices"], [0])
        self.assertEqual(v["label"], "✓ Voted")

        # Also detect via wallet_txs contract fallback even with empty cache
        poll_utils.clear_voted_cache()
        txs = [{"contracts": [{"type": "vote", "body": {"poll_txid": pid}}]}]
        self.assertTrue(poll_utils.detect_poll_voted(node, pid, wallet_txs=txs)["voted"])

    def test_normalize_and_enrich_demo_polls_depth(self):
        demo_data.enable_demo_mode()
        node = demo_data.get_demo_config()["nodes"][0]
        raw_polls = demo_data.demo_rpc_call(node, "listpolls", [True])
        polls = gridcoin_rpc.normalize_polls(raw_polls)
        polls = gridcoin_rpc.enrich_polls_with_results(node, polls)
        self.assertEqual(len(polls), 3)
        p_mw = next(p for p in polls if p["id"] == "demo-poll-001")
        self.assertTrue(p_mw["quorum"]["quorum_met"])
        self.assertAlmostEqual(p_mw["vote_percent_avw"], 26.5, places=1)
        self.assertIn("left", p_mw["countdown_short"])

        p_out = next(p for p in polls if p["id"] == "demo-poll-002")
        self.assertFalse(p_out["quorum"]["quorum_met"])
        self.assertAlmostEqual(p_out["quorum"]["progress_fraction"], 13.4 / 20.0, places=2)

    def test_address_balance_map_clusters_utxos_beacon_and_tui_render(self):
        groupings = [
            [
                ["S6PrimaryAddr000000000000000001", 7500.0, "Primary"],
                ["S6ChangeAddr0000000000000000002", 500.0],
            ],
            [
                ["S6RewardsAddr000000000000000003", 2000.0, "Rewards"],
                ["S6EmptyAddr00000000000000000004", 0.0, "Archive"],
            ],
        ]
        utxos = [
            {"address": "S6PrimaryAddr000000000000000001", "amount": 5000.0, "confirmations": 1200},
            {"address": "S6PrimaryAddr000000000000000001", "amount": 2500.0, "confirmations": 200},
            {"address": "S6ChangeAddr0000000000000000002", "amount": 500.0, "confirmations": 900},
            {"address": "S6RewardsAddr000000000000000003", "amount": 2000.0, "confirmations": 1500},
        ]
        data = address_map.build_address_balance_map(
            groupings,
            utxos_raw=utxos,
            address_book_map={"S6RewardsAddr000000000000000003": "BOINC Payouts"},
            beacon_addr="S6PrimaryAddr000000000000000001",
        )
        self.assertEqual(data["total_addresses"], 4)
        self.assertEqual(data["funded_addresses"], 3)
        self.assertEqual(data["group_count"], 2)
        self.assertAlmostEqual(data["total_grc"], 10000.0, places=4)
        self.assertEqual(data["total_utxos"], 4)

        top = data["rows"][0]
        self.assertEqual(top["address"], "S6PrimaryAddr000000000000000001")
        self.assertTrue(top["is_beacon"])
        self.assertEqual(top["utxo_count"], 2)
        self.assertEqual(top["mature_utxos"], 1)
        self.assertEqual(top["immature_utxos"], 1)
        self.assertAlmostEqual(top["share_pct"], 75.0, places=2)

        rew = next(r for r in data["rows"] if r["address"] == "S6RewardsAddr000000000000000003")
        self.assertEqual(rew["label"], "BOINC Payouts")

        # Demo mode fetch & TUI render
        demo_data.enable_demo_mode()
        node = demo_data.get_demo_config()["nodes"][0]
        d_demo, err = address_map.fetch_address_balance_map(node)
        self.assertEqual(err, "")
        self.assertGreaterEqual(d_demo["funded_addresses"], 3)

        tui_lines = [_ANSI_RE.sub("", ln) for ln in terminal_wallet.render_address_balance_map(d_demo, unit="GRC")]
        joined = "\n".join(tui_lines)
        self.assertIn("Total Balance:", joined)
        self.assertIn("BOINC Rewards", joined)
        self.assertNotIn("Archive Receiv", joined)  # 0-balance hidden by default

        tui_all = "\n".join(_ANSI_RE.sub("", ln) for ln in terminal_wallet.render_address_balance_map(d_demo, unit="GRC", show_zero=True))
        self.assertIn("Archive Receiv", tui_all)


if __name__ == "__main__":
    unittest.main()
