"""Unit tests for Stage 2D-3: UTXO Health/Consolidation, Coin Control, SendMany & Create Poll (`addpoll`)."""

import unittest
from unittest import mock

from cli import terminal_box, terminal_views
from core import coin_control, config_manager, gridcoin_rpc


class TestUtxoAndCoinControl(unittest.TestCase):
    def test_normalize_and_summarize_utxos(self):
        raw = [
            {"txid": "a" * 64, "vout": 0, "address": "S1", "amount": 5.0, "confirmations": 700, "spendable": True},
            {"txid": "b" * 64, "vout": 1, "address": "S2", "amount": 45.0, "confirmations": 100, "spendable": True},
            {"txid": "c" * 64, "vout": 0, "address": "S3", "amount": 250.0, "confirmations": 900, "spendable": True},
            {"txid": "d" * 64, "vout": 2, "address": "S4", "amount": 2500.0, "confirmations": 1200, "spendable": True},
            {"txid": "e" * 64, "vout": 0, "address": "S5", "amount": 9000.0, "confirmations": 50, "spendable": True},
        ]
        utxos = coin_control.normalize_utxos(raw)
        self.assertEqual(len(utxos), 5)
        self.assertEqual(utxos[0]["amount"], 9000.0)
        s = coin_control.summarize_utxos(utxos)
        self.assertEqual(s["total_count"], 5)
        self.assertAlmostEqual(s["total_grc"], 11800.0)
        self.assertEqual(s["mature_count"], 3)
        self.assertAlmostEqual(s["mature_grc"], 2755.0)
        self.assertEqual(s["immature_count"], 2)
        self.assertAlmostEqual(s["immature_grc"], 9045.0)
        self.assertEqual([b["count"] for b in s["buckets"]], [1, 1, 1, 1, 1])

    def test_send_many_validates_and_merges_duplicates(self):
        node = config_manager.default_node()
        with mock.patch(
            "core.gridcoin_rpc.rpc_call",
            side_effect=[
                {"isvalid": True},
                {"isvalid": True},
                {"isvalid": True},
                "txid_sendmany_123",
            ],
        ) as m_rpc:
            ok, txid = coin_control.send_many_grc(
                node,
                [("SAddr1", 10.0), ("SAddr2", 5.5), ("SAddr1", 2.5)],
                comment="batch payout",
            )
            self.assertTrue(ok)
            self.assertEqual(txid, "txid_sendmany_123")
            last_call = m_rpc.call_args_list[-1]
            self.assertEqual(last_call.args[1], "sendmany")
            self.assertEqual(last_call.args[2], ["", {"SAddr1": 12.5, "SAddr2": 5.5}, 1, "batch payout"])

    def test_send_raw_coin_control_and_consolidate(self):
        node = config_manager.default_node()
        utxos = [
            {"txid": "a" * 64, "vout": 0, "amount": 20.0},
            {"txid": "b" * 64, "vout": 1, "amount": 30.0},
        ]
        # Spend 15 GRC with 0.001 fee -> 34.999 change
        with mock.patch(
            "core.gridcoin_rpc.rpc_call",
            side_effect=[
                {"isvalid": True},
                "SChangeAddr",
                "RAWHEX",
                {"hex": "SIGNEDHEX", "complete": True},
                "TXID_RAW_OK",
            ],
        ) as m_rpc:
            ok, txid = coin_control.send_raw_coin_control(node, utxos, [("SDest", 15.0)], fee_grc=0.001)
            self.assertTrue(ok)
            self.assertEqual(txid, "TXID_RAW_OK")
            create_call = m_rpc.call_args_list[2]
            self.assertEqual(create_call.args[1], "createrawtransaction")
            self.assertEqual(create_call.args[2][1], {"SDest": 15.0, "SChangeAddr": 34.999})

        # Reject insufficient inputs
        ok_ins, err_ins = coin_control.send_raw_coin_control(node, utxos[:1], [("SDest", 25.0)], fee_grc=0.001)
        # Note: validateaddress runs first; mock it
        with mock.patch("core.gridcoin_rpc.rpc_call", return_value={"isvalid": True}):
            ok_ins, err_ins = coin_control.send_raw_coin_control(node, utxos[:1], [("SDest", 25.0)], fee_grc=0.001)
            self.assertFalse(ok_ins)
            self.assertIn("less than", err_ins.lower())

        # Consolidate into fresh own address
        with mock.patch(
            "core.gridcoin_rpc.rpc_call",
            side_effect=[
                "SConsolidatedAddr",
                {"isvalid": True},
                "RAWHEX",
                {"hex": "SIGNEDHEX", "complete": True},
                "TXID_CONS_OK",
            ],
        ) as m_rpc:
            ok_c, txid_c = coin_control.consolidate_utxos(node, utxos, fee_grc=0.001)
            self.assertTrue(ok_c)
            self.assertEqual(txid_c, "TXID_CONS_OK")
            create_call = m_rpc.call_args_list[2]
            self.assertEqual(create_call.args[2][1], {"SConsolidatedAddr": 49.999})


