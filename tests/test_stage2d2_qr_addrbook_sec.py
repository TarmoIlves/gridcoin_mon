"""Unit tests for Stage 2D-2 + Testnet CLIENT block column:
- Pure-stdlib ISO/IEC 18004 QR Code encoder & Unicode renderer
- Address Book CRUD, network filtering & transaction label enrichment
- Wallet Security (change_passphrase / encrypt_wallet redaction) & Sign/Verify Message
- Mandatory ORG + CLIENT columns on Testnet blocks across 76x20, 80x24, 120x32
"""

import os
import tempfile
import unittest
from unittest import mock

from cli import terminal_box, terminal_views
from core import address_book, config_manager, qrcode_gen, wallet_actions


class TestPureStdlibQrCode(unittest.TestCase):
    def test_format_info_matches_iso_18004_level_l_table(self):
        expected = [0x77C4, 0x72F3, 0x7DAA, 0x789D, 0x662F, 0x6318, 0x6C41, 0x6976]
        for mask_id, want in enumerate(expected):
            self.assertEqual(qrcode_gen._format_info_bits(mask_id), want)

    def test_encode_versions_finders_and_unicode_render(self):
        # V1 (<= 17 bytes) -> 21x21
        m1 = qrcode_gen.encode_qr("HELLO")
        self.assertEqual(len(m1), 21)
        self.assertTrue(all(len(row) == 21 for row in m1))

        # Standard Gridcoin address (34 chars -> V3 = 29x29)
        addr = "S123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
        m3 = qrcode_gen.encode_qr(addr)
        self.assertEqual(len(m3), 29)
        # Check top-left 7x7 finder outer ring & 3x3 center
        for i in range(7):
            self.assertTrue(m3[0][i])
            self.assertTrue(m3[6][i])
            self.assertTrue(m3[i][0])
            self.assertTrue(m3[i][6])
        self.assertTrue(m3[3][3])
        # Dark module at (4*3+9, 8) = (21, 8)
        self.assertTrue(m3[21][8])

        # Long Post-Quantum / payment URI payload (120 bytes -> V6 = 41x41, 2 RS blocks)
        m6 = qrcode_gen.encode_qr("gridcoin:" + "A" * 111)
        self.assertEqual(len(m6), 41)

        uni = qrcode_gen.render_qr_unicode(m3, quiet=2, invert=True)
        lines = uni.splitlines()
        self.assertTrue(len(lines) >= 16)
        self.assertEqual(len(set(len(ln) for ln in lines)), 1)
        self.assertTrue(all(ch in "▀▄█ " for ln in lines for ch in ln))

        with self.assertRaises(ValueError):
            qrcode_gen.encode_qr("")
        with self.assertRaises(ValueError):
            qrcode_gen.encode_qr("X" * 150)


