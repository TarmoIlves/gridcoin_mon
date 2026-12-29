"""Unit tests for Stage 3-1: Offline `--demo` mode (zero network/SSH/disk I/O)."""

import unittest
from unittest.mock import patch

from cli import terminal_box, terminal_charts, terminal_views
from core import analytics, config_manager, demo_data, fleet_poller, gridcoin_rpc, launcher


class TestOfflineDemoMode(unittest.TestCase):
    def tearDown(self):
        demo_data.disable_demo_mode()

    def test_demo_mode_never_touches_network_or_real_config(self):
        demo_data.enable_demo_mode()
        self.assertTrue(demo_data.is_demo_mode())

        with patch("core.ssh_tunnel.resolve_rpc_endpoint", side_effect=AssertionError("Network forbidden in --demo!")), \
             patch("core.ssh_remote.fetch_remote_rpc_auth", side_effect=AssertionError("SSH forbidden in --demo!")), \
             patch("core.config_manager.atomic_write_json", side_effect=AssertionError("Disk write forbidden in --demo!")):
            cfg = config_manager.load_config()
            self.assertEqual(len(cfg["nodes"]), 3)
            # save_config must be a safe no-op in --demo mode
            config_manager.save_config(cfg)

            main_node = cfg["nodes"][0]
            test_node = cfg["nodes"][2]

            snap_m = gridcoin_rpc.poll_node_snapshot(main_node, active_tab="blocks")
            self.assertTrue(snap_m["online"])
            self.assertGreater(snap_m["summary"]["total"], 1000.0)
            self.assertTrue(snap_m["summary"]["staking"])
            self.assertEqual(snap_m["summary"]["lock_state"], "staking")
            self.assertGreater(len(snap_m["blocks"]), 5)
            self.assertGreater(len(snap_m["log_entries"]), 3)

            snap_t = gridcoin_rpc.poll_node_snapshot(test_node, active_tab="blocks")
            self.assertTrue(snap_t["summary"]["is_testnet"])
            self.assertTrue(any(b.get("organization") for b in snap_t["blocks"]))
            self.assertTrue(any(b.get("client_version") for b in snap_t["blocks"]))

            di = gridcoin_rpc.get_daemon_info(main_node)
            self.assertGreater(di["blocks"], 0)
            self.assertEqual(di["auth_source"], "Demo Simulation")
            self.assertTrue(di["clock_stats"]["time_quorum"])

            fleet = fleet_poller.poll_fleet(cfg)
            self.assertEqual(fleet["aggregate"]["online_nodes"], 3)
            self.assertGreater(fleet["aggregate"]["mainnet_grc"], 0.0)
            self.assertGreater(fleet["aggregate"]["testnet_grc"], 0.0)

            bundle, err = analytics.fetch_analytics_bundle(main_node, days=30)
            self.assertEqual(err, "")
            self.assertGreater(len(bundle["superblocks"]), 10)
            self.assertGreater(len(bundle["block_rewards"]), 5)

            # TUI dashboard + btop charts render cleanly in --demo
            frame = terminal_views.build_dashboard(cfg, 0, 5, 0, snap_m, fleet_data=fleet, term_width=100, term_height=30)
            for ln in frame.splitlines():
                self.assertLessEqual(terminal_box.visible_len(ln), 100)

            clines, _ = terminal_charts.build_charts_frame(
                main_node, cfg, bundle, {"view": "1", "tf": "30d", "earn_split": True}, width=100, height=30
            )
            for ln in clines:
                self.assertLessEqual(terminal_box.visible_len(ln), 100)

            # Mutating RPC is safely blocked
            with self.assertRaises(RuntimeError):
                gridcoin_rpc.rpc_call(main_node, "sendtoaddress", ["S6Demo", 10.0])

    def test_launcher_passes_demo_flag_through(self):
        mode, rest = launcher.select_frontend(["--tui", "--demo"], gtk_available=True)
        self.assertEqual(mode, "tui")
        self.assertEqual(rest, ["--demo"])

        mode2, rest2 = launcher.select_frontend(["--gtk", "--demo"], gtk_available=True)
        self.assertEqual(mode2, "gtk")
        self.assertEqual(rest2, ["--demo"])


if __name__ == "__main__":
    unittest.main()
