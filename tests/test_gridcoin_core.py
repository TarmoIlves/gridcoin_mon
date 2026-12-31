"""Unit tests for gridcoin_mon core, security invariants, RPC parsing, launcher, and TUI rendering."""

import os
import stat
import sys
import tempfile
import unittest

from cli.terminal_box import visible_len
from cli.terminal_views import build_dashboard
from core import config_manager, gridcoin_rpc, launcher, ssh_remote, ssh_tunnel


class TestConfigAndSecurity(unittest.TestCase):
    def test_atomic_write_and_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = os.path.join(tmp, "sec_cfg")
            cfg_file = os.path.join(cfg_dir, "config.json")
            cfg = config_manager.load_config(cfg_file)
            cfg["nodes"].append(config_manager.normalize_node({
                "name": "Server",
                "host": "192.168.1.50",
                "network": "testnet",
                "ssh_user": "tarmo",
            }))
            config_manager.save_config(cfg, cfg_file)
            loaded = config_manager.load_config(cfg_file)
            self.assertEqual(len(loaded["nodes"]), 2)
            self.assertEqual(loaded["nodes"][1]["rpc_port"], 25715)
            if sys.platform != "win32":
                self.assertEqual(stat.S_IMODE(os.stat(cfg_dir).st_mode), 0o700)
                self.assertEqual(stat.S_IMODE(os.stat(cfg_file).st_mode), 0o600)

    def test_redact_secrets(self):
        raw = (
            '__cookie__:deadbeef123456 rpcpassword=MySecretPass '
            'Authorization: Basic dXNlcjpwYXNz walletpassphrase MyWalletSecret 60'
        )
        red = config_manager.redact_secrets(raw, extra_secrets=["ExtraPass99"])
        self.assertNotIn("deadbeef123456", red)
        self.assertNotIn("MySecretPass", red)
        self.assertNotIn("dXNlcjpwYXNz", red)
        self.assertNotIn("MyWalletSecret", red)

    def test_ssh_validation_blocks_option_injection(self):
        with self.assertRaises(ValueError):
            ssh_remote.validate_ssh_host("-oProxyCommand=id")
        with self.assertRaises(ValueError):
            ssh_remote.validate_ssh_user("-root")
        with self.assertRaises(ValueError):
            ssh_remote.validate_ssh_jump("-Jevil")
        with self.assertRaises(ValueError):
            ssh_remote.validate_ssh_port(70000)

    def test_tunnel_command_includes_separator_and_jump(self):
        cmd = ssh_tunnel.build_tunnel_command(
            "10.0.0.5", 15715, 45678, ssh_user="tarmo", ssh_port=2222, ssh_jump="bastion.example.com"
        )
        self.assertIn("--", cmd)
        self.assertIn("-J", cmd)
        self.assertIn("127.0.0.1:45678:127.0.0.1:15715", cmd)
        self.assertEqual(cmd[-1], "tarmo@10.0.0.5")

    def test_direct_non_loopback_http_rpc_blocked(self):
        with self.assertRaises(ValueError):
            gridcoin_rpc._http_json_rpc("192.168.1.50", 15715, "u", "p", {"method": "getinfo"})

    def test_default_gridcoin_official_theme(self):
        from core import themes
        self.assertEqual(themes.DEFAULT_THEME_NAME, "Gridcoin")
        self.assertIn("Gridcoin", themes.PRESET_THEMES)
        self.assertIn("Xed Cobalt", themes.PRESET_THEMES)
        self.assertEqual(config_manager.DEFAULT_CONFIG["theme"]["preset"], "Gridcoin")
        self.assertEqual(themes.resolve_theme({}), themes.PRESET_THEMES["Gridcoin"])
        self.assertEqual(
            themes.resolve_theme({"theme": {"preset": "Xed Cobalt"}}),
            themes.PRESET_THEMES["Xed Cobalt"],
        )


