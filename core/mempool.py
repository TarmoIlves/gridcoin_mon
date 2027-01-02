"""Pure on-chain Mempool & Pending MRC / Transaction Inspector (zero pip deps).

Queries `getrawmempool true` (with automatic fallback to `getrawmempool false`),
optional `getmempoolinfo`, recent 0-conf wallet transactions (`listtransactions`),
and a bounded batch of `getrawtransaction <txid> 1` calls to decode live
unconfirmed transfers, pending MRC requests, beacons, votes, polls, and protocol
contracts without hammering the daemon.
"""

import time

from core import block_explorer, gridcoin_rpc
from core.config_manager import redact_secrets

MAX_DECODE_TXS = 25

FILTER_MODES = (
    ("all", "All"),
    ("mrc", "MRC"),
    ("contracts", "Contracts"),
    ("transfers", "Transfers"),
    ("mine", "Mine"),
)


def _safe_err(exc):
    return redact_secrets(str(exc))


def _fmt_age_short(age_sec):
    try:
        s = max(0, int(age_sec))
    except (TypeError, ValueError):
        return "-"
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m {s % 60:02d}s"
    h = s // 3600
    m = (s % 3600) // 60
    return f"{h}h {m:02d}m"


def _classify_mempool_tx(decoded_summary, raw_entry):
    """Classify a mempool transaction into MRC / Beacon / Vote / Poll / Protocol / Transfer."""
    contracts = (decoded_summary or {}).get("contracts") or []
    types_low = [str(c.get("type") or "").strip().lower() for c in contracts if isinstance(c, dict)]
    if isinstance(raw_entry, dict):
        ct_list = raw_entry.get("contract_types")
        if isinstance(ct_list, list):
            for ct in ct_list:
                s = str(ct or "").strip().lower()
                if s and s not in types_low:
                    types_low.append(s)

    for tl in types_low:
        if "mrc" in tl:
            return "MRC"
    if isinstance(raw_entry, dict) and (raw_entry.get("mrc") or raw_entry.get("is_mrc")):
        return "MRC"
    for tl in types_low:
        if "beacon" in tl:
            return "Beacon"
    for tl in types_low:
        if "vote" in tl:
            return "Vote"
    for tl in types_low:
        if "poll" in tl:
            return "Poll"
    if types_low:
        return "Protocol"
    return "Transfer"


def _extract_cpid_and_summary(decoded_summary, category, raw_entry):
    """Build a concise one-line human description and extract any linked CPID."""
    ds = decoded_summary if isinstance(decoded_summary, dict) else {}
    re_d = raw_entry if isinstance(raw_entry, dict) else {}
    contracts = ds.get("contracts") or []
    cpid = str(
        re_d.get("mrc_cpid")
        or re_d.get("beacon_cpid")
        or ds.get("cpid")
        or ""
    ).strip()

    for c in contracts:
        if not isinstance(c, dict):
            continue
        c_cpid = str(c.get("cpid") or "").strip()
        if c_cpid and not cpid:
            cpid = c_cpid
        detail = str(c.get("detail") or "").strip()
        action = str(c.get("action") or "").strip()
        ctype = str(c.get("type") or category).strip()
        if detail:
            prefix = f"{ctype} ({action}): " if action else f"{ctype}: "
            return cpid, prefix + detail
        if action:
            return cpid, f"{ctype} ({action})"

    if category == "MRC":
        mf = re_d.get("mrc_fee")
        fee_s = f", MRC fee {float(mf):,.4f}" if mf is not None else ""
        return cpid, (f"Pending MRC ({cpid[:10]}…{fee_s})" if cpid else f"Pending Manual Research Claim{fee_s}")
    if category == "Beacon" and cpid:
        return cpid, f"Beacon advertisement ({cpid[:10]}…)"
    if category == "Transfer":
        vouts = ds.get("outputs") or []
        addrs = [str(o.get("address") or "") for o in vouts if isinstance(o, dict) and o.get("address")]
        if addrs:
            first = addrs[0]
            short_a = (first[:10] + "…" + first[-5:]) if len(first) > 18 else first
            extra = f" (+{len(addrs) - 1})" if len(addrs) > 1 else ""
            return cpid, f"→ {short_a}{extra}"
        deps = raw_entry.get("depends") if isinstance(raw_entry, dict) else None
        if isinstance(deps, list) and deps:
            return cpid, f"Unconfirmed transfer ({len(deps)} parent tx)"
        return cpid, "Unconfirmed transfer"
    return cpid, f"{category} contract"


