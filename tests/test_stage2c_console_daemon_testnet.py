"""Unit tests for Stage 2C: RPC Console, Daemon Info/Update Check, and Testnet INI/UI."""

import os
import tempfile
import unittest
from unittest.mock import patch

from cli import terminal_box, terminal_views
from core import config_manager, daemon_update, gridcoin_rpc, rpc_console


class TestRpcConsole(unittest.TestCase):
    def test_parse_and_coerce_arguments(self):
        method, params, secrets = rpc_console.parse_rpc_command('getblock "0000abcdef" true 10 2.5 [1,2]')
        self.assertEqual(method, "getblock")
        self.assertEqual(params, ["0000abcdef", True, 10, 2.5, [1, 2]])
        self.assertEqual(secrets, [])

        with self.assertRaises(ValueError):
            rpc_console.parse_rpc_command("   ")
        with self.assertRaises(ValueError):
            rpc_console.parse_rpc_command('getblock "unclosed')

    def test_sensitive_command_redaction_including_pr3693_alerts(self):
        for cmd in (
            "walletpassphrase SuperSecret99 600 true",
            "walletpassphrasechange OldPass123 NewPass456",
            "encryptwallet TopSecretPass",
            "importprivkey 5HueCGU8rMjxEXxiPuD5BDku4MkFqeZyd4dZ1jvhTVqvbTLvyTJ",
            "sendalert SecretAlertKey 1 2",
            "sendalert2 AnotherAlertKey payload",
        ):
            safe = rpc_console.format_command_for_history(cmd)
            self.assertIn("***REDACTED***", safe)
            self.assertNotIn("Secret", safe)
            self.assertNotIn("NewPass456", safe)
            self.assertNotIn("5HueCGU8", safe)

        # dumpprivkey hides raw private key output in console
        with patch.object(gridcoin_rpc, "rpc_call", return_value="5HueCGU8rMjxEXxiPuD5BDku4MkFqeZyd4dZ1jvhTVqvbTLvyTJ"):
            res = rpc_console.execute_rpc_command({"host": "127.0.0.1"}, "dumpprivkey Saddr123")
        self.assertTrue(res["ok"])
        self.assertTrue(res["redacted"])
        self.assertNotIn("5HueCGU8", res["output"])
        self.assertIn("REDACTED", res["output"])

        # Secrets inside RPC errors are also redacted
        with patch.object(gridcoin_rpc, "rpc_call", side_effect=RuntimeError("Bad pass MyPass999")):
            res_err = rpc_console.execute_rpc_command({"host": "127.0.0.1"}, "walletpassphrase MyPass999 60 true")
        self.assertFalse(res_err["ok"])
        self.assertNotIn("MyPass999", res_err["output"])


class TestDaemonUpdateCheck(unittest.TestCase):
    def test_version_parsing_and_dev_detection(self):
        v1 = daemon_update.parse_daemon_version("/Gridcoin:5.5.0.0/")
        self.assertEqual(v1["tuple"], (5, 5, 0, 0))
        self.assertEqual(v1["version_str"], "5.5.0.0")
        self.assertFalse(v1["is_dev_build"])

        v_num = daemon_update.parse_daemon_version("", 5040900)
        self.assertEqual(v_num["tuple"], (5, 4, 9, 0))

        v_dev = daemon_update.parse_daemon_version("/Gridcoin:5.5.1.0-g1234abcd-dirty/")
        self.assertEqual(v_dev["tuple"], (5, 5, 1, 0))
        self.assertTrue(v_dev["is_dev_build"])

        # Gridcoin 5.5 getnetworkinfo puts FormatFullVersion() in 'version' (no 'subversion' key)
        v_gc55 = daemon_update.parse_daemon_version("", "v5.5.2.0-unk")
        self.assertEqual(v_gc55["tuple"], (5, 5, 2, 0))
        self.assertEqual(v_gc55["version_str"], "5.5.2.0")
        self.assertFalse(v_gc55["is_dev_build"])

    def test_mandatory_vs_leisure_and_testnet_no_false_alarm(self):
        self.assertEqual(daemon_update.classify_release_urgency("5.5.1.0", "5.5.1.0 Mandatory Release", ""), "mandatory")
        self.assertEqual(daemon_update.classify_release_urgency("5.5.1.0", "5.5.1.0 Leisure Release", ""), "leisure")

        rel_mand = {
            "ok": True,
            "version_str": "5.6.0.0",
            "version_tuple": (5, 6, 0, 0),
            "urgency": "mandatory",
            "name": "5.6.0.0 Mandatory",
            "url": "https://github.com/gridcoin-community/Gridcoin-Research/releases/tag/5.6.0.0",
        }
        c_mand = daemon_update.compare_daemon_to_release({"subversion": "Gridcoin:5.5.0.0", "chain": "main"}, rel_mand)
        self.assertEqual(c_mand["status"], "mandatory_update")
        self.assertTrue(c_mand["update_available"])

        c_ok = daemon_update.compare_daemon_to_release({"subversion": "Gridcoin:5.6.0.0", "chain": "main"}, rel_mand)
        self.assertEqual(c_ok["status"], "up_to_date")
        self.assertFalse(c_ok["update_available"])

        # Testnet source-compiled build must NOT trigger false mandatory/leisure update alarms
        c_test = daemon_update.compare_daemon_to_release(
            {"subversion": "Gridcoin:5.5.0.0-gdeadbeef-dirty", "chain": "test", "is_testnet": True},
            rel_mand,
        )
        self.assertEqual(c_test["status"], "dev_build")
        self.assertFalse(c_test["update_available"])


