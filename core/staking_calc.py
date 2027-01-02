"""Pure on-chain PoS Staking 'What-If' Calculator & UTXO Split Advisor (zero pip deps).

Uses live daemon `getstakinginfo` (`netstakingGRCvalue` / `stakeweight`) and
on-chain `listprotocolentries` (`blockreward1` CBR subsidy in Halfords / 1e8)
to estimate expected stake frequency, PoS CBR APY %, target-cadence GRC
requirements, and 16-hour UTXO cooldown exposure.
"""

from core import block_explorer, gridcoin_rpc
from core.config_manager import redact_secrets

BLOCKS_PER_DAY = 960.0        # Gridcoin 90s block target spacing
DAYS_PER_YEAR = 365.25
DEFAULT_BLOCK_REWARD_GRC = 10.0

TARGET_CADENCES = (
    ("1 stake / month", 30.0),
    ("1 stake / 2 weeks", 14.0),
    ("1 stake / week", 7.0),
    ("1 stake / 3 days", 3.0),
    ("1 stake / day", 1.0),
)


def format_stake_eta(days):
    """Format expected days-per-stake into a crisp human string."""
    if days is None or days <= 0:
        return "-"
    if days < (1.0 / 24.0):
        return f"{days * 1440.0:.0f} min"
    if days < 2.0:
        return f"{days * 24.0:.1f} hours"
    if days < 60.0:
        return f"{days:.1f} days"
    if days < 365.25:
        return f"{days / 30.0:.1f} months"
    return f"{days / 365.25:.1f} years"


def calculate_staking_what_if(
    balance_grc,
    net_staking_grc,
    block_reward_grc=DEFAULT_BLOCK_REWARD_GRC,
    utxo_count=1,
):
    """Compute PoS staking frequency, CBR APY %, cooldown impact, and cadence targets."""
    try:
        bal = max(0.0, float(balance_grc or 0.0))
    except (TypeError, ValueError):
        bal = 0.0
    try:
        net_w = max(0.0, float(net_staking_grc or 0.0))
    except (TypeError, ValueError):
        net_w = 0.0
    try:
        cbr = max(0.0, float(block_reward_grc if block_reward_grc is not None else DEFAULT_BLOCK_REWARD_GRC))
    except (TypeError, ValueError):
        cbr = DEFAULT_BLOCK_REWARD_GRC
    slices = max(1, int(utxo_count or 1))

    if bal > 0 and net_w > 0:
        share_pct = (bal / net_w) * 100.0
        stakes_per_day = (bal / net_w) * BLOCKS_PER_DAY
        exp_days = (1.0 / stakes_per_day) if stakes_per_day > 0 else None
        stakes_per_month = stakes_per_day * 30.0
        stakes_per_year = stakes_per_day * DAYS_PER_YEAR
        daily_pos_grc = stakes_per_day * cbr
        monthly_pos_grc = stakes_per_month * cbr
        annual_pos_grc = stakes_per_year * cbr
        pos_apy_pct = (annual_pos_grc / bal) * 100.0
    else:
        share_pct = 0.0
        stakes_per_day = 0.0
        exp_days = None
        stakes_per_month = 0.0
        stakes_per_year = 0.0
        daily_pos_grc = 0.0
        monthly_pos_grc = 0.0
        annual_pos_grc = 0.0
        pos_apy_pct = 0.0

    cadence_rows = []
    for label, target_days in TARGET_CADENCES:
        needed = (net_w / (BLOCKS_PER_DAY * target_days)) if net_w > 0 else 0.0
        delta = needed - bal
        cadence_rows.append({
            "label": label,
            "target_days": target_days,
            "needed_grc": round(needed, 2),
            "delta_grc": round(delta, 2),
            "met": (net_w > 0 and bal >= needed),
        })

    cooldown_pct = round(100.0 / slices, 1)
    avg_slice_grc = round(bal / slices, 2) if bal > 0 else 0.0

    return {
        "balance_grc": round(bal, 8),
        "net_staking_grc": round(net_w, 2),
        "block_reward_grc": round(cbr, 8),
        "utxo_count": slices,
        "avg_slice_grc": avg_slice_grc,
        "cooldown_pct": cooldown_pct,
        "network_share_pct": round(share_pct, 5),
        "stakes_per_day": round(stakes_per_day, 4),
        "stakes_per_month": round(stakes_per_month, 2),
        "stakes_per_year": round(stakes_per_year, 2),
        "expected_days": round(exp_days, 3) if exp_days is not None else None,
        "eta_str": format_stake_eta(exp_days),
        "daily_pos_grc": round(daily_pos_grc, 4),
        "monthly_pos_grc": round(monthly_pos_grc, 2),
        "annual_pos_grc": round(annual_pos_grc, 2),
        "pos_apy_pct": round(pos_apy_pct, 3),
        "cadence_rows": cadence_rows,
    }


