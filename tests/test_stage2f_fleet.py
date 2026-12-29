"""Unit tests for Stage 2F-3: Multi-Node Concurrent Fleet Poller & TUI 6: Fleet View."""

import unittest
from unittest.mock import patch

from cli import terminal_box, terminal_views
from core import config_manager, fleet_poller


class TestFleetPollerAndTui(unittest.TestCase):
    def test_concurrent_fleet_poll_separates_mainnet_and_testnet_and_isolates_offline(self):
        n_main = config_manager.default_node("MainSrv", "10.0.0.10")
        n_main["rpc_port"] = 15715
        n_main["network"] = "mainnet"

        n_test = config_manager.default_node("TestSrv", "10.0.0.10")
        n_test["rpc_port"] = 25715
        n_test["network"] = "testnet"

        n_off = config_manager.default_node("OfflineBox", "10.0.0.99")
        n_off["rpc_port"] = 15715
        n_off["network"] = "mainnet"

        cfg = dict(config_manager.DEFAULT_CONFIG)
        cfg["nodes"] = [n_main, n_test, n_off]

        def _fake_batch(node_cfg, calls, timeout=6.0):
            if node_cfg["host"] == "10.0.0.99":
                raise OSError("Connection timed out")
            if node_cfg["rpc_port"] == 25715:
                return {
                    0: ({"chain": "test", "blocks": 1200000, "headers": 1200000, "verificationprogress": 1.0}, None),
                    1: ({"balance": 5000.0, "stake": 0.0, "unlocked_until": 9999999999, "unlock_scope": "full"}, None),
                    2: ({"staking": True, "enabled": True}, None),
                    3: ({"connections": 6, "subversion": "/Halford:5.5.3.0-dev/"}, None),
                    4: ({"current_magnitude": 15.0, "CPID": "a" * 32}, None),
                    5: ({"active": [{"age": 864000}]}, None),
                }
            return {
                0: ({"chain": "main", "blocks": 3500000, "headers": 3500000, "verificationprogress": 1.0}, None),
                1: ({"balance": 12000.0, "stake": 500.0, "unlocked_until": 9999999999, "unlock_scope": "staking_only"}, None),
                2: ({"staking": True, "enabled": True, "pending_reward": 45.0}, None),
                3: ({"connections": 12, "subversion": "/Halford:5.5.0.0/"}, None),
                4: ({"current_magnitude": 80.0, "CPID": "b" * 32}, None),
                5: ({"active": [{"age": 864000}]}, None),
            }

        with patch("core.gridcoin_rpc.rpc_batch", side_effect=_fake_batch):
            res = fleet_poller.poll_fleet(cfg, timeout=4.0)

        agg = res["aggregate"]
        self.assertEqual(agg["total_nodes"], 3)
        self.assertEqual(agg["online_nodes"], 2)
        self.assertEqual(agg["offline_nodes"], 1)
        self.assertEqual(agg["staking_nodes"], 2)
        # Mainnet GRC and Testnet tGRC must NEVER be mixed
        self.assertAlmostEqual(agg["mainnet_grc"], 12500.0)
        self.assertAlmostEqual(agg["mainnet_mag"], 80.0)
        self.assertAlmostEqual(agg["testnet_grc"], 5000.0)
        self.assertAlmostEqual(agg["testnet_mag"], 15.0)
        # TestSrv is fully unlocked (critical) and OfflineBox is offline (critical)
        self.assertEqual(agg["critical_nodes"], 2)

        by_bal = fleet_poller.sort_fleet_entries(res["entries"], sort_key="balance", reverse=True)
        self.assertEqual(by_bal[0]["name"], "MainSrv")
        self.assertEqual(by_bal[-1]["name"], "OfflineBox")

        # TUI 6: Fleet tab renders cleanly within strict MIN_BOX_WIDTH=76..120
        snap = {"online": True, "summary": {"chain": "main", "blocks": 3500000, "total": 12500.0}, "log_entries": []}
        for w, h in ((76, 20), (80, 24), (120, 32)):
            frame = terminal_views.build_dashboard(
                cfg, 0, 5, 0, snap, fleet_data=res, term_width=w, term_height=h
            )
            plain = terminal_box.strip_ansi(frame)
            self.assertIn("6: Fleet", plain)
            self.assertIn("MainSrv", plain)
            self.assertIn("TestSrv", plain)
            for ln in frame.splitlines():
                self.assertLessEqual(terminal_box.visible_len(ln), w)


if __name__ == "__main__":
    unittest.main()