class TestTestnetConfAndTui(unittest.TestCase):
    def test_ini_section_aware_gridcoin_conf_parser(self):
        conf = """
server=1
rpcuser=global_user
rpcpassword=global_pass
rpcport=9335

[main]
rpcuser=main_user
rpcpassword=main_pass

[test]
rpcuser=test_user
rpcpassword=test_pass
rpcport=25715
"""
        main_kv = config_manager.parse_gridcoin_conf_text(conf, network="mainnet")
        test_kv = config_manager.parse_gridcoin_conf_text(conf, network="testnet")
        self.assertEqual(main_kv["rpcuser"], "main_user")
        self.assertEqual(main_kv["rpcpassword"], "main_pass")
        self.assertEqual(main_kv["rpcport"], "9335")
        self.assertEqual(test_kv["rpcuser"], "test_user")
        self.assertEqual(test_kv["rpcpassword"], "test_pass")
        self.assertEqual(test_kv["rpcport"], "25715")

    def test_local_shared_datadir_testnet_auth_and_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "testnet"), exist_ok=True)
            with open(os.path.join(tmp, "gridcoinresearch.conf"), "w", encoding="utf-8") as f:
                f.write("rpcuser=main_u\nrpcpassword=main_p\n[test]\nrpcuser=test_u\nrpcpassword=test_p\n")
            with open(os.path.join(tmp, "testnet", "debug.log"), "w", encoding="utf-8") as f:
                f.write("2026-12-29T06:00:00Z Testnet daemon started\n")

            node_test = {"host": "127.0.0.1", "network": "testnet", "data_dir": tmp, "rpc_port": 25715}
            u, p, src = gridcoin_rpc.read_local_rpc_auth(node_test)
            self.assertEqual((u, p, src), ("test_u", "test_p", "gridcoinresearch.conf"))

            logs = gridcoin_rpc.read_local_debug_log(node_test, max_lines=20)
            self.assertEqual(len(logs), 1)
            self.assertIn("Testnet daemon started", logs[0])

    def test_tui_testnet_badge_and_daemon_update_banner_fit_strict_bounds(self):
        cfg = config_manager.load_config(path="/nonexistent_stage2c.json")
        cfg["nodes"][0]["network"] = "testnet"
        snap = {
            "online": True,
            "summary": {
                "chain": "test",
                "is_testnet": True,
                "blocks": 123456,
                "headers": 123456,
                "sync_pct": 100.0,
                "syncing": False,
                "connections": 8,
                "subversion": "Gridcoin:5.5.0.0",
                "uptime": 90061,
                "uptime_str": "1d 1h",
                "balance": 1000.0,
                "stake": 0.0,
                "unconfirmed": 0.0,
                "immature": 0.0,
                "total": 1000.0,
                "pending_reward": 12.5,
                "lock_state": "staking",
                "lock_label": "Staking Only",
                "staking": True,
                "difficulty": 0.123,
                "weight": 1000.0,
                "net_weight": 50000.0,
                "expected_time": 3600,
                "cpid": "abcdef1234567890",
                "magnitude": 42.5,
                "beacon_status": "Active",
                "warnings": "",
            },
            "blocks": [
                gridcoin_rpc._extract_block_entry({
                    "height": 123456,
                    "time": 1767000000,
                    "flags": "proof-of-stake",
                    "difficulty": 0.123,
                    "mint": 10.0,
                    "tx": ["tx1", "tx2"],
                    "hash": "0000abcdef1234567890abcdef1234567890",
                    "claim": {
                        "mining_id": "abcdef1234567890",
                        "magnitude": 42.5,
                        "research_subsidy": 1.25,
                        "organization": "TarmoIlves-old~AMD",
                        "client_version": "5.5.3.0-dev",
                    },
                })
            ],
            "log_entries": [],
            "log_error": "",
        }
        upd = {
            "status": "mandatory_update",
            "update_available": True,
            "summary_line": "MANDATORY Gridcoin daemon upgrade: v5.6.0.0 available (running v5.5.0.0)",
        }
        for tw, th in ((76, 20), (80, 24), (120, 32)):
            frame = terminal_views.build_dashboard(
                cfg, 0, 0, 0, snap, daemon_update_info=upd, term_width=tw, term_height=th
            )
            lines = frame.splitlines()
            self.assertLessEqual(len(lines), th, f"TUI overflowed height {th}: {len(lines)} lines")
            widths = {terminal_box.visible_len(ln) for ln in lines}
            self.assertEqual(widths, {tw}, f"Misaligned widths at {tw}x{th}: {widths}")
            self.assertIn("TESTNET", frame)
            self.assertIn("tGRC", frame)
            self.assertIn("ORG", frame)
            self.assertIn("TarmoIlves", frame)
            self.assertIn("MANDATORY", frame)


if __name__ == "__main__":
    unittest.main()
