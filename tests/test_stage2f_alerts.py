"""Unit tests for Stage 2F-2: Wallet Safety Alerts, Cooldown Hysteresis & TUI Banner."""

import unittest

from cli import terminal_box, terminal_views
from core import alerts, config_manager


class TestWalletSafetyAlerts(unittest.TestCase):
    def _base_summary(self, **overrides):
        s = {
            "chain": "main",
            "is_testnet": False,
            "blocks": 3500000,
            "connections": 8,
            "staking": True,
            "syncing": False,
            "lock_state": "staking",
            "pending_reward": 100.0,
            "beacon_status": "Active",
            "beacon_days_left": 120.0,
            "txcount": 50,
            "stake": 0.0,
            "immature": 0.0,
            "total": 1000.0,
            "balance": 1000.0,
            "unconfirmed": 0.0,
        }
        s.update(overrides)
        return s

    def test_fully_unlocked_critical_alert_and_cooldown(self):
        tr = alerts.AlertTracker()
        node = config_manager.default_node("Main", "127.0.0.1")
        cfg = dict(config_manager.DEFAULT_CONFIG)

        # Staking-only should NOT trigger fully_unlocked
        act0, notifs0 = tr.evaluate(node, cfg, True, self._base_summary(lock_state="staking"), now_ts=1000.0)
        self.assertEqual(act0, [])
        self.assertEqual(notifs0, [])

        # Fully unlocked triggers critical alert + desktop notification
        act1, notifs1 = tr.evaluate(node, cfg, True, self._base_summary(lock_state="unlocked"), now_ts=1010.0)
        self.assertEqual(len(act1), 1)
        self.assertEqual(act1[0]["id"], "fully_unlocked")
        self.assertEqual(act1[0]["severity"], "critical")
        self.assertEqual(act1[0]["action"], "lock_wallet")
        self.assertEqual(len(notifs1), 1)

        # Repeated poll within cooldown keeps banner active but suppresses duplicate notification
        act2, notifs2 = tr.evaluate(node, cfg, True, self._base_summary(lock_state="unlocked"), now_ts=1060.0)
        self.assertEqual(len(act2), 1)
        self.assertEqual(notifs2, [])

        # After cooldown (> 900s), notification may re-fire
        _, notifs3 = tr.evaluate(node, cfg, True, self._base_summary(lock_state="unlocked"), now_ts=2000.0)
        self.assertEqual(len(notifs3), 1)

    def test_unlock_scope_detection_and_legacy_daemon_no_false_positive(self):
        from core import gridcoin_rpc

        ci = {"chain": "main", "blocks": 3500000, "headers": 3500000}
        # Newer Gridcoin 5.5+: getwalletinfo returns exact `unlock_scope`
        s_stk = gridcoin_rpc._build_summary(ci, {"unlocked_until": 9999999999, "unlock_scope": "staking_only"}, {}, {}, {}, {})
        self.assertEqual(s_stk["lock_state"], "staking")
        self.assertEqual(s_stk["lock_label"], "Staking Only")
        self.assertTrue(s_stk["lock_scope_known"])

        s_full = gridcoin_rpc._build_summary(ci, {"unlocked_until": 9999999999, "unlock_scope": "full"}, {}, {}, {}, {})
        self.assertEqual(s_full["lock_state"], "unlocked")
        self.assertTrue(s_full["lock_scope_known"])

        # Legacy 5.4.x daemon without `unlock_scope` unlocked via gridcoin_mon as staking_only
        s_hint = gridcoin_rpc._build_summary(
            ci, {"unlocked_until": 9999999999}, {}, {}, {}, {}, unlock_scope_hint="staking_only"
        )
        self.assertEqual(s_hint["lock_state"], "staking")
        self.assertTrue(s_hint["lock_scope_known"])

        # Legacy 5.4.x daemon unlocked externally without `unlock_scope` must NOT false-alert
        s_unk = gridcoin_rpc._build_summary(ci, {"unlocked_until": 9999999999}, {}, {}, {}, {})
        self.assertFalse(s_unk["lock_scope_known"])
        tr = alerts.AlertTracker()
        node = config_manager.default_node("Legacy", "127.0.0.1")
        act, notifs = tr.evaluate(node, config_manager.DEFAULT_CONFIG, True, s_unk, now_ts=1000.0)
        self.assertEqual([a for a in act if a["id"] == "fully_unlocked"], [])
        self.assertEqual(notifs, [])

    def test_beacon_zero_peers_pending_sync_stall_offline_and_new_stake(self):
        tr = alerts.AlertTracker()
        node = config_manager.default_node("Main", "127.0.0.1")
        cfg = dict(config_manager.DEFAULT_CONFIG)
        cfg["alert_pending_threshold"] = 250.0

        # Baseline poll (existing stake txid should NOT fire new_stake)
        tx1 = [{"txid": "old_stake", "type": "Staked", "amount": 20.0, "confirmations": 10}]
        act, notifs = tr.evaluate(node, cfg, True, self._base_summary(), txs=tx1, now_ts=10000.0)
        self.assertEqual(act, [])
        self.assertEqual(notifs, [])

        # New stake + beacon expiring + 0 peers + pending threshold + sync stall (after 2500s)
        tx2 = [
            {"txid": "new_stake_1", "type": "Staked", "amount": 35.5, "confirmations": 1},
            {"txid": "old_stake", "type": "Staked", "amount": 20.0, "confirmations": 20},
        ]
        s_warn = self._base_summary(
            beacon_days_left=8.5,
            connections=0,
            pending_reward=310.0,
            blocks=3500000,
        )
        act, notifs = tr.evaluate(node, cfg, True, s_warn, txs=tx2, now_ts=12500.0)
        ids = {a["id"] for a in act}
        self.assertIn("beacon_expiring", ids)
        self.assertIn("zero_peers", ids)
        self.assertIn("pending_threshold", ids)
        self.assertIn("sync_stalled", ids)
        notif_ids = {n["id"] for n in notifs}
        self.assertIn("new_stake", notif_ids)

        # Disabling `alert_pending_research` suppresses the alert while preserving threshold
        cfg_muted = dict(cfg)
        cfg_muted["alert_pending_research"] = False
        act_m, _ = tr.evaluate(node, cfg_muted, True, s_warn, txs=tx2, now_ts=12550.0)
        self.assertNotIn("pending_threshold", {a["id"] for a in act_m})

        # Online -> offline transition notifies once
        act_off, notifs_off = tr.evaluate(node, cfg, False, None, now_ts=12600.0)
        self.assertEqual(act_off[0]["id"], "node_offline")
        self.assertEqual(len(notifs_off), 1)
        self.assertEqual(alerts.alerts_summary_badge(act_off), "1!")

    def test_tui_safety_alert_banner_fits_strict_bounds(self):
        cfg = config_manager.DEFAULT_CONFIG
        snap = {
            "online": True,
            "summary": self._base_summary(lock_state="unlocked"),
            "blocks": [],
            "transactions": [],
            "peers": [],
            "research": {},
            "polls": [],
            "log_entries": [],
        }
        active = [{
            "id": "fully_unlocked",
            "severity": "critical",
            "title": "Wallet Fully Unlocked",
            "message": "Wallet is fully unlocked instead of Staking Only!",
            "action": "lock_wallet",
        }]
        for w, h in ((76, 20), (80, 24), (120, 32)):
            frame = terminal_views.build_dashboard(
                cfg, 0, 0, 0, snap, safety_alerts=active, term_width=w, term_height=h
            )
            plain = terminal_box.strip_ansi(frame)
            self.assertIn("Wallet Fully Unlocked", plain)
            for ln in frame.splitlines():
                self.assertLessEqual(terminal_box.visible_len(ln), w)


if __name__ == "__main__":
    unittest.main()