def normalize_mempool(
    raw_mempool,
    decoded_map=None,
    my_txids=None,
    mempool_info=None,
    now_ts=None,
):
    """Normalize `getrawmempool` + decoded transaction metadata into a UI-ready snapshot."""
    now = int(now_ts if now_ts is not None else time.time())
    dmap = decoded_map if isinstance(decoded_map, dict) else {}
    mine_set = {str(t).strip().lower() for t in (my_txids or ()) if t}

    raw_items = []
    if isinstance(raw_mempool, dict):
        for txid, meta in raw_mempool.items():
            raw_items.append((str(txid).strip(), meta if isinstance(meta, dict) else {}))
    elif isinstance(raw_mempool, list):
        for txid in raw_mempool:
            if isinstance(txid, str) and txid.strip():
                raw_items.append((txid.strip(), {}))

    entries = []
    total_bytes = 0
    total_fee = 0.0
    mrc_count = 0
    contract_count = 0
    transfer_count = 0
    mine_count = 0

    for txid, meta in raw_items:
        tid_low = txid.lower()
        raw_tx = dmap.get(txid) or dmap.get(tid_low)
        decoded_summary = None
        if isinstance(raw_tx, dict):
            decoded_summary = block_explorer.summarize_decoded_tx(raw_tx)

        category = _classify_mempool_tx(decoded_summary, meta)
        is_mrc = category == "MRC"
        is_contract = category != "Transfer"
        is_mine = tid_low in mine_set

        try:
            size_b = int(meta.get("size") or meta.get("vsize") or (decoded_summary or {}).get("size") or 0)
        except (TypeError, ValueError):
            size_b = 0

        try:
            fee_grc = abs(float(meta.get("fee") or meta.get("modifiedfee") or 0.0))
        except (TypeError, ValueError):
            fee_grc = 0.0
        try:
            mrc_fee_grc = abs(float(meta.get("mrc_fee") or 0.0))
        except (TypeError, ValueError):
            mrc_fee_grc = 0.0
        if is_mrc and mrc_fee_grc > fee_grc:
            fee_grc = mrc_fee_grc

        try:
            tx_time = int(meta.get("time") or (decoded_summary or {}).get("time") or 0)
        except (TypeError, ValueError):
            tx_time = 0
        age_sec = max(0, now - tx_time) if tx_time > 0 else 0

        try:
            amt_grc = float((decoded_summary or {}).get("total_out") or 0.0)
        except (TypeError, ValueError):
            amt_grc = 0.0

        fee_rate_sat_b = round((fee_grc * 1e8) / size_b, 2) if (size_b > 0 and fee_grc > 0) else 0.0
        try:
            feerate_kb = float(meta.get("feerate")) if meta.get("feerate") is not None else None
        except (TypeError, ValueError):
            feerate_kb = None
        try:
            entry_height = int(meta.get("height") or 0)
        except (TypeError, ValueError):
            entry_height = 0
        unbroadcast = bool(meta.get("unbroadcast", False))
        deps = meta.get("depends") if isinstance(meta.get("depends"), list) else []
        cpid, summary = _extract_cpid_and_summary(decoded_summary, category, meta)
        if unbroadcast:
            summary = f"[UNBROADCAST] {summary}"

        total_bytes += size_b
        total_fee += fee_grc
        if is_mrc:
            mrc_count += 1
        if is_contract:
            contract_count += 1
        else:
            transfer_count += 1
        if is_mine:
            mine_count += 1

        txid_short = (txid[:10] + "…" + txid[-6:]) if len(txid) > 18 else txid
        entries.append({
            "txid": txid,
            "txid_short": txid_short,
            "category": category,
            "is_contract": is_contract,
            "is_mrc": is_mrc,
            "is_mine": is_mine,
            "amount_grc": round(amt_grc, 8),
            "fee_grc": round(fee_grc, 8),
            "mrc_fee_grc": round(mrc_fee_grc, 8),
            "size_bytes": size_b,
            "fee_rate_sat_b": fee_rate_sat_b,
            "feerate_kb": feerate_kb,
            "entry_height": entry_height,
            "unbroadcast": unbroadcast,
            "time": tx_time,
            "age_sec": age_sec,
            "age_str": _fmt_age_short(age_sec) if tx_time > 0 else "-",
            "depends_count": len(deps),
            "cpid": cpid,
            "summary": summary,
            "decoded_summary": decoded_summary,
            "raw_entry": meta,
        })

    # Newest first, with own wallet txs and MRC surfacing clearly on ties
    entries.sort(key=lambda e: (-e["time"], 0 if e["is_mine"] else 1, 0 if e["is_mrc"] else 1, e["txid"]))

    info = mempool_info if isinstance(mempool_info, dict) else {}
    min_relay_fee = None
    for k in ("mempoolminfee", "minrelaytxfee"):
        if k in info:
            try:
                min_relay_fee = float(info[k])
                break
            except (TypeError, ValueError):
                pass
    max_mempool = None
    if "maxmempool" in info:
        try:
            max_mempool = int(info["maxmempool"])
        except (TypeError, ValueError):
            pass

    decoded_count = sum(1 for e in entries if e["decoded_summary"] is not None)
    return {
        "total_count": len(entries),
        "decoded_count": decoded_count,
        "truncated": len(entries) > decoded_count and decoded_count > 0,
        "total_bytes": total_bytes,
        "total_fee_grc": round(total_fee, 8),
        "mrc_count": mrc_count,
        "contract_count": contract_count,
        "transfer_count": transfer_count,
        "mine_count": mine_count,
        "min_relay_fee": min_relay_fee,
        "mempool_bytes_limit": max_mempool,
        "entries": entries,
    }


