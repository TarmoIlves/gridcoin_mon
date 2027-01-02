"""UTXO Health / Consolidation, Coin Control raw tx builder, and Multi-Recipient `sendmany`.

Security & Post-Quantum invariants:
  - Always delegate address validation to `validateaddress` RPC (no hardcoded address lengths).
  - Cap default consolidation batch at 50 inputs to stay safely inside tx size limits.
  - All RPC errors are scrubbed with redact_secrets().
"""

from core import gridcoin_rpc, wallet_actions
from core.config_manager import redact_secrets

# Gridcoin PoS staking maturity is ~16 hours (~640 blocks at 90s target spacing)
MATURE_CONFIRMATIONS = 640
DEFAULT_FEE_GRC = 0.001
DUST_CHANGE_GRC = 0.0001
MAX_CONSOLIDATION_INPUTS = 50
MAX_SPLIT_OUTPUTS = 25
MIN_SPLIT_SLICE_GRC = 10.0


def _safe_err(exc):
    return redact_secrets(str(exc))


def normalize_utxos(raw_utxos, mature_confs=MATURE_CONFIRMATIONS):
    """Normalize `listunspent` array sorted by amount descending."""
    out = []
    for item in (raw_utxos if isinstance(raw_utxos, list) else []):
        if not isinstance(item, dict):
            continue
        txid = str(item.get("txid") or "").strip()
        if not txid:
            continue
        try:
            vout = int(item.get("vout"))
        except (TypeError, ValueError):
            continue
        try:
            amt = round(float(item.get("amount") or 0.0), 8)
        except (TypeError, ValueError):
            amt = 0.0
        confs = int(item.get("confirmations") or 0)
        spendable = bool(item.get("spendable", True))
        mature = confs >= int(mature_confs)
        out.append({
            "txid": txid,
            "vout": vout,
            "outpoint": f"{txid}:{vout}",
            "txid_short": (txid[:10] + "…" + txid[-6:]) if len(txid) > 18 else txid,
            "address": str(item.get("address") or "").strip(),
            "label": str(item.get("label") or item.get("account") or "").strip(),
            "amount": amt,
            "confirmations": confs,
            "spendable": spendable,
            "mature": mature,
            "age_est_sec": max(0, confs * 90),
            "raw": item,
        })
    out.sort(key=lambda u: (-u["amount"], -u["confirmations"], u["txid"]))
    return out


def summarize_utxos(utxos):
    """Compute mature/immature totals and staking-oriented size buckets."""
    buckets = [
        {"label": "< 10", "min": 0.0, "max": 10.0, "count": 0, "grc": 0.0},
        {"label": "10 – 100", "min": 10.0, "max": 100.0, "count": 0, "grc": 0.0},
        {"label": "100 – 1k", "min": 100.0, "max": 1000.0, "count": 0, "grc": 0.0},
        {"label": "1k – 5k", "min": 1000.0, "max": 5000.0, "count": 0, "grc": 0.0},
        {"label": "5k+", "min": 5000.0, "max": None, "count": 0, "grc": 0.0},
    ]
    total_grc = 0.0
    mature_cnt = 0
    mature_grc = 0.0
    immature_cnt = 0
    immature_grc = 0.0
    spendable_cnt = 0

    for u in (utxos or []):
        amt = float(u.get("amount") or 0.0)
        total_grc += amt
        if u.get("spendable", True):
            spendable_cnt += 1
        if u.get("mature"):
            mature_cnt += 1
            mature_grc += amt
        else:
            immature_cnt += 1
            immature_grc += amt
        for b in buckets:
            hi = b["max"]
            if amt >= b["min"] and (hi is None or amt < hi):
                b["count"] += 1
                b["grc"] = round(b["grc"] + amt, 8)
                break

    return {
        "total_count": len(utxos or []),
        "spendable_count": spendable_cnt,
        "total_grc": round(total_grc, 8),
        "mature_count": mature_cnt,
        "mature_grc": round(mature_grc, 8),
        "immature_count": immature_cnt,
        "immature_grc": round(immature_grc, 8),
        "small_count": buckets[0]["count"] + buckets[1]["count"],
        "buckets": buckets,
    }


def list_utxos(node_cfg, min_conf=0, timeout=10.0):
    """Fetch and normalize wallet UTXOs via `listunspent`."""
    try:
        raw = gridcoin_rpc.rpc_call(node_cfg, "listunspent", [int(min_conf), 9999999], timeout=timeout)
        return normalize_utxos(raw), ""
    except Exception as exc:
        return [], _safe_err(exc)