def recommend_utxo_strategy(utxos):
    """Evaluate wallet UTXO concentration and suggest an optimal split/consolidation target."""
    items = list(utxos or [])
    total_grc = sum(float(u.get("amount") or 0.0) for u in items)
    if not items or total_grc <= 0:
        return {
            "status": "Empty",
            "recommended_slices": 1,
            "largest_grc": 0.0,
            "largest_share_pct": 0.0,
            "small_count": 0,
            "advice": "No spendable UTXOs found.",
        }

    largest = max(float(u.get("amount") or 0.0) for u in items)
    largest_pct = (largest / total_grc) * 100.0
    small_cnt = sum(1 for u in items if float(u.get("amount") or 0.0) < 100.0)

    # Target ~2,500–5,000 GRC slices for larger wallets; smaller sensible slices for 500–5k GRC
    if total_grc >= 100_000:
        target_slice = 5000.0
    elif total_grc >= 15_000:
        target_slice = 3000.0
    elif total_grc >= 3_000:
        target_slice = 1500.0
    else:
        target_slice = 500.0

    rec_slices = max(1, min(20, int(round(total_grc / target_slice))))
    if total_grc >= 1000.0 and rec_slices < 2:
        rec_slices = 2

    if largest >= 1000.0 and largest_pct > 55.0:
        split_n = max(2, min(15, int(round(largest / target_slice)) or 2))
        status = "Split Recommended"
        advice = (
            f"Largest UTXO holds {largest_pct:.0f}% ({largest:,.0f} GRC) — each stake locks it for 16h. "
            f"Consider splitting it into {split_n} slices (~{largest / split_n:,.0f} GRC each)."
        )
    elif small_cnt >= 10:
        status = "Consolidation Recommended"
        advice = (
            f"{small_cnt} small UTXOs (<100 GRC) detected. Consolidating small inputs reduces tx bloat "
            f"and improves staking efficiency."
        )
    else:
        status = "Healthy"
        advice = (
            f"Well balanced ({len(items)} UTXOs, largest is {largest_pct:.0f}% of balance). "
            f"Each stake cycles only a portion of your balance into 16h cooldown."
        )

    return {
        "status": status,
        "recommended_slices": rec_slices,
        "largest_grc": round(largest, 4),
        "largest_share_pct": round(largest_pct, 1),
        "small_count": small_cnt,
        "advice": advice,
    }


def fetch_staking_context(node_cfg, summary=None, timeout=8.0):
    """Fetch live network staking GRC value and current on-chain CBR `blockreward1`."""
    s = summary if isinstance(summary, dict) else {}
    net_grc = 0.0
    wallet_grc = float(s.get("total") or s.get("balance") or 0.0)
    cbr = DEFAULT_BLOCK_REWARD_GRC
    cbr_source = "default"

    try:
        si = gridcoin_rpc.rpc_call(node_cfg, "getstakinginfo", [], timeout=timeout)
        if isinstance(si, dict):
            if si.get("netstakingGRCvalue") is not None:
                net_grc = float(si.get("netstakingGRCvalue") or 0.0)
            elif si.get("netstakeweight") is not None:
                # Older RPC fallback: netstakeweight may be in satoshis or GRC
                nw = float(si.get("netstakeweight") or 0.0)
                net_grc = (nw / 1e8) if nw > 1e11 else nw
            sw = si.get("stakeweight")
            if isinstance(sw, dict) and sw.get("valuesum") is not None and wallet_grc <= 0:
                wallet_grc = float(sw.get("valuesum") or 0.0)
    except Exception:
        pass

    if net_grc <= 0 and s.get("net_weight"):
        nw = float(s.get("net_weight") or 0.0)
        net_grc = (nw / 1e8) if nw > 1e11 else nw

    # Read exact on-chain CBR (`blockreward1` in Halfords / 1e8) when available
    try:
        proto, perr = block_explorer.fetch_protocol_rules(node_cfg, timeout=min(6.0, timeout))
        if not perr and isinstance(proto, dict):
            for entry in (proto.get("entries") or []):
                if str(entry.get("key") or "").lower() == "blockreward1":
                    raw_v = str(entry.get("raw_value") or "").strip()
                    if raw_v.isdigit():
                        val_grc = int(raw_v) / 1e8
                        if val_grc > 0:
                            cbr = round(val_grc, 8)
                            cbr_source = "on-chain blockreward1"
                    break
    except Exception:
        pass

    return {
        "wallet_grc": round(wallet_grc, 4),
        "net_staking_grc": round(net_grc, 2),
        "block_reward_grc": cbr,
        "cbr_source": cbr_source,
    }, ""