class TestGridcoinRpcAndLogs(unittest.TestCase):
    def test_local_cookie_and_conf_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            cookie_f = os.path.join(tmp, ".cookie")
            with open(cookie_f, "w", encoding="utf-8") as f:
                f.write("__cookie__:abc123token\n")
            u, p, src = gridcoin_rpc.read_local_rpc_auth({"host": "127.0.0.1", "data_dir": tmp})
            self.assertEqual((u, p, src), ("__cookie__", "abc123token", ".cookie"))

            os.unlink(cookie_f)
            with open(os.path.join(tmp, "gridcoinresearch.conf"), "w", encoding="utf-8") as f:
                f.write("rpcuser=grcuser\nrpcpassword=grcpass\n")
            u2, p2, src2 = gridcoin_rpc.read_local_rpc_auth({"host": "127.0.0.1", "data_dir": tmp})
            self.assertEqual((u2, p2, src2), ("grcuser", "grcpass", "gridcoinresearch.conf"))

    def test_block_tx_peer_and_summary_normalization(self):
        blk = gridcoin_rpc._extract_block_entry({
            "height": 3456789,
            "time": 1735300000,
            "flags": "proof-of-stake",
            "tx": ["tx1", "tx2"],
            "difficulty": 12.3456,
            "mint": 10.5,
            "hash": "000000abcdef1234567890fedcba",
            "claim": {
                "mining_id": "a1b2c3d4e5f600001111",
                "magnitude": 125.5,
                "research_subsidy": 14.25,
                "quorum_hash": "abcd1234",
            },
        })
        self.assertEqual(blk["type"], "Superblock")
        self.assertEqual(blk["tx_count"], 2)
        self.assertTrue(blk["is_superblock"])
        self.assertEqual(blk["cpid"], "a1b2c3d4e5f600001111")
        self.assertAlmostEqual(blk["magnitude"], 125.5)
        self.assertAlmostEqual(blk["research_subsidy"], 14.25)

        txs = gridcoin_rpc.normalize_transactions([
            {"time": 1735300000, "category": "stake", "amount": 10.0, "confirmations": 12, "txid": "a" * 64},
            {"time": 1735300100, "category": "send", "amount": -5.0, "confirmations": 2, "txid": "b" * 64},
        ])
        self.assertEqual(txs[0]["type"], "Sent")
        self.assertEqual(txs[1]["type"], "Staked")

        peers = gridcoin_rpc.normalize_peers([
            {"id": 1, "addr": "1.2.3.4:32749", "inbound": False, "subver": "/Gridcoin:5.5.3.0/", "pingtime": 0.045, "synced_blocks": 3456789}
        ])
        self.assertEqual(peers[0]["ping_ms"], 45.0)
        self.assertEqual(peers[0]["direction"], "Out")

        summary = gridcoin_rpc._build_summary(
            {"chain": "main", "blocks": 3456789, "headers": 3456789, "verificationprogress": 0.99999},
            {"balance": 1000.0, "stake": 50.0, "unconfirmed_balance": 0.0, "unlocked_until": 9999999999, "staking_only": True, "txcount": 42},
            {
                "staking": True,
                "difficulty": {"current": 14.5, "target": 14.2},
                "stakeweight": {"combined": 500000, "valuesum": 1050.0},
                "netstakingGRCvalue": 120000000.0,
                "expectedtime": 86400,
                "CPID": "abcdef1234567890",
                "current_magnitude": 88.5,
                "BoincRewardPending": 12.25,
                "researcher_status": "Eligible for Research Rewards",
            },
            {"connections": 8, "subversion": "/Gridcoin:5.5.3.0/"},
            {},
            {"active": [{"age": 14}]},
        )
        self.assertEqual(summary["lock_state"], "staking")
        self.assertEqual(summary["beacon_status"], "Active")
        self.assertAlmostEqual(summary["total"], 1050.0)
        self.assertAlmostEqual(summary["magnitude"], 88.5)
        self.assertAlmostEqual(summary["pending_reward"], 12.25)
        self.assertAlmostEqual(summary["difficulty"], 14.5)
        self.assertAlmostEqual(summary["weight"], 1050.0)

    def test_debug_log_severity_filter_and_redaction(self):
        lines = [
            "2026-12-28T07:00:01Z ERROR: Invalid block detected",
            "2026-12-28T07:00:02Z Warning: peer misbehaving",
            "2026-12-28T07:00:03Z CreateNewBlock: Staked successfully",
            "2026-12-28T07:00:04Z Info line with rpcpassword=TopSecret123",
        ]
        entries = gridcoin_rpc.parse_debug_log_lines(lines)
        self.assertEqual([e["severity"] for e in entries], ["error", "warn", "ok", "info"])
        self.assertNotIn("TopSecret123", entries[3]["body"])
        self.assertEqual(len(gridcoin_rpc.filter_log_entries(entries, "error")), 1)
        self.assertEqual(len(gridcoin_rpc.filter_log_entries(entries, "warn_err")), 2)
        self.assertEqual(len(gridcoin_rpc.filter_log_entries(entries, "all", "staked")), 1)