def send_many_grc(node_cfg, recipients, comment="", timeout=15.0):
    """Send GRC to multiple recipients in one transaction via `sendmany`.

    `recipients`: iterable of `(address, amount)` pairs. Validates every address
    with the daemon's `validateaddress` RPC before broadcasting.
    """
    if not recipients:
        return False, "Add at least one recipient."
    amounts_map = {}
    for raw_addr, raw_amt in recipients:
        addr = str(raw_addr or "").strip()
        if not addr:
            return False, "Recipient address cannot be empty."
        try:
            amt = round(float(raw_amt), 8)
        except (TypeError, ValueError):
            return False, f"Invalid amount for {addr}."
        if amt <= 0:
            return False, f"Amount for {addr} must be greater than 0."
        ok_v, err_v, _info = wallet_actions.validate_address(node_cfg, addr)
        if not ok_v:
            return False, f"{addr}: {err_v}"
        amounts_map[addr] = round(amounts_map.get(addr, 0.0) + amt, 8)

    params = ["", amounts_map]
    c_str = str(comment or "").strip()
    if c_str:
        params.extend([1, c_str])
    try:
        txid = gridcoin_rpc.rpc_call(node_cfg, "sendmany", params, timeout=timeout)
        return True, str(txid or "").strip()
    except Exception as exc:
        return False, _safe_err(exc)


def send_raw_coin_control(
    node_cfg,
    selected_utxos,
    recipients,
    change_address="",
    fee_grc=DEFAULT_FEE_GRC,
    timeout=15.0,
):
    """Build, sign, and broadcast a raw transaction spending explicit UTXO inputs."""
    if not selected_utxos:
        return False, "Select at least one UTXO input."
    if not recipients:
        return False, "Specify at least one destination output."
    try:
        fee = round(float(fee_grc), 8)
    except (TypeError, ValueError):
        return False, "Fee must be a valid number."
    if fee < 0.0001:
        return False, "Fee must be at least 0.0001 GRC."

    inputs = []
    input_total = 0.0
    for u in selected_utxos:
        txid = str(u.get("txid") or "").strip()
        if not txid or u.get("vout") is None:
            return False, "Invalid UTXO entry in selection."
        inputs.append({"txid": txid, "vout": int(u["vout"])})
        input_total += float(u.get("amount") or 0.0)
    input_total = round(input_total, 8)

    outputs = {}
    out_total = 0.0
    for raw_addr, raw_amt in recipients:
        addr = str(raw_addr or "").strip()
        if not addr:
            return False, "Destination address cannot be empty."
        try:
            amt = round(float(raw_amt), 8)
        except (TypeError, ValueError):
            return False, f"Invalid amount for {addr}."
        if amt <= 0:
            return False, f"Amount for {addr} must be greater than 0."
        ok_v, err_v, _info = wallet_actions.validate_address(node_cfg, addr)
        if not ok_v:
            return False, f"{addr}: {err_v}"
        outputs[addr] = round(outputs.get(addr, 0.0) + amt, 8)
        out_total = round(out_total + amt, 8)

    if round(out_total + fee, 8) > input_total:
        return (
            False,
            f"Selected UTXOs ({input_total:.8f}) are less than outputs + fee ({out_total + fee:.8f}).",
        )

    change = round(input_total - out_total - fee, 8)
    if change >= DUST_CHANGE_GRC:
        chg_addr = str(change_address or "").strip()
        if chg_addr:
            ok_c, err_c, _info = wallet_actions.validate_address(node_cfg, chg_addr)
            if not ok_c:
                return False, f"Change address invalid: {err_c}"
        else:
            try:
                chg_addr = str(gridcoin_rpc.rpc_call(node_cfg, "getrawchangeaddress", [], timeout=8.0) or "").strip()
            except Exception:
                ok_g, chg_addr = wallet_actions.generate_new_address(node_cfg, label="change")
                if not ok_g:
                    return False, f"Could not obtain change address: {chg_addr}"
        outputs[chg_addr] = round(outputs.get(chg_addr, 0.0) + change, 8)

    try:
        raw_hex = gridcoin_rpc.rpc_call(node_cfg, "createrawtransaction", [inputs, outputs], timeout=timeout)
        signed = gridcoin_rpc.rpc_call(node_cfg, "signrawtransaction", [raw_hex], timeout=timeout)
        if not isinstance(signed, dict) or not signed.get("complete"):
            return False, "Signing incomplete — ensure wallet is fully unlocked and owns the selected UTXOs."
        txid = gridcoin_rpc.rpc_call(node_cfg, "sendrawtransaction", [signed.get("hex")], timeout=timeout)
        return True, str(txid or "").strip()
    except Exception as exc:
        return False, _safe_err(exc)