class TestAddressBook(unittest.TestCase):
    def test_crud_network_filter_and_tx_enrichment(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_path = os.path.join(td, "config.json")
            cfg = {"nodes": [config_manager.default_node()], "address_book": []}
            with mock.patch.object(config_manager, "CONFIG_FILE", cfg_path):
                ok, _ = address_book.upsert_contact(cfg, "Cold Storage", "SMainAddr1", network="mainnet")
                self.assertTrue(ok)
                ok, _ = address_book.upsert_contact(cfg, "Test Rig", "mTestAddr1", network="testnet")
                self.assertTrue(ok)
                ok, _ = address_book.upsert_contact(cfg, "Shared", "SAnyAddr1", network="any")
                self.assertTrue(ok)

                main_list = address_book.list_contacts(cfg, is_testnet=False)
                self.assertEqual([c["label"] for c in main_list], ["Cold Storage", "Shared"])
                test_list = address_book.list_contacts(cfg, is_testnet=True)
                self.assertEqual([c["label"] for c in test_list], ["Shared", "Test Rig"])

                txs = [
                    {"address": "SMainAddr1", "label": ""},
                    {"address": "SMainAddr1", "label": "DaemonLabel"},
                    {"address": "SUnknown", "label": ""},
                ]
                enriched = address_book.enrich_transactions_with_labels(txs, cfg)
                self.assertEqual(enriched[0]["label"], "Cold Storage")
                self.assertEqual(enriched[1]["label"], "DaemonLabel")
                self.assertEqual(enriched[2]["label"], "")
                # Original dict untouched
                self.assertEqual(txs[0]["label"], "")

                ok_del, _ = address_book.delete_contact(cfg, "SMainAddr1")
                self.assertTrue(ok_del)
                self.assertEqual(len(address_book.list_contacts(cfg)), 2)

    def test_tx_inspector_saves_address_to_address_book(self):
        from cli import terminal_dialogs

        with tempfile.TemporaryDirectory() as td:
            cfg_path = os.path.join(td, "config.json")
            cfg = {"nodes": [config_manager.default_node()], "address_book": []}
            tx = {"txid": "a" * 64, "address": "SOutgoingAddr99", "label": "", "type": "Sent", "amount": -25.0}
            with mock.patch.object(config_manager, "CONFIG_FILE", cfg_path), \
                 mock.patch("builtins.input", side_effect=["a", "Yesterday Recipient", "mainnet", "test note", ""]), \
                 mock.patch("builtins.print"):
                msg = terminal_dialogs.show_detail_inspector("Tx", tx, cfg=cfg, is_testnet=False)
            self.assertIn("Added", msg)
            contacts = address_book.list_contacts(cfg)
            self.assertEqual(len(contacts), 1)
            self.assertEqual(contacts[0]["address"], "SOutgoingAddr99")
            self.assertEqual(contacts[0]["label"], "Yesterday Recipient")


class TestWalletSecurityAndSignVerify(unittest.TestCase):
    def test_change_passphrase_and_encrypt_wallet_redaction(self):
        node = config_manager.default_node()
        with mock.patch("core.gridcoin_rpc.rpc_call", side_effect=RuntimeError("Bad OldSecret123 NewSecret456")):
            ok, err = wallet_actions.change_passphrase(node, "OldSecret123", "NewSecret456")
            self.assertFalse(ok)
            self.assertNotIn("OldSecret123", err)
            self.assertNotIn("NewSecret456", err)
            self.assertIn("***REDACTED***", err)

        ok_short, err_short = wallet_actions.encrypt_wallet(node, "1234")
        self.assertFalse(ok_short)
        self.assertIn("8 characters", err_short)

        with mock.patch("core.gridcoin_rpc.rpc_call", side_effect=RuntimeError("Fail SuperPass999")):
            ok_e, err_e = wallet_actions.encrypt_wallet(node, "SuperPass999")
            self.assertFalse(ok_e)
            self.assertNotIn("SuperPass999", err_e)

    def test_sign_and_verify_message_uses_validateaddress(self):
        node = config_manager.default_node()
        with mock.patch(
            "core.gridcoin_rpc.rpc_call",
            side_effect=[{"isvalid": True, "ismine": True}, "SIG_BASE64_ABC"],
        ) as m_rpc:
            ok, sig = wallet_actions.sign_message(node, "SAddr1", "Hello Gridcoin")
            self.assertTrue(ok)
            self.assertEqual(sig, "SIG_BASE64_ABC")
            self.assertEqual(m_rpc.call_args_list[0].args[1], "validateaddress")
            self.assertEqual(m_rpc.call_args_list[1].args[1], "signmessage")

        with mock.patch("core.gridcoin_rpc.rpc_call", return_value=True):
            ok_v, valid = wallet_actions.verify_message(node, "SAddr1", "SIG_BASE64_ABC", "Hello Gridcoin")
            self.assertTrue(ok_v)
            self.assertTrue(valid)


class TestTestnetClientVersionColumn(unittest.TestCase):
    def test_testnet_blocks_show_mandatory_org_and_client_columns(self):
        cfg = {
            "nodes": [config_manager.default_node("Testnet", "127.0.0.1")],
            "log_lines": 4,
            "theme": {"preset": "Xed Cobalt"},
        }
        snap = {
            "online": True,
            "summary": {
                "chain": "test",
                "is_testnet": True,
                "blocks": 3378416,
                "headers": 3378416,
                "sync_pct": 100.0,
                "connections": 4,
                "balance": 500.0,
                "stake": 0.0,
                "total": 500.0,
                "lock_state": "staking",
                "lock_label": "Staking Only",
                "staking": True,
                "cpid": "abc123",
                "magnitude": 10.0,
                "pending_reward": 2.0,
                "beacon_status": "Active",
            },
            "blocks": [
                {
                    "height": 3378416,
                    "time": 1798528000,
                    "type": "PoS",
                    "tx_count": 2,
                    "difficulty": 0.012,
                    "mint": 10.0,
                    "organization": "TarmoIlves-old~AMD",
                    "client_version": "5.5.3.3-dev",
                    "cpid": "abc123",
                    "magnitude": 10.0,
                    "hash_short": "0000ab…cd12",
                }
            ],
            "log_entries": [],
        }

        for tw, th in ((76, 20), (80, 24), (120, 32)):
            frame = terminal_views.build_dashboard(cfg, 0, 0, 0, snap, term_width=tw, term_height=th)
            lines = frame.splitlines()
            self.assertLessEqual(len(lines), th)
            for ln in lines:
                self.assertEqual(terminal_box.visible_len(ln), tw)
            plain = terminal_box.strip_ansi(frame)
            self.assertIn("ORG", plain)
            self.assertIn("CLIENT", plain)
            self.assertIn("5.5.3.3", plain)


if __name__ == "__main__":
    unittest.main()