class TestCreatePollAndTui(unittest.TestCase):
    def test_create_poll_exact_gridcoin_v3_rpc_args(self):
        node = config_manager.default_node()
        with mock.patch("core.gridcoin_rpc.rpc_call", return_value={"id": "poll_tx_1"}) as m_rpc:
            ok, res = gridcoin_rpc.create_poll(
                node,
                poll_type="survey",
                title="Test Survey",
                duration_days=14,
                question="Should we do X?",
                answers="IgnoredForYesNo",
                weight_type=2,
                response_type=1,
                url="https://example.org/poll",
            )
            self.assertTrue(ok)
            self.assertEqual(res["id"], "poll_tx_1")
            m_rpc.assert_called_once_with(
                node,
                "addpoll",
                ["survey", "Test Survey", 14, "Should we do X?", "", 2, 1, "https://example.org/poll"],
                timeout=15.0,
            )

        with mock.patch("core.gridcoin_rpc.rpc_call", return_value={"id": "poll_tx_2"}) as m_rpc:
            ok, _ = gridcoin_rpc.create_poll(
                node,
                poll_type="project",
                title="Add Project",
                duration_days=21,
                question="Whitelist XYZ?",
                answers="Yes;No",
                weight_type=2,
                response_type=2,
                url="https://example.org/xyz",
                required_fields="project_url=https://xyz.example",
                fee_outpoint="deadbeef:0",
            )
            self.assertTrue(ok)
            m_rpc.assert_called_once_with(
                node,
                "addpoll",
                [
                    "project",
                    "Add Project",
                    21,
                    "Whitelist XYZ?",
                    "Yes;No",
                    2,
                    2,
                    "https://example.org/xyz",
                    "project_url=https://xyz.example",
                    "deadbeef:0",
                ],
                timeout=15.0,
            )

        ok_bad, err_bad = gridcoin_rpc.create_poll(
            node, "survey", "Bad", 14, "Q?", "OnlyOneChoice", 2, 2, "https://example.org"
        )
        self.assertFalse(ok_bad)
        self.assertIn("2 semicolon-separated", err_bad)

    def test_tui_polls_tab_with_new_poll_hint_fits_bounds(self):
        cfg = {
            "nodes": [config_manager.default_node()],
            "log_lines": 4,
            "theme": {"preset": "Xed Cobalt"},
        }
        snap = {
            "online": True,
            "summary": {
                "chain": "main",
                "is_testnet": False,
                "blocks": 3500000,
                "headers": 3500000,
                "sync_pct": 100.0,
                "connections": 8,
                "balance": 1000.0,
                "stake": 0.0,
                "total": 1000.0,
                "lock_state": "staking",
                "lock_label": "Staking Only",
                "staking": True,
                "cpid": "abc123",
                "magnitude": 10.0,
                "pending_reward": 2.0,
                "beacon_status": "Active",
            },
            "polls": [
                {
                    "id": "p1",
                    "title": "Sample Poll",
                    "result_summary": "▸ Yes (80%)",
                    "votes": 42,
                    "expiration": "01-15-2027 12:00:00",
                    "expired": False,
                }
            ],
            "log_entries": [],
        }
        for tw, th in ((76, 20), (80, 24), (120, 32)):
            frame = terminal_views.build_dashboard(cfg, 0, 4, 0, snap, term_width=tw, term_height=th)
            lines = frame.splitlines()
            self.assertLessEqual(len(lines), th)
            for ln in lines:
                self.assertEqual(terminal_box.visible_len(ln), tw)
            self.assertIn("N: New Poll", terminal_box.strip_ansi(frame))


if __name__ == "__main__":
    unittest.main()
