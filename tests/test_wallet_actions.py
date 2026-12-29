"""Unit tests for core.wallet_actions (security redaction, validation, RPC parameter mapping)."""

import unittest
from unittest import mock

from core import wallet_actions


class TestWalletActions(unittest.TestCase):
    def setUp(self):
        self.node = {"name": "TestNode", "host": "127.0.0.1", "rpc_port": 15715}

    def test_unlock_wallet_validation_and_secret_redaction(self):
        ok, msg = wallet_actions.unlock_wallet(self.node, "", 300, True)
        self.assertFalse(ok)
        self.assertIn("empty", msg.lower())

        ok, msg = wallet_actions.unlock_wallet(self.node, "MyPass123", 0, True)
        self.assertFalse(ok)

        with mock.patch("core.gridcoin_rpc.rpc_call", side_effect=RuntimeError("bad passphrase MyPass123")) as m:
            ok, msg = wallet_actions.unlock_wallet(self.node, "MyPass123", 999_999_999, True)
            self.assertFalse(ok)
            self.assertNotIn("MyPass123", msg)
            self.assertIn("***REDACTED***", msg)
            # Timeout clamped to MAX_UNLOCK_SECONDS
            args = m.call_args[0]
            self.assertEqual(args[1], "walletpassphrase")
            self.assertEqual(args[2], ["MyPass123", wallet_actions.MAX_UNLOCK_SECONDS, True])

        with mock.patch("core.gridcoin_rpc.rpc_call", return_value=None) as m:
            ok, msg = wallet_actions.unlock_wallet(self.node, "MyPass123", 300, False)
            self.assertTrue(ok)
            self.assertIn("Full", msg)
            self.assertEqual(m.call_args[0][2], ["MyPass123", 300, False])

    def test_lock_wallet(self):
        with mock.patch("core.gridcoin_rpc.rpc_call", return_value=None) as m:
            ok, msg = wallet_actions.lock_wallet(self.node)
            self.assertTrue(ok)
            self.assertIn("locked", msg.lower())
            self.assertEqual(m.call_args[0][1], "walletlock")

    def test_receive_and_generate_address(self):
        sample = [
            {"address": "SD1testaddr1", "label": "main", "amount": 42.5, "confirmations": 10},
            {"address": "SD1testaddr2", "account": "mining", "amount": 0.0, "confirmations": 0},
        ]
        with mock.patch("core.gridcoin_rpc.rpc_call", return_value=sample):
            addrs, err = wallet_actions.list_receive_addresses(self.node)
            self.assertEqual(err, "")
            self.assertEqual(len(addrs), 2)
            self.assertEqual(addrs[0]["label"], "main")
            self.assertEqual(addrs[1]["label"], "mining")

        with mock.patch("core.gridcoin_rpc.rpc_call", return_value="SD1newaddr") as m:
            ok, addr = wallet_actions.generate_new_address(self.node, "savings")
            self.assertTrue(ok)
            self.assertEqual(addr, "SD1newaddr")
            self.assertEqual(m.call_args[0][2], ["savings"])

    def test_validate_and_send_grc(self):
        with mock.patch("core.gridcoin_rpc.rpc_call", return_value={"isvalid": True}):
            ok, err, _info = wallet_actions.validate_address(self.node, "SD1valid")
            self.assertTrue(ok)
            self.assertEqual(err, "")

        with mock.patch("core.gridcoin_rpc.rpc_call", return_value={"isvalid": False}):
            ok, err, _info = wallet_actions.validate_address(self.node, "bad")
            self.assertFalse(ok)
            self.assertIn("Invalid", err)

        ok, msg = wallet_actions.send_grc(self.node, "SD1valid", -5)
        self.assertFalse(ok)

        with mock.patch("core.gridcoin_rpc.rpc_call", return_value="deadbeef" * 8) as m:
            ok, txid = wallet_actions.send_grc(self.node, "SD1valid", 12.345678912, comment="test", comment_to="alice")
            self.assertTrue(ok)
            self.assertEqual(txid, "deadbeef" * 8)
            self.assertEqual(m.call_args[0][1], "sendtoaddress")
            self.assertEqual(m.call_args[0][2], ["SD1valid", 12.34567891, "test", "alice"])

    def test_beacon_and_backup(self):
        with mock.patch("core.gridcoin_rpc.rpc_call", return_value={"active": [{"cpid": "abc"}]}):
            data, err = wallet_actions.get_beacon_status(self.node)
            self.assertEqual(err, "")
            self.assertIn("active", data)

        headline, kind, sections = wallet_actions.format_beacon_details({
            "active": [{"cpid": "abc123", "address": "SAddr1", "renewable": True, "expired": False}],
            "pending": [],
        })
        self.assertEqual(kind, "ok")
        self.assertIn("Active", headline)
        self.assertEqual(len(sections), 1)
        keys = [k for k, _v, _c in sections[0][1]]
        self.assertIn("CPID", keys)
        self.assertIn("Renewable", keys)

        h_empty, k_empty, s_empty = wallet_actions.format_beacon_details({"active": [], "pending": []})
        self.assertEqual(k_empty, "muted")
        self.assertEqual(s_empty, [])
        self.assertIn("No active", h_empty)

        with mock.patch("core.gridcoin_rpc.rpc_call", return_value={"result": "SUCCESS"}) as m:
            ok, res = wallet_actions.advertise_beacon(self.node)
            self.assertTrue(ok)
            self.assertEqual(m.call_args[0][1], "advertisebeacon")
            self.assertEqual(m.call_args[0][2], [])

        with mock.patch("core.gridcoin_rpc.rpc_call", return_value={"result": True}) as m:
            ok, res = wallet_actions.backup_wallet(self.node)
            self.assertTrue(ok)
            self.assertEqual(m.call_args[0][1], "backupwallet")
            self.assertEqual(m.call_args[0][2], [])

    def test_poll_results_and_vote(self):
        from core import gridcoin_rpc
        with mock.patch("core.gridcoin_rpc.rpc_call", return_value={"poll_expired": False, "votes": 10}) as m:
            res, err = gridcoin_rpc.get_poll_results(self.node, "a" * 64)
            self.assertEqual(err, "")
            self.assertEqual(res["votes"], 10)
            self.assertEqual(m.call_args[0][1], "getpollresults")

        ok, msg = gridcoin_rpc.vote_poll(self.node, "a" * 64, [])
        self.assertFalse(ok)

        with mock.patch("core.gridcoin_rpc.rpc_call", return_value={"vote_txid": "b" * 64}) as m:
            ok, res = gridcoin_rpc.vote_poll(self.node, "a" * 64, [0, 2])
            self.assertTrue(ok)
            self.assertEqual(m.call_args[0][1], "votebyid")
            self.assertEqual(m.call_args[0][2], ["a" * 64, 0, 2])

        poll_entry = gridcoin_rpc.normalize_polls([{"id": "d" * 64, "title": "Finished Poll", "votes": 12}])[0]
        gridcoin_rpc.apply_poll_result_to_entry(
            poll_entry,
            {"poll_expired": True, "top_choice": "Yes", "poll_results_validated": True, "vote_percent_avw": 44.2, "votes": 50},
        )
        self.assertTrue(poll_entry["expired"])
        self.assertIn("✓ Yes", poll_entry["result_summary"])
        self.assertEqual(poll_entry["votes"], 50)

        no_q = gridcoin_rpc.normalize_polls([{"id": "e" * 64, "title": "Low Turnout"}])[0]
        gridcoin_rpc.apply_poll_result_to_entry(
            no_q,
            {"poll_expired": True, "top_choice": "Yes", "poll_results_validated": False, "vote_percent_avw": 5.0},
        )
        self.assertIn("No quorum", no_q["result_summary"])


if __name__ == "__main__":
    unittest.main()