class TestLauncherAndTuiRendering(unittest.TestCase):
    def test_launcher_frontend_selection(self):
        self.assertEqual(launcher.select_frontend(["--version"])[0], "version")
        self.assertEqual(launcher.select_frontend(["--tui"], env={"DISPLAY": ":0"}, gtk_available=True)[0], "tui")
        self.assertEqual(launcher.select_frontend([], env={"DISPLAY": ":0"}, platform_name="linux", gtk_available=True)[0], "gtk")
        self.assertEqual(launcher.select_frontend([], env={}, platform_name="linux", gtk_available=True)[0], "tui")

    def test_tui_dashboard_alignment_across_widths(self):
        cfg = config_manager.load_config("/nonexistent/path/config.json")
        snap = {
            "online": True,
            "summary": gridcoin_rpc._build_summary(
                {"chain": "main", "blocks": 3456789, "headers": 3456789, "verificationprogress": 1.0},
                {"balance": 1234.5, "stake": 0.0, "unlocked_until": 0, "txcount": 5},
                {"staking": False, "reason-not-staking": "Wallet locked", "difficulty": 10.2},
                {"connections": 8, "subversion": "/Gridcoin:5.5.3.0/"},
                {"CPID": "INVESTOR", "magnitude": 0.0},
                {},
            ),
            "blocks": [gridcoin_rpc._extract_block_entry({"height": 3456789, "time": 1735300000, "mint": 10.0, "hash": "0" * 64})],
            "transactions": gridcoin_rpc.normalize_transactions([{"time": 1735300000, "category": "stake", "amount": 10.0, "confirmations": 5, "txid": "a" * 64}]),
            "peers": gridcoin_rpc.normalize_peers([{"addr": "1.2.3.4:32749", "subver": "/Gridcoin:5.5.3.0/", "pingtime": 0.05, "synced_blocks": 3456789}]),
            "research": gridcoin_rpc.normalize_research_data(
                {"Superblock Age": 3600, "Superblock Block Number": 3456000, "Superblock Timestamp": "2026-12-28 06:00:00"},
                [{"project": "einstein@home", "rac": 12000.0, "magnitude": 60.0}, {"project": "total", "rac": 12000.0, "magnitude": 60.0}],
                {
                    "einstein@home": {"display_name": "Einstein@Home", "status": "Active", "display_url": "https://einsteinathome.org"},
                    "einstein_old": {"display_name": "Einstein@Home", "status": "Deleted", "display_url": "https://einsteinathome.org"},
                    "milkyway@home": {"display_name": "MilkyWay@Home", "status": "Automatically Greylisted", "display_url": "https://milkyway.cs.rpi.edu"},
                    "nfs_old": {"display_name": "NFS@Home", "status": "Deleted", "display_url": ""},
                    "nfs@home": {"display_name": "NFS@Home", "status": "Active", "display_url": "https://escatter11.fullerton.edu/nfs/"},
                },
            ),
            "polls": gridcoin_rpc.normalize_polls([
                {
                    "id": "c" * 64,
                    "title": "Whitelist Project X?",
                    "question": "Should we whitelist Project X?",
                    "poll_type": "Project",
                    "weight_type": "Balance and Magnitude",
                    "response_type": "Single Choice",
                    "expiration": "2027-01-15 00:00:00",
                    "votes": 42,
                    "choices": [{"id": 0, "label": "Yes"}, {"id": 1, "label": "No"}],
                }
            ]),
            "log_entries": gridcoin_rpc.parse_debug_log_lines(["2026-12-28T07:00:03Z Staked block"]),
            "log_error": "",
        }
        self.assertEqual(snap["research"]["projects"][0]["display_name"], "Einstein@Home")
        self.assertAlmostEqual(snap["research"]["projects"][0]["share_pct"], 100.0)
        self.assertEqual(snap["polls"][0]["votes"], 42)

        for width in (76, 100, 160):
            for height in (20, 24, 28, 40):
                for tab_idx in (0, 1, 2, 3, 4):
                    frame = build_dashboard(cfg, 0, tab_idx, 0, snap, term_width=width, term_height=height)
                    frame_lines = frame.splitlines()
                    self.assertLessEqual(len(frame_lines), height, f"Height overflow at {width}x{height}, tab={tab_idx}")
                    for line in frame_lines:
                        self.assertEqual(visible_len(line), width, f"Width mismatch at w={width}, tab={tab_idx}: {line!r}")

        # Verify log_lines=0 hides DEBUG.LOG cleanly
        cfg["log_lines"] = 0
        frame_no_log = build_dashboard(cfg, 0, 0, 0, snap, term_width=100, term_height=28)
        self.assertNotIn("DEBUG.LOG", frame_no_log)


if __name__ == "__main__":
    unittest.main()
