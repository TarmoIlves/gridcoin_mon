"""Unit tests for P2.2 Network Client Version, Consensus & Orphan Monitor."""

import re
import unittest
from unittest.mock import patch

from cli import terminal_box, terminal_network_health
from core import demo_data, network_health

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


class TestNetworkHealthMonitor(unittest.TestCase):
    def tearDown(self):
        demo_data.disable_demo_mode()

    def test_normalize_client_version_variants(self):
        self.assertEqual(network_health.normalize_client_version("/Halford:5.5.0.0/"), "5.5.0.0")
        self.assertEqual(network_health.normalize_client_version("v5.5.3.0"), "5.5.3.0")
        self.assertEqual(network_health.normalize_client_version("5.5.0.0-unk"), "5.5.0.0")
        self.assertEqual(network_health.normalize_client_version("/Halford:5.5.3.0-dev-g9abc123/"), "5.5.3.0-dev")
        self.assertEqual(network_health.normalize_client_version("5.4.9.0(Gridcoin)"), "5.4.9.0")
        self.assertEqual(network_health.normalize_client_version(""), "Unknown")

    def test_analyze_versionreport_v16_signaling_peer_drift_checkpoint_and_orphans(self):
        blocks = []
        base_ts = 1_750_000_000
        for i in range(100):
            h = 4200000 - i
            is_v16 = i < 92  # 92% Block v16 signaling -> threshold reached
            blocks.append({
                "height": h,
                "time": base_ts - i * 90,
                "version": 16 if is_v16 else 15,
                "IsSuperBlock": (i == 50),
                "claim": {
                    "version": 4,
                    "client_version": "5.5.3.0-dev-unk" if is_v16 else "5.5.0.0-unk",
                    "research_subsidy": 15.0 if (i % 2 == 0) else 0.0,
                },
            })

        vrep = [
            {"version": "v5.5.3.0-dev", "count": 460, "percent": 92.0},
            {"version": "v5.5.0.0", "count": 40, "percent": 8.0},
        ]
        peers_drift = [
            {"addr": "1.2.3.4:32749", "subver": "/Halford:5.5.3.0-dev/", "version": 180333, "inbound": False, "startingheight": 4200025, "banscore": 0, "pingtime": 0.042},
            {"addr": "1.2.3.5:32749", "subver": "/Halford:5.5.3.0-dev/", "version": 180333, "inbound": True, "startingheight": 4200020, "banscore": 0, "pingtime": 0.055},
            {"addr": "1.2.3.6:32749", "subver": "/Halford:5.5.0.0/", "version": 180332, "inbound": False, "startingheight": 4199500, "banscore": 5, "pingtime": 0.12},
        ]
        cp = {
            "synccheckpoint": "bf56ac3d117b7e24ca9d2082961a53bb4f77cd43eaa2a036628c97d2e1bc0cd2",
            "height": 3200000,
            "timestamp": "2024-03-19 07:13:52 UTC",
        }
        wtxs = [
            {"category": "generate", "confirmations": 120, "amount": 25.0, "time": base_ts - 1000, "txid": "11" * 32},
            {"category": "generate", "confirmations": 80, "amount": 24.0, "time": base_ts - 500, "txid": "22" * 32},
            {"category": "orphan", "confirmations": -1, "amount": 10.0, "time": base_ts - 200, "txid": "33" * 32},
            {"category": "generate", "confirmations": 40, "amount": 26.0, "time": base_ts - 100, "txid": "44" * 32},
        ]

        d = network_health.analyze_network_health(
            blocks,
            peers_raw=peers_drift,
            version_report_raw=vrep,
            checkpoint_raw=cp,
            wallet_txs_raw=wtxs,
            blockchain_info={"blocks": 4200000, "chain": "test", "warnings": ""},
            local_subver="/Halford:5.5.3.0-dev/",
            window_requested=500,
        )

        self.assertEqual(d["blocks_scanned"], 100)
        self.assertEqual(d["highest_block_version"], 16)
        self.assertAlmostEqual(d["highest_block_version_pct"], 92.0, places=1)
        self.assertEqual(d["readiness_state"], "ready")
        self.assertEqual(d["staker_source"], "versionreport")
        self.assertEqual(d["staker_sample_size"], 500)
        self.assertEqual(d["staker_versions"][0]["label"], "5.5.3.0-dev")
        self.assertTrue(d["staker_versions"][0]["is_local"])
        self.assertAlmostEqual(d["staker_versions"][0]["pct"], 92.0, places=1)

        # Checkpoint parsed accurately
        self.assertTrue(d["checkpoint"]["available"])
        self.assertEqual(d["checkpoint"]["height"], 3200000)
        self.assertEqual(d["checkpoint"]["blocks_above"], 1_000_000)

        # Peers ahead by 25 blocks trigger Behind / Split Risk
        self.assertEqual(d["peers_ahead"], 2)
        self.assertEqual(d["peers_behind"], 1)
        self.assertEqual(d["max_ahead"], 25)
        self.assertEqual(d["consensus_severity"], "err")
        self.assertIn("Behind", d["consensus_health"])

        # Wallet orphan stakes: 1 orphan out of 4 total stakes = 25.0%
        self.assertEqual(d["wallet_orphan_count"], 1)
        self.assertEqual(d["wallet_confirmed_stakes"], 3)
        self.assertAlmostEqual(d["wallet_orphan_rate_pct"], 25.0, places=1)

        # Local version matching across 3-part vs 4-part (5.5.3 == 5.5.3.0)
        d_match = network_health.analyze_network_health(
            blocks[:5],
            peers_raw=[
                {"addr": "1.2.3.4:32749", "subver": "/Halford:5.5.3/", "version": 180333, "inbound": True, "startingheight": 4199000, "conntime": base_ts - 100000},
            ],
            version_report_raw=[{"version": "v5.5.3.0", "count": 100, "percent": 100.0}],
            blockchain_info={"blocks": 4200000, "warnings": ""},
            local_subver="/Halford:5.5.3/",
        )
        self.assertTrue(d_match["staker_versions"][0]["is_local"])
        self.assertEqual(d_match["consensus_health"], "In Sync")
        self.assertEqual(d_match["peers_behind"], 0)

    def test_demo_fetch_mainnet_and_testnet_and_tui_render(self):
        demo_data.enable_demo_mode()
        nodes = demo_data.get_demo_config()["nodes"]
        main_node = next(n for n in nodes if n.get("network") != "testnet")
        test_node = next(n for n in nodes if n.get("network") == "testnet")

        d_main, err_m = network_health.fetch_network_health(main_node, window=500)
        self.assertEqual(err_m, "")
        self.assertEqual(d_main["staker_source"], "versionreport")
        self.assertEqual(d_main["staker_sample_size"], 500)
        self.assertEqual(d_main["blocks_scanned"], 200)  # capped at _MAX_BLOCK_HEADER_SCAN for speed
        self.assertEqual(d_main["highest_block_version"], 15)
        self.assertEqual(d_main["readiness_state"], "consensus")
        self.assertTrue(d_main["checkpoint"]["available"])

        d_test, err_t = network_health.fetch_network_health(test_node, window=100)
        self.assertEqual(err_t, "")
        self.assertEqual(d_test["blocks_scanned"], 100)
        self.assertEqual(d_test["highest_block_version"], 16)
        self.assertGreater(d_test["highest_block_version_pct"], 70.0)
        self.assertEqual(d_test["readiness_state"], "rolling")

        # TUI rendering across tabs 1 & 2
        lines_1 = [_ANSI_RE.sub("", ln) for ln in terminal_network_health.render_network_health(d_test, tab=1, unit="tGRC", max_width=76)]
        joined_1 = "\n".join(lines_1)
        self.assertIn("BLOCK VERSION SIGNALING", joined_1)
        self.assertIn("STAKER CLIENT VERSIONS", joined_1)
        self.assertIn("versionreport", joined_1)

        lines_2 = [_ANSI_RE.sub("", ln) for ln in terminal_network_health.render_network_health(d_test, tab=2, unit="tGRC", max_width=76)]
        joined_2 = "\n".join(lines_2)
        self.assertIn("HARDENED SYNC CHECKPOINT", joined_2)
        self.assertIn("PEER HEIGHT CONSENSUS", joined_2)
        self.assertIn("WALLET ORPHAN STAKES", joined_2)

    def test_tui_keybinding_n_maps_to_network_health(self):
        with patch("sys.stdin.isatty", return_value=True), \
             patch("sys.stdin.fileno", return_value=0), \
             patch("select.select", return_value=([0], [], [])), \
             patch("os.read", return_value=b"n"):
            self.assertEqual(terminal_box.read_key(0.05), "NETWORK_HEALTH")


if __name__ == "__main__":
    unittest.main()
