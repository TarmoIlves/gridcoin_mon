"""Unit tests for P2.3 Live On-Chain Contract Activity Feed & Supply Telemetry."""

import re
import unittest
from unittest.mock import patch

from cli import terminal_box, terminal_chain_feed
from core import chain_feed, demo_data

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


class TestChainFeedAndSupply(unittest.TestCase):
    def tearDown(self):
        demo_data.disable_demo_mode()

    def test_parse_supply_and_emission_real_getblockstats_schema(self):
        info = {"moneysupply": 470_000_000.0, "blocks": 4179103}
        # Real Gridcoin 5.5 `getblockstats` structure (normalized to 24h from time_span_hour=12.0)
        stats = {
            "general": {
                "blocks": 480,
                "first_height": 4178624,
                "last_height": 4179103,
                "time_span_hour": 12.0,
                "min_blocksizek": 0.42,
                "max_blocksizek": 14.5,
                "min_posdiff": 8.0,
                "max_posdiff": 24.0,
            },
            "counts": {
                "block": 480,
                "empty_block": 336,  # 70%
                "transaction": 210,
                "proof_of_stake": 480,
                "boincreward": 384,  # 80%
                "super": 1,
            },
            "totals": {
                "block": 480,
                "research": 15000.0,
                "interest": 5000.0,  # PoS CBR rewards
                "mint": 20000.0,
                "fees": 0.25,
                "blocksizek": 480.0,
                "posdiff": 7200.0,
            },
            "averages": {
                "research": 39.0,
                "interest": 10.4,
                "mint": 41.6,
                "fees": 0.0005,
                "spacing_sec": 94.5,
                "block_per_day": 914.3,
                "blocksizek": 1.0,
                "posdiff": 15.0,
            },
            "cpids": {
                "a" * 32: 0.22,
                "NONCRUNCHER": 0.18,
                "b" * 32: 0.09,
            },
        }
        s = chain_feed.parse_supply_and_emission(info, stats)
        self.assertAlmostEqual(s["moneysupply"], 470_000_000.0, places=1)
        # 12h sample -> scaled 2x to exact 24h daily rate
        self.assertAlmostEqual(s["pos_cbr_24h"], 10000.0, places=1)
        self.assertAlmostEqual(s["research_24h"], 30000.0, places=1)
        self.assertAlmostEqual(s["total_mint_24h"], 40000.0, places=1)
        self.assertAlmostEqual(s["pos_share_pct"], 25.0, places=1)
        self.assertAlmostEqual(s["research_share_pct"], 75.0, places=1)
        self.assertAlmostEqual(s["empty_block_pct"], 70.0, places=1)
        self.assertAlmostEqual(s["research_block_pct"], 80.0, places=1)
        self.assertAlmostEqual(s["avg_spacing_sec"], 94.5, places=1)
        self.assertAlmostEqual(s["spacing_delta_sec"], 4.5, places=1)
        self.assertAlmostEqual(s["noncruncher_pct"], 18.0, places=1)
        self.assertAlmostEqual(s["annual_inflation_pct"], (40000.0 * 365.25 / 470_000_000.0) * 100.0, places=2)
        self.assertEqual(s["top_stakers"][0]["cpid"], "a" * 32)

    def test_extract_contract_events_all_categories(self):
        cpid = "0123456789abcdef" * 2
        blocks = [
            {
                "height": 4179100,
                "hash": "aa" + "1" * 62,
                "time": 1_750_000_100,
                "IsSuperBlock": True,
                "claim": {"quorum_hash": "ee" * 32},
                "tx": [
                    {
                        "txid": "11" * 32,
                        "time": 1_750_000_100,
                        "contracts": [
                            {"type": "mrc", "action": "add", "body": {"cpid": cpid, "research_subsidy": 200.0, "fee": 20.0}},
                            {"type": "beacon", "action": "add", "body": {"cpid": cpid, "address": "S6DemoAddr1234567890"}},
                            {"type": "vote", "action": "add", "body": {"title": "Renew MilkyWay", "value": "Yes"}},
                            {"type": "protocol", "action": "add", "body": {"key": "magnitudeunit", "value": "25000/100000"}},
                        ],
                    }
                ],
            }
        ]
        events, counts = chain_feed.extract_contract_events(blocks)
        self.assertEqual(counts["mrc"], 1)
        self.assertEqual(counts["beacon"], 1)
        self.assertEqual(counts["governance"], 1)
        self.assertEqual(counts["protocol"], 1)
        self.assertEqual(counts["superblock"], 1)  # emitted automatically from IsSuperBlock=True
        self.assertEqual(counts["all"], 5)

        mrc_ev = next(e for e in events if e["category"] == "mrc")
        self.assertEqual(mrc_ev["cpid"], cpid)
        self.assertIn("Net 180.00 GRC", mrc_ev["summary"])
        self.assertIn("10.0%", mrc_ev["summary"])

    def test_demo_fetch_and_tui_render_both_tabs(self):
        demo_data.enable_demo_mode()
        node = demo_data.get_demo_config()["nodes"][0]
        data, err = chain_feed.fetch_chain_feed(node, window=100)
        self.assertEqual(err, "")
        self.assertIsNotNone(data)
        self.assertEqual(data["blocks_scanned"], 100)
        self.assertGreater(len(data["events"]), 5)
        self.assertGreater(data["supply"]["moneysupply"], 0.0)
        self.assertGreater(data["supply"]["total_mint_24h"], 0.0)

        t1 = "\n".join(_ANSI_RE.sub("", ln) for ln in terminal_chain_feed.render_chain_feed(data, tab=1, max_width=76))
        self.assertIn("ON-CHAIN CONTRACT FEED", t1)
        self.assertIn("Supply:", t1)

        t2 = "\n".join(_ANSI_RE.sub("", ln) for ln in terminal_chain_feed.render_chain_feed(data, tab=2, max_width=76))
        self.assertIn("24H EMISSION SPLIT", t2)
        self.assertIn("PoS (CBR)", t2)
        self.assertIn("Research (BOINC)", t2)
        self.assertIn("TOP STAKING CPIDS", t2)

    def test_tui_keybinding_c_maps_to_chain_feed(self):
        with patch("sys.stdin.isatty", return_value=True), \
             patch("sys.stdin.fileno", return_value=0), \
             patch("select.select", return_value=([0], [], [])), \
             patch("os.read", return_value=b"c"):
            self.assertEqual(terminal_box.read_key(0.05), "CHAIN_FEED")


if __name__ == "__main__":
    unittest.main()