def consolidate_utxos(
    node_cfg,
    utxos_to_merge,
    destination_address="",
    fee_grc=DEFAULT_FEE_GRC,
    max_inputs=MAX_CONSOLIDATION_INPUTS,
    timeout=15.0,
):
    """Merge selected UTXOs into a single output on the user's own address."""
    chosen = list(utxos_to_merge or [])[:max(2, int(max_inputs))]
    if len(chosen) < 2:
        return False, "Select at least 2 UTXOs to consolidate."
    try:
        fee = round(float(fee_grc), 8)
    except (TypeError, ValueError):
        return False, "Fee must be a valid number."
    total_in = round(sum(float(u.get("amount") or 0.0) for u in chosen), 8)
    out_amt = round(total_in - fee, 8)
    if out_amt <= 0:
        return False, f"Selected UTXO total ({total_in:.8f}) does not cover fee ({fee:.8f})."

    dest = str(destination_address or "").strip()
    if not dest:
        ok_g, dest = wallet_actions.generate_new_address(node_cfg, label="consolidation")
        if not ok_g:
            return False, f"Could not generate consolidation address: {dest}"

    return send_raw_coin_control(
        node_cfg,
        chosen,
        [(dest, out_amt)],
        change_address=dest,
        fee_grc=fee,
        timeout=timeout,
    )


def plan_utxo_split(selected_utxos, num_slices, fee_grc=DEFAULT_FEE_GRC):
    """Compute a validated Safe UTXO Split preview before broadcasting."""
    chosen = list(selected_utxos or [])
    if not chosen:
        return None, "Select at least 1 spendable UTXO to split."
    if len(chosen) > MAX_CONSOLIDATION_INPUTS:
        return None, f"Select at most {MAX_CONSOLIDATION_INPUTS} UTXOs per split transaction."
    try:
        n = int(num_slices)
    except (TypeError, ValueError):
        return None, "Number of slices must be a whole integer."
    if n < 2 or n > MAX_SPLIT_OUTPUTS:
        return None, f"Slices must be between 2 and {MAX_SPLIT_OUTPUTS}."
    try:
        fee = round(float(fee_grc), 8)
    except (TypeError, ValueError):
        return None, "Fee must be a valid number."
    if fee < 0.0001:
        return None, "Fee must be at least 0.0001 GRC."

    total_in = round(sum(float(u.get("amount") or 0.0) for u in chosen), 8)
    net_total = round(total_in - fee, 8)
    if net_total <= 0:
        return None, f"Selected UTXO total ({total_in:.8f}) does not cover fee ({fee:.8f})."

    # Floor each slice to 8 decimals and absorb any sub-satoshi rounding on slice #1
    base_slice = int((net_total * 1e8) // n) / 1e8
    if base_slice < MIN_SPLIT_SLICE_GRC:
        return (
            None,
            f"Each slice would be {base_slice:,.4f} GRC (minimum safe slice is {MIN_SPLIT_SLICE_GRC:.0f} GRC to avoid dust).",
        )
    remainder = round(net_total - (base_slice * n), 8)
    first_slice = round(base_slice + remainder, 8)
    slices = [first_slice] + [round(base_slice, 8)] * (n - 1)

    return {
        "input_count": len(chosen),
        "input_total_grc": total_in,
        "num_slices": n,
        "fee_grc": fee,
        "net_total_grc": net_total,
        "slice_grc": round(base_slice, 8),
        "first_slice_grc": first_slice,
        "slices": slices,
        "cooldown_pct_per_stake": round(100.0 / n, 1),
    }, ""


def split_utxo(
    node_cfg,
    selected_utxos,
    num_slices,
    fee_grc=DEFAULT_FEE_GRC,
    timeout=15.0,
):
    """Safely split selected UTXO(s) into `num_slices` equal outputs on fresh own wallet addresses.

    Uses distinct `getnewaddress("utxo-split")` destinations so `createrawtransaction`
    produces `num_slices` independent UTXOs cleanly on all Gridcoin daemon versions.
    """
    plan, err = plan_utxo_split(selected_utxos, num_slices, fee_grc=fee_grc)
    if err or not plan:
        return False, err or "Invalid split plan."

    recipients = []
    seen_addrs = set()
    for slice_amt in plan["slices"]:
        ok_g, addr = wallet_actions.generate_new_address(node_cfg, label="utxo-split")
        if not ok_g or not addr:
            return False, f"Could not generate split receive address: {addr}"
        if addr in seen_addrs:
            return False, "Daemon returned duplicate receive address; aborting split to prevent merged outputs."
        seen_addrs.add(addr)
        recipients.append((addr, slice_amt))

    return send_raw_coin_control(
        node_cfg,
        list(selected_utxos),
        recipients,
        change_address=recipients[0][0],
        fee_grc=plan["fee_grc"],
        timeout=timeout,
    )
