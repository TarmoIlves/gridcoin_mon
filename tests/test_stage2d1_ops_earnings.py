"""Unit tests for Stage 2D-1: Earnings summary & export, MRC, Side-Staking, Peers, Daemon Stop, Clockstats."""

import csv
import json
import os
import stat
import tempfile
import time
import unittest
from unittest import mock

from cli import terminal_box, terminal_views
from core import config_manager, earnings, gridcoin_rpc, node_ops


class TestEarningsAndExport(unittest.TestCase):
    def test_summarize_today_7d_30d_and_ignore_orphans(self):
        now = 1_750_000_000
        txs = [
            {"time": now - 3600, "type": "Staked", "category": "generate", "amount": 25.5, "confirmations": 12, "raw": {"research_subsidy": 15.5}},
            {"time": now - 7200, "type": "Immature", "category": "immature", "amount": 10.0, "confirmations": 3, "raw": {}},
            {"time": now - 7200, "type": "Orphan", "category": "orphan", "amount": 10.0, "confirmations": -1, "raw": {}},
            {"time": now - 3 * 86400, "type": "Staked", "category": "generate", "amount": 10.0, "confirmations": 500, "raw": {}},
            {"time": now - 15 * 86400, "type": "Received", "category": "receive", "amount": 100.0, "confirmations": 2000, "label": "MRC payout", "raw": {}},
            {"time": now - 20 * 86400, "type": "Sent", "category": "send", "amount": -50.0, "confirmations": 3000, "raw": {}},
            {"time": now - 45 * 86400, "type": "Staked", "category": "generate", "amount": 30.0, "confirmations": 9000, "raw": {}},
        ]
        s = earnings.summarize_transactions(txs, now_ts=now)
        self.assertEqual(s["today"]["stake_count"], 1)
        self.assertAlmostEqual(s["today"]["stake_grc"], 25.5)
        self.assertAlmostEqual(s["today"]["por_grc"], 15.5)
        self.assertAlmostEqual(s["today"]["immature_grc"], 10.0)

        self.assertEqual(s["days_7"]["stake_count"], 2)
        self.assertAlmostEqual(s["days_7"]["stake_grc"], 35.5)

        self.assertEqual(s["days_30"]["stake_count"], 2)
        self.assertAlmostEqual(s["days_30"]["received_grc"], 100.0)
        self.assertAlmostEqual(s["days_30"]["sent_grc"], 50.0)
        self.assertAlmostEqual(s["days_30"]["por_grc"], 115.5)

        self.assertEqual(s["all"]["stake_count"], 3)
        self.assertAlmostEqual(s["all"]["stake_grc"], 65.5)

        bar = earnings.format_earnings_bar(s, unit="tGRC", compact=False)
        self.assertIn("tGRC", bar)
        self.assertIn("Today: 1 stake(s)", bar)
        compact = earnings.format_earnings_bar(s, unit="GRC", compact=True)
        self.assertIn("24h: 1stk", compact)

    def test_export_csv_and_json_with_0600_perms(self):
        txs = [
            {
                "time": 1_750_000_000,
                "type": "Staked",
                "category": "generate",
                "amount": 12.3456,
                "fee": 0.0,
                "confirmations": 120,
                "address": "S1234567890",
                "label": "staking",
                "txid": "a" * 64,
                "blockhash": "b" * 64,
            }
        ]
        with tempfile.TemporaryDirectory() as td:
            csv_p = os.path.join(td, "txs.csv")
            json_p = os.path.join(td, "txs.json")
            earnings.export_transactions_csv(txs, csv_p)
            earnings.export_transactions_json(txs, json_p, node_name="Main", chain="main")

            with open(csv_p, "r", encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["type"], "Staked")
            self.assertEqual(rows[0]["amount"], "12.34560000")

            with open(json_p, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertEqual(data["count"], 1)
            self.assertEqual(data["node"], "Main")
            self.assertIn("earnings_summary", data)

            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(os.stat(csv_p).st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(os.stat(json_p).st_mode), 0o600)


class TestNodeOps(unittest.TestCase):
    def test_mrc_normalize_and_submit(self):
        info = node_ops.normalize_mrc_info({
            "number_of_requests": 2,
            "research_reward": 45.25,
            "minimum_fee": 1.2,
            "requests": [{"cpid": "abc", "fee": 1.2}],
        })
        self.assertTrue(info["available"])
        self.assertEqual(info["queue_count"], 2)
        self.assertAlmostEqual(info["pending_reward"], 45.25)
        self.assertAlmostEqual(info["min_fee"], 1.2)

        node = config_manager.default_node()
        with mock.patch("core.gridcoin_rpc.rpc_call", return_value={"mrc_txid": "deadbeef"}) as m_rpc:
            ok, res = node_ops.create_mrc_request(node, fee="2.5", dry_run=False)
            self.assertTrue(ok)
            self.assertEqual(res["mrc_txid"], "deadbeef")
            # Official Gridcoin 5.4/5.5 signature: createmrcrequest ( dry_run force fee )
            m_rpc.assert_called_once_with(node, "createmrcrequest", [False, False, 2.5], timeout=12.0)

        # Real Gridcoin 5.5.1 `getmrcinfo` schema normalization
        real_mrc = node_ops.normalize_mrc_info({
            "total_mrcs_paid": 6,
            "total_mrcs_fee_boosted": 0,
            "mrc_total_research_rewards": 38822.1962538,
            "mrc_total_foundation_fees": 4278.4332608,
            "mrc_total_staker_fees": 1069.60831524,
            "mrc_total_net_paid_to_researchers": 33474.15467776,
            "mrc_total_calculated_minimum_fees": 5348.04157604,
            "mrc_total_fee_boost": 0.0,
        })
        self.assertTrue(real_mrc["available"])
        self.assertEqual(real_mrc["total_mrcs_paid"], 6)
        self.assertAlmostEqual(real_mrc["total_foundation_fees"], 4278.4332608, places=5)
        self.assertAlmostEqual(real_mrc["total_staker_fees"], 1069.60831524, places=5)
        self.assertAlmostEqual(real_mrc["avg_fee_pct"], 13.78, places=2)

        # GridcoinStats-style MRC fee & wait-savings calculator
        # 1) Locked (< 14 days)
        c_lock = node_ops.compute_mrc_fee_schedule(pending_reward=500.0, accrual_days=8.0, magnitude=200.0, magnitude_unit=0.25)
        self.assertFalse(c_lock["eligible_now"])
        self.assertAlmostEqual(c_lock["days_until_eligible"], 6.0)
        self.assertEqual(c_lock["today"]["fee_pct"], 100.0)
        self.assertEqual(c_lock["today"]["net_grc"], 0.0)
        unlock_row = next(r for r in c_lock["schedule"] if "Unlock" in r["label"])
        self.assertTrue(unlock_row["eligible"])
        self.assertAlmostEqual(unlock_row["fee_pct"], 40.0, places=1)

        # 2) Exact 14 days -> 40.0% fee, 80% Foundation / 20% Staker
        c_14 = node_ops.compute_mrc_fee_schedule(pending_reward=1000.0, accrual_days=14.0, magnitude=100.0, magnitude_unit=0.25)
        self.assertTrue(c_14["eligible_now"])
        self.assertAlmostEqual(c_14["today"]["fee_pct"], 40.0, places=2)
        self.assertAlmostEqual(c_14["today"]["fee_grc"], 400.0, places=2)
        self.assertAlmostEqual(c_14["today"]["foundation_fee"], 320.0, places=2)
        self.assertAlmostEqual(c_14["today"]["staker_fee"], 80.0, places=2)
        self.assertAlmostEqual(c_14["today"]["net_grc"], 600.0, places=2)
        # +14d (age 28d) -> 20.0% fee (drops 20%, saves 200 GRC on current 1000 GRC balance)
        r_p14 = next(r for r in c_14["schedule"] if r["label"] == "+14d")
        self.assertAlmostEqual(r_p14["fee_pct"], 20.0, places=2)
        self.assertAlmostEqual(r_p14["saved_on_current_grc"], 200.0, places=2)

        # 3) 180 days -> ~3.11% fee
        c_180 = node_ops.compute_mrc_fee_schedule(pending_reward=5000.0, accrual_days=180.0, magnitude=100.0, magnitude_unit=0.25)
        self.assertAlmostEqual(c_180["today"]["fee_pct"], 3.11, places=2)

        # 4) Exact last stake / MRC payout timestamp extraction & skipping zero fields
        now_t = 1_800_000_000
        txs_sample = [
            {"category": "send", "time": now_t - 1 * 86400, "confirmations": 100},
            {"category": "orphan", "time": now_t - 2 * 86400, "confirmations": -1},
            {"category": "generate", "time": now_t - 19 * 86400, "confirmations": 12000},
            {"category": "generate", "time": now_t - 45 * 86400, "confirmations": 30000},
        ]
        ts_hit, src_hit = node_ops._extract_last_payout_ts(txs_sample, None, {}, now_ts=now_t)
        self.assertEqual(ts_hit, now_t - 19 * 86400)
        self.assertIn("stake", src_hit)

        batch_live = {
            0: ({"Magnitude Unit": 1.0305, "current_magnitude": 150.0, "BoincRewardPending": 0.0, "pending_reward": 2150.0}, None),
            1: ({"BoincRewardPending": 0.0}, None),
            2: (txs_sample, None),
            3: (None, "Method not found"),
        }
        with mock.patch("core.gridcoin_rpc.rpc_batch", return_value=batch_live), \
             mock.patch("core.node_ops.time.time", return_value=float(now_t)):
            dash, derr = node_ops.fetch_mrc_dashboard(node)
        self.assertEqual(derr, "")
        self.assertAlmostEqual(dash["calc"]["pending_reward"], 2150.0)
        self.assertAlmostEqual(dash["calc"]["accrual_days"], 19.0, places=1)
        self.assertAlmostEqual(dash["calc"]["magnitude"], 150.0)
        self.assertTrue(dash["calc"]["eligible_now"])

        # Bounded opt-in 7-day MRC stats uses explicit low_height/high_height (never unbounded V12 scan)
        with mock.patch("core.gridcoin_rpc.rpc_call", side_effect=[4_176_500, {"total_mrcs_paid": 3}]) as m_b:
            info7, low_h, err7 = node_ops.fetch_recent_mrc_stats(node, cpid="*", lookback_days=7)
        self.assertEqual(err7, "")
        self.assertEqual(low_h, 4_176_500 - 7 * 960)
        self.assertEqual(info7["total_mrcs_paid"], 3)
        self.assertEqual(m_b.call_args_list[1][0][1], "getmrcinfo")
        self.assertEqual(m_b.call_args_list[1][0][2], [False, "*", 4_176_500 - 7 * 960, 4_176_500])

        ok_bad, err_bad = node_ops.create_mrc_request(node, fee="-1")
        self.assertFalse(ok_bad)
        self.assertIn("negative", err_bad.lower())

    def test_sidestakes_normalize_and_fallback(self):
        raw = {
            "mandatory": [{"address": "SMandatory1", "allocation": 0.05, "description": "Foundation"}],
            "local": [{"address": "SLocal1", "allocation": 10.0, "description": "Pool"}],
        }
        items = node_ops.normalize_sidestakes(raw)
        self.assertEqual(len(items), 2)
        self.assertTrue(items[0]["mandatory"])
        self.assertAlmostEqual(items[0]["allocation_pct"], 5.0)
        self.assertFalse(items[1]["mandatory"])
        self.assertAlmostEqual(items[1]["allocation_pct"], 10.0)

        node = config_manager.default_node()
        with mock.patch(
            "core.gridcoin_rpc.rpc_call",
            side_effect=[RuntimeError("Method not found"), RuntimeError("Method not found"), {"sidestakes": []}],
        ):
            ss, err = node_ops.get_sidestakes(node)
            self.assertEqual(ss, [])
            self.assertEqual(err, "")

    def test_peer_management_and_strip_port(self):
        node = config_manager.default_node()
        with mock.patch("core.gridcoin_rpc.rpc_call", return_value=None) as m_rpc:
            ok, _ = node_ops.add_peer_node(node, "1.2.3.4:32749", command="onetry")
            self.assertTrue(ok)
            m_rpc.assert_called_with(node, "addnode", ["1.2.3.4:32749", "onetry"], timeout=8.0)

            ok, _ = node_ops.disconnect_peer(node, "1.2.3.4:32749")
            self.assertTrue(ok)
            m_rpc.assert_called_with(node, "disconnectnode", ["1.2.3.4:32749"], timeout=8.0)

            ok, _ = node_ops.disconnect_peer(node, 7)
            self.assertTrue(ok)
            m_rpc.assert_called_with(node, "disconnectnode", ["", 7], timeout=8.0)

            ok, _ = node_ops.ban_peer(node, "1.2.3.4:32749", duration_sec=3600)
            self.assertTrue(ok)
            m_rpc.assert_called_with(node, "setban", ["1.2.3.4", "add", 3600], timeout=8.0)

            ok, _ = node_ops.ban_peer(node, "[2001:db8::1]:32749", duration_sec=3600)
            self.assertTrue(ok)
            m_rpc.assert_called_with(node, "setban", ["2001:db8::1", "add", 3600], timeout=8.0)

            ok, _ = node_ops.unban_peer(node, "1.2.3.4/32")
            self.assertTrue(ok)
            m_rpc.assert_called_with(node, "setban", ["1.2.3.4/32", "remove"], timeout=8.0)

    def test_stop_daemon_closes_tunnels(self):
        node = config_manager.default_node()
        with mock.patch("core.gridcoin_rpc.rpc_call", return_value="Gridcoin server stopping"), \
             mock.patch("core.ssh_tunnel.close_all_tunnels") as m_close:
            ok, msg = node_ops.stop_daemon(node)
            self.assertTrue(ok)
            self.assertIn("stopping", msg.lower())
            m_close.assert_called_once()


class TestClockStatsAndTuiRendering(unittest.TestCase):
    def test_get_daemon_info_optional_clockstats(self):
        node = config_manager.default_node()
        batch_with = {
            0: ({"version": "v5.5.3.3-dev", "protocolversion": 180331, "connections": 4, "timeoffset": 0}, None),
            1: ({"chain": "test", "blocks": 3378416, "headers": 3378416, "verificationprogress": 1.0}, None),
            2: ({"walletversion": 60000, "txcount": 50, "keypoolsize": 100}, None),
            3: ({"Superblock Block Number": 3378000, "Superblock Age": 1200}, None),
            4: ({"totalbytesrecv": 1024, "totalbytessent": 2048}, None),
            5: ([{"inbound": False}], None),
            6: ({"time_quorum": False, "peer_median": 0, "offset": 0, "blocks_seen": 23434, "lead_over_16": 0}, None),
        }
        with mock.patch("core.gridcoin_rpc.rpc_batch", return_value=batch_with), \
             mock.patch("core.gridcoin_rpc.resolve_rpc_auth", return_value=("u", "p", "local")):
            info = gridcoin_rpc.get_daemon_info(node)
        self.assertIsNotNone(info["clock_stats"])
        self.assertFalse(info["clock_stats"]["time_quorum"])
        self.assertEqual(info["clock_stats"]["blocks_seen"], 23434)

        batch_without = dict(batch_with)
        batch_without[6] = (None, "Method not found")
        with mock.patch("core.gridcoin_rpc.rpc_batch", return_value=batch_without), \
             mock.patch("core.gridcoin_rpc.resolve_rpc_auth", return_value=("u", "p", "local")):
            info2 = gridcoin_rpc.get_daemon_info(node)
        self.assertIsNone(info2["clock_stats"])

    def test_tui_stage2d1_tabs_render_within_bounds(self):
        cfg = {
            "nodes": [config_manager.default_node()],
            "log_lines": 5,
            "theme": {"preset": "Xed Cobalt"},
        }
        now = int(time.time())
        txs = [
            {
                "time": now - 600,
                "type": "Staked",
                "category": "generate",
                "amount": 18.5,
                "confirmations": 10,
                "address": "SAddr123",
                "label": "Main",
                "txid_short": "abcd…ef01",
            }
        ]
        snap = {
            "online": True,
            "summary": {
                "chain": "test",
                "is_testnet": True,
                "blocks": 3378416,
                "headers": 3378416,
                "sync_pct": 100.0,
                "connections": 4,
                "balance": 1000.0,
                "stake": 0.0,
                "total": 1000.0,
                "lock_state": "staking",
                "lock_label": "Staking Only",
                "staking": True,
                "cpid": "abc123",
                "magnitude": 50.0,
                "pending_reward": 12.5,
                "beacon_status": "Active",
            },
            "transactions": txs,
            "earnings": earnings.summarize_transactions(txs, now_ts=now),
            "peers": [{"addr": "67.231.28.123:32748", "direction": "Out", "inbound": False, "ping_ms": 42.0, "synced_blocks": 3378416, "subver": "Halford:5.5.3.3"}],
            "research": {
                "superblock": {"height": 3378000, "age_str": "20m"},
                "total_magnitude": 50.0,
                "active_project_count": 10,
                "projects": [{"display_name": "Einstein@Home", "status": "Active", "rac": 5000.0, "magnitude": 50.0, "share_pct": 100.0, "url": "https://einsteinathome.org"}],
                "mrc": {"available": True, "queue_count": 1},
                "sidestakes": [{"address": "S1", "allocation_pct": 5.0, "mandatory": False}],
            },
            "log_entries": [],
        }

        for tab_idx, needle in ((1, "e: Export"), (2, "a: Add"), (3, "M: MRC")):
            for tw, th in ((76, 20), (80, 24), (120, 32)):
                frame = terminal_views.build_dashboard(
                    cfg, 0, tab_idx, 0, snap, term_width=tw, term_height=th
                )
                lines = frame.splitlines()
                self.assertLessEqual(len(lines), th, f"Tab {tab_idx} overflowed height at {tw}x{th}")
                for ln in lines:
                    self.assertEqual(terminal_box.visible_len(ln), tw, f"Tab {tab_idx} line width mismatch at {tw}x{th}")
                self.assertIn(needle, terminal_box.strip_ansi(frame))


if __name__ == "__main__":
    unittest.main()
