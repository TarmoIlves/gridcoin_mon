"""Unit tests for P1.2 Staking What-If Calculator & Safe UTXO Split (core + TUI + demo)."""

import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from cli import terminal_wallet
from core import coin_control, demo_data, staking_calc, wallet_actions


class TestStakingWhatIfAndUtxoSplit(unittest.TestCase):
    def tearDown(self):
        demo_data.disable_demo_mode()

    def test_staking_what_if_math_and_cadence_targets(self):
        # 120,000 GRC out of 120,000,000 GRC = 0.1% share -> 0.96 stakes/day (~25h ETA)
        res = staking_calc.calculate_staking_what_if(
            balance_grc=120_000.0,
            net_staking_grc=120_000_000.0,
            block_reward_grc=10.0,
            utxo_count=4,
        )
        self.assertAlmostEqual(res["network_share_pct"], 0.1, places=4)
        self.assertAlmostEqual(res["stakes_per_day"], 0.96, places=4)
        self.assertAlmostEqual(res["expected_days"], 1.0 / 0.96, places=3)
        self.assertEqual(res["cooldown_pct"], 25.0)
        self.assertAlmostEqual(res["avg_slice_grc"], 30_000.0, places=2)
        # 0.96 * 365.25 * 10 / 120000 = 2.922% APY
        self.assertAlmostEqual(res["pos_apy_pct"], 2.922, places=2)

        by_lbl = {r["label"]: r for r in res["cadence_rows"]}
        # 1 stake / week needs 120M / (960 * 7) = 17,857.14 GRC -> already met
        self.assertTrue(by_lbl["1 stake / week"]["met"])
        # 1 stake / day needs 120M / 960 = 125,000 GRC -> needs +5,000 more
        self.assertFalse(by_lbl["1 stake / day"]["met"])
        self.assertAlmostEqual(by_lbl["1 stake / day"]["needed_grc"], 125_000.0, places=1)
        self.assertAlmostEqual(by_lbl["1 stake / day"]["delta_grc"], 5_000.0, places=1)

    def test_utxo_strategy_advisor_detects_split_consolidate_and_healthy(self):
        # Single giant UTXO -> Split Recommended
        s_big = staking_calc.recommend_utxo_strategy([{"amount": 50_000.0}, {"amount": 2_000.0}])
        self.assertEqual(s_big["status"], "Split Recommended")
        self.assertGreater(s_big["largest_share_pct"], 90.0)

        # Many small dust UTXOs -> Consolidation Recommended
        dust = [{"amount": 15.0} for _ in range(12)] + [{"amount": 300.0}, {"amount": 300.0}, {"amount": 300.0}]
        s_dust = staking_calc.recommend_utxo_strategy(dust)
        self.assertEqual(s_dust["status"], "Consolidation Recommended")
        self.assertEqual(s_dust["small_count"], 12)

        # Balanced slices -> Healthy
        bal = [{"amount": 4000.0} for _ in range(5)]
        s_ok = staking_calc.recommend_utxo_strategy(bal)
        self.assertEqual(s_ok["status"], "Healthy")

    def test_plan_utxo_split_satoshi_exact_and_validation(self):
        utxo = [{"txid": "a" * 64, "vout": 0, "amount": 10_000.0, "spendable": True}]
        plan, err = coin_control.plan_utxo_split(utxo, 3, fee_grc=0.001)
        self.assertEqual(err, "")
        self.assertEqual(plan["num_slices"], 3)
        self.assertEqual(len(plan["slices"]), 3)
        # Exact satoshi conservation: sum(slices) + fee == input_total
        self.assertAlmostEqual(round(sum(plan["slices"]) + plan["fee_grc"], 8), 10_000.0, places=8)
        self.assertEqual(plan["cooldown_pct_per_stake"], 33.3)

        # Reject invalid slice counts and dust slices
        _, err_lo = coin_control.plan_utxo_split(utxo, 1)
        self.assertTrue(err_lo)
        _, err_hi = coin_control.plan_utxo_split(utxo, 99)
        self.assertTrue(err_hi)
        tiny = [{"txid": "b" * 64, "vout": 0, "amount": 15.0, "spendable": True}]
        _, err_dust = coin_control.plan_utxo_split(tiny, 3)
        self.assertIn("minimum safe slice", err_dust)

    def test_split_utxo_generates_distinct_addresses_and_guards_duplicates(self):
        utxo = [{"txid": "c" * 64, "vout": 1, "amount": 6_000.0, "spendable": True}]
        node = {"name": "Local", "host": "127.0.0.1", "rpc_port": 15715}
        addrs = iter([(True, "S6SplitAddr1"), (True, "S6SplitAddr2"), (True, "S6SplitAddr3")])
        with patch.object(wallet_actions, "generate_new_address", side_effect=lambda *a, **kw: next(addrs)), \
             patch.object(coin_control, "send_raw_coin_control", return_value=(True, "f" * 64)) as mock_send:
            ok, txid = coin_control.split_utxo(node, utxo, 3, fee_grc=0.001)
        self.assertTrue(ok)
        self.assertEqual(txid, "f" * 64)
        mock_send.assert_called_once()
        recipients = mock_send.call_args.args[2]
        self.assertEqual(len(recipients), 3)
        self.assertEqual({a for a, _ in recipients}, {"S6SplitAddr1", "S6SplitAddr2", "S6SplitAddr3"})

        # Duplicate address guard prevents silent output merge
        with patch.object(wallet_actions, "generate_new_address", return_value=(True, "S6SameAddr")):
            ok_dup, err_dup = coin_control.split_utxo(node, utxo, 2)
        self.assertFalse(ok_dup)
        self.assertIn("duplicate", err_dup.lower())

    def test_demo_staking_context_and_tui_what_if_render(self):
        demo_data.enable_demo_mode()
        node = demo_data.get_demo_config()["nodes"][0]
        ctx, err = staking_calc.fetch_staking_context(node, summary={"total": 25_000.0})
        self.assertEqual(err, "")
        self.assertGreater(ctx["net_staking_grc"], 0)
        self.assertGreater(ctx["block_reward_grc"], 0)

        buf = io.StringIO()
        with patch("builtins.input", return_value=""), redirect_stdout(buf):
            terminal_wallet._show_staking_what_if_tui(node, summary={"total": 25_000.0}, utxos=[{"amount": 12500.0}, {"amount": 12500.0}])
        out = buf.getvalue()
        self.assertIn("STAKING WHAT-IF & SPLIT PLANNER", out)
        self.assertIn("1 stake / week", out)


if __name__ == "__main__":
    unittest.main()
