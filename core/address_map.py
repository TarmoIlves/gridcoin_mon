"""Wallet Address Balance Map & Common-Ownership Cluster breakdown (`listaddressgroupings`).

Combines Gridcoin's `listaddressgroupings` RPC with `listunspent` UTXO counts,
local Address Book labels, and optional Beacon address highlighting.
"""

from core import coin_control, gridcoin_rpc
from core.config_manager import redact_secrets


def _safe_float(val, default=0.0):
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def build_address_balance_map(groupings_raw, utxos_raw=None, address_book_map=None, beacon_addr=""):
    """Pure-function builder for per-address balance, cluster group & UTXO count breakdown."""
    ab = address_book_map if isinstance(address_book_map, dict) else {}
    b_addr = str(beacon_addr or "").strip()

    # Aggregate UTXO counts & maturity by address
    utxo_by_addr = {}
    for u in (utxos_raw or []):
        if not isinstance(u, dict):
            continue
        addr = str(u.get("address") or "").strip()
        if not addr:
            continue
        rec = utxo_by_addr.setdefault(addr, {"total": 0, "mature": 0, "immature": 0, "amount": 0.0, "label": ""})
        rec["total"] += 1
        amt = _safe_float(u.get("amount"), 0.0)
        rec["amount"] += amt
        is_mat = bool(u.get("mature")) if "mature" in u else (int(u.get("confirmations") or 0) >= coin_control.MATURE_CONFIRMATIONS)
        if is_mat:
            rec["mature"] += 1
        else:
            rec["immature"] += 1
        if not rec["label"] and (u.get("label") or u.get("account")):
            rec["label"] = str(u.get("label") or u.get("account") or "").strip()

    rows_by_addr = {}
    group_count = 0

    for g_idx, cluster in enumerate(groupings_raw if isinstance(groupings_raw, list) else [], 1):
        if not isinstance(cluster, list) or not cluster:
            continue
        group_count += 1
        for entry in cluster:
            if not isinstance(entry, (list, tuple)) or len(entry) < 2:
                continue
            addr = str(entry[0] or "").strip()
            if not addr:
                continue
            bal = round(_safe_float(entry[1], 0.0), 8)
            daemon_lbl = str(entry[2]).strip() if len(entry) >= 3 and entry[2] is not None else ""
            u_info = utxo_by_addr.get(addr, {})
            lbl = str(ab.get(addr) or daemon_lbl or u_info.get("label") or "").strip()
            is_change = not bool(lbl) and (bal > 0 or u_info.get("total", 0) > 0)

            existing = rows_by_addr.get(addr)
            if existing is None:
                rows_by_addr[addr] = {
                    "address": addr,
                    "group_id": g_idx,
                    "label": lbl,
                    "balance": bal,
                    "utxo_count": int(u_info.get("total", 0)),
                    "mature_utxos": int(u_info.get("mature", 0)),
                    "immature_utxos": int(u_info.get("immature", 0)),
                    "is_beacon": bool(b_addr and addr == b_addr),
                    "is_change": is_change,
                    "share_pct": 0.0,
                }
            else:
                existing["balance"] = round(max(existing["balance"], bal), 8)
                if lbl and not existing["label"]:
                    existing["label"] = lbl
                    existing["is_change"] = False

    # Include any address present in `listunspent` that `listaddressgroupings` omitted
    for addr, u_info in utxo_by_addr.items():
        if addr in rows_by_addr:
            continue
        group_count += 1
        lbl = str(ab.get(addr) or u_info.get("label") or "").strip()
        rows_by_addr[addr] = {
            "address": addr,
            "group_id": group_count,
            "label": lbl,
            "balance": round(u_info["amount"], 8),
            "utxo_count": int(u_info["total"]),
            "mature_utxos": int(u_info["mature"]),
            "immature_utxos": int(u_info["immature"]),
            "is_beacon": bool(b_addr and addr == b_addr),
            "is_change": not bool(lbl),
            "share_pct": 0.0,
        }

    rows = list(rows_by_addr.values())
    total_grc = round(sum(r["balance"] for r in rows if r["balance"] > 0), 8)
    total_utxos = sum(r["utxo_count"] for r in rows)
    funded_count = sum(1 for r in rows if r["balance"] > 0)

    for r in rows:
        r["share_pct"] = round((r["balance"] / total_grc) * 100.0, 2) if (total_grc > 0 and r["balance"] > 0) else 0.0

    rows.sort(key=lambda r: (-r["balance"], -r["utxo_count"], r["group_id"], r["address"]))
    return {
        "total_addresses": len(rows),
        "funded_addresses": funded_count,
        "group_count": group_count,
        "total_grc": total_grc,
        "total_utxos": total_utxos,
        "rows": rows,
    }


def fetch_address_balance_map(node_cfg, utxos=None, address_book_map=None, beacon_addr="", timeout=12.0):
    """Fetch `listaddressgroupings` (and `listunspent` if `utxos` not provided) in a single RPC batch."""
    calls = [("listaddressgroupings", [])]
    need_utxos = utxos is None
    if need_utxos:
        calls.append(("listunspent", [0]))
    try:
        res = gridcoin_rpc.rpc_batch(node_cfg, calls, timeout=timeout)
    except Exception as exc:
        return None, redact_secrets(str(exc))

    grp_raw, err_g = res.get(0, (None, None))
    if err_g and not isinstance(grp_raw, list):
        return None, redact_secrets(str(err_g))

    if need_utxos:
        u_raw, _ = res.get(1, (None, None))
        utxos_list = u_raw if isinstance(u_raw, list) else []
    else:
        utxos_list = list(utxos or [])

    data = build_address_balance_map(
        grp_raw if isinstance(grp_raw, list) else [],
        utxos_raw=utxos_list,
        address_book_map=address_book_map,
        beacon_addr=beacon_addr,
    )
    return data, ""
