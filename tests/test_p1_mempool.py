"""Unit tests for P1.1 Real-Time Mempool & Pending MRC Inspector (core + TUI + demo)."""

import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from cli import terminal_box, terminal_mempool
from core import demo_data, mempool


class TestMempoolInspector(unittest.TestCase):
    def tearDown(self):
        demo_data.disable_demo_mode()

    def test_normalize_mempool_verbose_decodes_mrc_beacon_vote_transfer_and_mine(self):
        now = 1_750_000_000
        tx_mrc = "9a" + "01" * 31
        tx_bcn = "9a" + "02" * 31
        tx_vot = "9a" + "03" * 31
        tx_tr = "9a" + "04" * 31

        raw_mp = {
            tx_mrc: {"size": 600, "fee": 120.5, "time": now - 15, "depends": []},
            tx_bcn: {"size": 500, "fee": 0.001, "time": now - 60, "depends": []},
            tx_vot: {"size": 420, "fee": 0.001, "time": now - 90, "depends": []},
            tx_tr: {"size": 250, "fee": 0.002, "time": now - 120, "depends": []},
        }
        decoded = {
            tx_mrc: {
                "txid": tx_mrc,
                "size": 600,
                "time": now - 15,
                "vin": [],
                "vout": [{"value": 700.0, "n": 0, "scriptPubKey": {"addresses": ["S6Me"]}}],
                "contracts": [{"type": "mrc", "action": "add", "body": {"cpid": "a" * 32}}],
            },
            tx_bcn: {
                "txid": tx_bcn,
                "size": 500,
                "time": now - 60,
                "vin": [],
                "vout": [{"value": 0.0001, "n": 0, "scriptPubKey": {"addresses": ["S6Peer"]}}],
                "contracts": [{"type": "beacon", "action": "add", "body": {"cpid": "b" * 32}}],
            },
            tx_vot: {
                "txid": tx_vot,
                "size": 420,
                "time": now - 90,
                "vin": [],
                "vout": [{"value": 0.0001, "n": 0, "scriptPubKey": {"addresses": ["S6Peer"]}}],
                "contracts": [{"type": "vote", "action": "add", "body": {"poll_txid": "poll-1"}}],
            },
            tx_tr: {
                "txid": tx_tr,
                "size": 250,
                "time": now - 120,
                "vin": [],
                "vout": [{"value": 55.25, "n": 0, "scriptPubKey": {"addresses": ["S6ReceiverAddr1234567890"]}}],
                "contracts": [],
            },
        }
        snap = mempool.normalize_mempool(
            raw_mp,
            decoded_map=decoded,
            my_txids={tx_mrc},
            mempool_info={"mempoolminfee": 0.0001, "maxmempool": 300_000_000},
            now_ts=now,
        )
        self.assertEqual(snap["total_count"], 4)
        self.assertEqual(snap["decoded_count"], 4)
        self.assertEqual(snap["mrc_count"], 1)
        self.assertEqual(snap["contract_count"], 3)
        self.assertEqual(snap["transfer_count"], 1)
        self.assertEqual(snap["mine_count"], 1)
        self.assertEqual(snap["total_bytes"], 1770)
        self.assertAlmostEqual(snap["total_fee_grc"], 120.504, places=4)
        self.assertEqual(snap["entries"][0]["category"], "MRC")
        self.assertTrue(snap["entries"][0]["is_mine"])

        # Filters work accurately
        self.assertEqual(len(mempool.filter_mempool_entries(snap["entries"], "mrc")), 1)
        self.assertEqual(len(mempool.filter_mempool_entries(snap["entries"], "contracts")), 3)
        self.assertEqual(len(mempool.filter_mempool_entries(snap["entries"], "transfers")), 1)
        self.assertEqual(len(mempool.filter_mempool_entries(snap["entries"], "mine")), 1)
        self.assertEqual(len(mempool.filter_mempool_entries(snap["entries"], "all", "beacon")), 1)

    def test_normalize_mempool_handles_non_verbose_list_fallback(self):
        raw_list = ["a" * 64, "b" * 64]
        snap = mempool.normalize_mempool(raw_list)
        self.assertEqual(snap["total_count"], 2)
        self.assertEqual(snap["decoded_count"], 0)
        self.assertEqual(snap["transfer_count"], 2)

    def test_normalize_gridcoin_55_contract_types_and_unbroadcast_without_decode(self):
        tid = "d5fc6cfe744ccb6c49f8faf7d0ee61f2c94e2a0ebbd96bfdea4dfbed8dde8803"
        raw_mp = {
            tid: {
                "size": 264,
                "fee": 0.001,
                "mrc_fee": 42.5,
                "mrc_cpid": "a" * 32,
                "feerate": 0.00378787,
                "time": 1798887688,
                "height": 4179057,
                "contract_types": ["mrc"],
                "unbroadcast": True,
            }
        }
        snap = mempool.normalize_mempool(raw_mp, decoded_map={}, now_ts=1798887700)
        self.assertEqual(snap["mrc_count"], 1)
        e0 = snap["entries"][0]
        self.assertEqual(e0["category"], "MRC")
        self.assertEqual(e0["cpid"], "a" * 32)
        self.assertAlmostEqual(e0["fee_grc"], 42.5, places=4)
        self.assertAlmostEqual(e0["mrc_fee_grc"], 42.5, places=4)
        self.assertEqual(e0["entry_height"], 4179057)
        self.assertAlmostEqual(e0["feerate_kb"], 0.00378787, places=6)
        self.assertTrue(e0["unbroadcast"])
        self.assertIn("[UNBROADCAST]", e0["summary"])

    def test_demo_mode_fetch_mempool_and_tui_render_width(self):
        demo_data.enable_demo_mode()
        node = demo_data.get_demo_config()["nodes"][0]
        snap, err = mempool.fetch_mempool(node)
        self.assertEqual(err, "")
        self.assertIsNotNone(snap)
        self.assertEqual(snap["total_count"], 4)
        self.assertEqual(snap["mrc_count"], 1)
        self.assertEqual(snap["contract_count"], 3)
        self.assertEqual(snap["transfer_count"], 1)

        # Compact TUI table renders cleanly at narrow 76-col and wide 110-col widths
        for w in (76, 110):
            lines, shown = terminal_mempool.format_mempool_table(snap, filter_mode="all", max_width=w)
            self.assertEqual(len(shown), 4)
            text = "\n".join(lines)
            self.assertIn("MEMPOOL & PENDING MRC", text)
            self.assertIn("MRC", text)
            self.assertIn("Beacon", text)

        # Interactive prompt exits cleanly on Enter without hanging
        buf = io.StringIO()
        with patch("builtins.input", return_value=""), redirect_stdout(buf):
            res = terminal_mempool.prompt_mempool(node, is_testnet=False)
        self.assertEqual(res, "")
        self.assertIn("MEMPOOL & PENDING MRC", buf.getvalue())

    def test_tui_keybinding_m_triggers_mempool(self):
        with patch("sys.stdin.isatty", return_value=True), \
             patch("sys.stdin.fileno", return_value=0), \
             patch("select.select", return_value=([0], [], [])), \
             patch("os.read", return_value=b"m"):
            self.assertEqual(terminal_box.read_key(0.05), "MEMPOOL")
        with patch("sys.stdin.isatty", return_value=True), \
             patch("sys.stdin.fileno", return_value=0), \
             patch("select.select", return_value=([0], [], [])), \
             patch("os.read", return_value=b"M"):
            self.assertEqual(terminal_box.read_key(0.05), "MRC_CLAIM")


if __name__ == "__main__":
    unittest.main()
