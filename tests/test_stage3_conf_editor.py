"""Unit tests for gridcoinresearch.conf editor & concurrent addnode health checker."""

import json
import os
import socket
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

from core import demo_data, gridcoin_conf, gridcoin_rpc, ssh_remote


SAMPLE_DUAL_CONF = """# Header comment preserved
server=1
rpcbind=127.0.0.1
rpcallowip=127.0.0.1

[main]
# Mainnet comment
email=user@example.com
staking=1
stakeefficiency=75
customflag=42
sidestake=S6AddrOld,5,Old Charity
addnode=node1.example.com
addnode=dead.example.invalid

[test]
# Testnet comment
org=OldTest~AMD
rpcport=25715
addnode=test1.example.com:32748
"""


class TestGridcoinConfEditorAndAddnodes(unittest.TestCase):
    def tearDown(self):
        demo_data.disable_demo_mode()

    def test_parse_and_merge_preserves_comments_unknown_keys_and_sections(self):
        parsed_main = gridcoin_conf.parse_conf_for_editor(SAMPLE_DUAL_CONF, network="mainnet")
        self.assertEqual(parsed_main["target_section"], "main")
        self.assertEqual(parsed_main["values"]["email"], "user@example.com")
        self.assertEqual(parsed_main["values"]["server"], "1")
        self.assertIn("server", parsed_main["inherited_global"])
        self.assertEqual(parsed_main["addnodes"], ["node1.example.com", "dead.example.invalid"])
        self.assertEqual(parsed_main["sidestakes"], ["S6AddrOld,5,Old Charity"])
        self.assertEqual(parsed_main["extra_options"], [("customflag", "42")])

        vals = dict(parsed_main["values"])
        vals["stakeefficiency"] = "92"
        vals["reservebalance"] = "100"
        merged = gridcoin_conf.merge_conf_text(
            SAMPLE_DUAL_CONF,
            vals,
            addnodes=["node1.example.com", "fresh.example.net:32749"],
            sidestakes=["S6AddrNew,10,Foundation"],
            network="mainnet",
        )
        # Comments, unknown keys, and [test] section must stay intact
        self.assertIn("# Header comment preserved", merged)
        self.assertIn("# Mainnet comment", merged)
        self.assertIn("customflag=42", merged)
        self.assertIn("# Testnet comment", merged)
        self.assertIn("org=OldTest~AMD", merged)
        self.assertIn("addnode=test1.example.com:32748", merged)
        # Updated [main] fields
        self.assertIn("stakeefficiency=92", merged)
        self.assertIn("reservebalance=100", merged)
        self.assertIn("addnode=fresh.example.net:32749", merged)
        self.assertNotIn("dead.example.invalid", merged)
        self.assertIn("sidestake=S6AddrNew,10,Foundation", merged)
        self.assertNotIn("S6AddrOld", merged)
        # Unchanged global key should not be duplicated into [main]
        self.assertEqual(merged.count("server=1"), 1)

        # Now edit [test] and verify [main] stays intact
        parsed_test = gridcoin_conf.parse_conf_for_editor(merged, network="testnet")
        self.assertEqual(parsed_test["target_section"], "test")
        tvals = dict(parsed_test["values"])
        tvals["org"] = "NewTest~Zen5"
        merged2 = gridcoin_conf.merge_conf_text(
            merged,
            tvals,
            addnodes=["test2.example.com:32748"],
            sidestakes=[],
            network="testnet",
        )
        self.assertIn("org=NewTest~Zen5", merged2)
        self.assertIn("addnode=test2.example.com:32748", merged2)
        self.assertNotIn("addnode=test1.example.com:32748", merged2)
        self.assertIn("stakeefficiency=92", merged2)
        self.assertIn("addnode=fresh.example.net:32749", merged2)

    def test_validation_rejects_bad_types_and_newlines(self):
        with self.assertRaises(ValueError):
            gridcoin_conf.merge_conf_text("", {"rpcport": "not_an_int"})
        with self.assertRaises(ValueError):
            gridcoin_conf.merge_conf_text("", {"stakeefficiency": "abc"})
        with self.assertRaises(ValueError):
            gridcoin_conf.merge_conf_text("", {"onlynet": "carrier_pigeon"})
        with self.assertRaises(ValueError):
            gridcoin_conf.merge_conf_text("", {"org": "bad\ninjection=1"})

    def test_local_atomic_save_0600_and_bak_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            conf_path = os.path.join(tmp, "gridcoinresearch.conf")
            with open(conf_path, "w", encoding="utf-8") as f:
                f.write("server=1\nstaking=1\n")
            node = {"host": "127.0.0.1", "network": "mainnet", "data_dir": tmp}

            loaded, err = gridcoin_conf.load_gridcoin_conf(node)
            self.assertIsNone(err)
            self.assertTrue(loaded["exists"])
            self.assertEqual(loaded["path"], conf_path)

            ok, msg = gridcoin_conf.save_gridcoin_conf(node, conf_path, "server=1\nstaking=0\n")
            self.assertTrue(ok, msg)
            self.assertIn("gridcoinresearch.conf.bak", msg)
            with open(conf_path, "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), "server=1\nstaking=0\n")
            with open(conf_path + ".bak", "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), "server=1\nstaking=1\n")
            if sys.platform != "win32":
                self.assertEqual(stat.S_IMODE(os.stat(conf_path).st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(os.stat(conf_path + ".bak").st_mode), 0o600)

    def test_remote_load_and_save_over_hardened_ssh_stdin(self):
        node = {
            "host": "198.51.100.10",
            "ssh_user": "grc",
            "ssh_port": 2222,
            "network": "testnet",
            "data_dir": "",
        }
        fake_read = json.dumps({
            "path": "/home/grc/.GridcoinResearch/gridcoinresearch.conf",
            "exists": True,
            "content": "[test]\norg=RemoteNode\naddnode=test.example:32748\n",
        })
        fake_write = json.dumps({
            "ok": True,
            "path": "/home/grc/.GridcoinResearch/gridcoinresearch.conf",
            "backup": "/home/grc/.GridcoinResearch/gridcoinresearch.conf.bak",
        })
        with patch.object(ssh_remote, "run_remote_python", side_effect=[fake_read, fake_write]) as m_ssh:
            loaded, err = gridcoin_conf.load_gridcoin_conf(node)
            self.assertIsNone(err)
            self.assertTrue(loaded["is_remote"])
            self.assertEqual(loaded["parsed"]["values"]["org"], "RemoteNode")

            ok, msg = gridcoin_conf.save_gridcoin_conf(node, loaded["path"], "[test]\norg=Updated\n")
            self.assertTrue(ok)
            self.assertIn("Saved remote", msg)
            self.assertEqual(m_ssh.call_count, 2)

    def test_addnode_candidate_parser_and_host_port_defaults(self):
        raw = """
        # Community list
        addnode=node.gridcoin.us
        addnode=seed.gridcoin.network:32749  # inline comment
        198.51.100.10, 198.51.100.11:32749
        [2001:db8::1]:32749
        NODE.GRIDCOIN.US
        """
        cands = gridcoin_conf.parse_addnode_candidates(raw)
        self.assertEqual(
            cands,
            [
                "node.gridcoin.us",
                "seed.gridcoin.network:32749",
                "198.51.100.10",
                "198.51.100.11:32749",
                "[2001:db8::1]:32749",
            ],
        )
        self.assertEqual(gridcoin_conf.parse_addnode_host_port("node.gridcoin.us", "mainnet"), ("node.gridcoin.us", 32749, "node.gridcoin.us"))
        self.assertEqual(gridcoin_conf.parse_addnode_host_port("node.gridcoin.us", "testnet"), ("node.gridcoin.us", 32748, "node.gridcoin.us"))
        self.assertEqual(gridcoin_conf.parse_addnode_host_port("[2001:db8::1]:32749", "mainnet"), ("2001:db8::1", 32749, "[2001:db8::1]:32749"))

    def test_concurrent_addnode_probe_online_connected_and_dead(self):
        # Start a real local ephemeral TCP listener to verify live TCP reachability
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(5)
        open_port = srv.getsockname()[1]

        # Grab a guaranteed-closed port by binding and closing
        tmp_s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        tmp_s.bind(("127.0.0.1", 0))
        closed_port = tmp_s.getsockname()[1]
        tmp_s.close()

        # Also start a second listener that matches daemon getpeerinfo -> "connected"
        srv2 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv2.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv2.bind(("127.0.0.1", 0))
        srv2.listen(5)
        conn_port = srv2.getsockname()[1]

        try:
            fake_peers = [{"addr": f"127.0.0.1:{conn_port}", "subver": "/Halford:5.5.3.3/", "pingtime": 0.025}]
            entries = [
                f"127.0.0.1:{conn_port}",
                f"127.0.0.1:{open_port}",
                f"127.0.0.1:{closed_port}",
                "nonexistent-host.invalid:32749",
            ]
            with patch.object(gridcoin_rpc, "rpc_call", return_value=fake_peers):
                results, summary = gridcoin_conf.probe_addnodes(
                    entries,
                    node_cfg={"host": "127.0.0.1", "network": "mainnet"},
                    network="mainnet",
                    timeout=1.0,
                )
            self.assertEqual(summary, {"total": 4, "online": 2, "connected": 1, "dead": 2})
            self.assertEqual(results[0]["status"], "connected")
            self.assertIn("Halford:5.5.3.3", results[0]["reason"])
            self.assertEqual(results[1]["status"], "online")
            self.assertIsNotNone(results[1]["rtt_ms"])
            self.assertEqual(results[2]["status"], "dead")
            self.assertEqual(results[3]["status"], "dead")
        finally:
            srv.close()
            srv2.close()

    def test_demo_mode_conf_and_probe_zero_network_and_readonly(self):
        demo_data.enable_demo_mode()
        node = {"host": "198.51.100.10", "network": "mainnet"}
        loaded, err = gridcoin_conf.load_gridcoin_conf(node)
        self.assertIsNone(err)
        self.assertTrue(loaded["is_demo"])
        self.assertGreaterEqual(len(loaded["parsed"]["addnodes"]), 4)

        with patch("socket.getaddrinfo", side_effect=AssertionError("demo probe must not touch network")):
            results, summary = gridcoin_conf.probe_addnodes(loaded["parsed"]["addnodes"], node_cfg=node, network="mainnet")
        self.assertEqual(summary["total"], len(loaded["parsed"]["addnodes"]))
        self.assertGreater(summary["online"], 0)
        self.assertGreater(summary["dead"], 0)

        ok, msg = gridcoin_conf.save_gridcoin_conf(node, loaded["path"], "server=1\n")
        self.assertFalse(ok)
        self.assertIn("read-only", msg.lower())

        ok_l, msg_l = gridcoin_conf.apply_live_addnodes(node, ["node.gridcoin.us"])
        self.assertFalse(ok_l)
        self.assertIn("read-only", msg_l.lower())


if __name__ == "__main__":
    unittest.main()