def filter_mempool_entries(entries, category_filter="all", query=""):
    """Filter normalized mempool entries by category pill and case-insensitive text query."""
    fmode = (category_filter or "all").strip().lower()
    q = (query or "").strip().lower()
    out = []
    for e in (entries or []):
        if fmode == "mrc" and not e.get("is_mrc"):
            continue
        elif fmode == "contracts" and not e.get("is_contract"):
            continue
        elif fmode == "transfers" and e.get("is_contract"):
            continue
        elif fmode == "mine" and not e.get("is_mine"):
            continue
        if q:
            hay = " ".join((
                str(e.get("txid") or ""),
                str(e.get("category") or ""),
                str(e.get("cpid") or ""),
                str(e.get("summary") or ""),
            )).lower()
            if q not in hay:
                continue
        out.append(e)
    return out


def fetch_mempool(node_cfg, max_decode=MAX_DECODE_TXS, timeout=10.0):
    """Fetch live mempool snapshot, cross-reference wallet 0-conf txs, and decode top entries."""
    try:
        raw_mp = gridcoin_rpc.rpc_call(node_cfg, "getrawmempool", [True], timeout=timeout)
    except Exception:
        try:
            raw_mp = gridcoin_rpc.rpc_call(node_cfg, "getrawmempool", [], timeout=timeout)
        except Exception as exc:
            return None, _safe_err(exc)

    mempool_info = None
    try:
        info = gridcoin_rpc.rpc_call(node_cfg, "getmempoolinfo", [], timeout=min(5.0, timeout))
        if isinstance(info, dict):
            mempool_info = info
    except Exception:
        pass

    my_txids = set()
    try:
        recent_txs = gridcoin_rpc.rpc_call(node_cfg, "listtransactions", ["*", 25, 0, True], timeout=min(6.0, timeout))
        if isinstance(recent_txs, list):
            for tx in recent_txs:
                if isinstance(tx, dict) and int(tx.get("confirmations") or 0) == 0 and tx.get("txid"):
                    my_txids.add(str(tx["txid"]).strip().lower())
    except Exception:
        pass

    # Pick newest txids up to max_decode for pipelined decoding
    if isinstance(raw_mp, dict):
        ordered_ids = sorted(
            raw_mp.keys(),
            key=lambda tid: (
                0 if str(tid).lower() in my_txids else 1,
                -int((raw_mp.get(tid) or {}).get("time") or 0) if isinstance(raw_mp.get(tid), dict) else 0,
            ),
        )
    elif isinstance(raw_mp, list):
        ordered_ids = [str(t) for t in raw_mp if isinstance(t, str)]
    else:
        ordered_ids = []

    to_decode = ordered_ids[: max(0, int(max_decode))]
    decoded_map = {}
    if to_decode:
        batch_calls = [("getrawtransaction", [tid, 1]) for tid in to_decode]
        try:
            batch_res = gridcoin_rpc.rpc_batch(node_cfg, batch_calls, timeout=timeout)
            for idx, tid in enumerate(to_decode):
                res, err = batch_res.get(idx, (None, "missing"))
                if not err and isinstance(res, dict):
                    decoded_map[tid] = res
        except Exception:
            pass

    return normalize_mempool(
        raw_mp,
        decoded_map=decoded_map,
        my_txids=my_txids,
        mempool_info=mempool_info,
    ), ""
