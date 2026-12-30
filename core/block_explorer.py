"""Arbitrary Block Explorer & Superblock Analysis engine (100% Python stdlib).

Shared single source of truth for GTK 4 and Terminal TUI:
  - O(1) arbitrary block lookup by height, 64-char hash, 'latest'/'tip', or 'superblock'/'sb'
  - Block navigation helpers (previous/next height & hash) and structured detail formatting
  - Superblock health analysis: historical intervals, overdue detection, beacon & magnitude
    deltas, latest-vs-previous comparison, scraper convergence report, and project contract
    breakdown (zero local database required).
"""

import datetime
import re

from core import gridcoin_rpc
from core.ssh_remote import redact_secrets

_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_HEX32_RE = re.compile(r"^[0-9a-fA-F]{32}$")
_DATE_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?(?:Z| UTC)?$",
    re.IGNORECASE,
)

SB_LOOKBACK_CHOICES = (14, 30, 60, 90)
SB_EXPECTED_HOURS = 24.0
SB_LATE_HOURS = 28.0


def _safe_float(val, default=0.0):
    try:
        if val is None or val == "":
            return default
        return float(val)
    except (TypeError, ValueError):
        return default


def _safe_int(val, default=0):
    try:
        if val is None or val == "":
            return default
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _parse_sb_timestamp(date_str):
    """Parse Gridcoin superblock `date` strings (UTC) into Unix timestamp or 0."""
    s = str(date_str or "").strip()
    if not s:
        return 0
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S",
        "%m-%d-%Y %H:%M:%S",
        "%Y/%m/%d %H:%M:%S",
    ):
        try:
            dt = datetime.datetime.strptime(s[:19], fmt)
            return int(dt.replace(tzinfo=datetime.timezone.utc).timestamp())
        except ValueError:
            continue
    return 0


def normalize_block_detail(raw_blk):
    """Enrich `gridcoin_rpc._extract_block_entry(raw_blk)` with explorer-specific fields."""
    if not isinstance(raw_blk, dict):
        return {}
    entry = gridcoin_rpc._extract_block_entry(raw_blk)
    claim = raw_blk.get("claim") if isinstance(raw_blk.get("claim"), dict) else {}
    txs_raw = raw_blk.get("tx")
    txids = []
    if isinstance(txs_raw, list):
        for item in txs_raw:
            if isinstance(item, str):
                txids.append(item)
            elif isinstance(item, dict) and item.get("txid"):
                txids.append(str(item["txid"]))

    q_hash = str(claim.get("quorum_hash") or raw_blk.get("quorum_hash") or "").strip()
    if q_hash and not q_hash.strip("0"):
        q_hash = ""

    entry.update({
        "next_hash": str(raw_blk.get("nextblockhash") or "").strip(),
        "merkleroot": str(raw_blk.get("merkleroot") or "").strip(),
        "bits": str(raw_blk.get("bits") or "").strip(),
        "nonce": raw_blk.get("nonce", ""),
        "block_subsidy": _safe_float(claim.get("block_subsidy"), 0.0),
        "magnitude_unit": _safe_float(claim.get("magnitude_unit"), 0.0),
        "quorum_hash": q_hash,
        "txids": txids,
        "superblock_raw": raw_blk.get("superblock") if isinstance(raw_blk.get("superblock"), dict) else None,
    })
    return entry


def parse_block_query(query):
    """Parse a universal explorer query into `(kind, value, err)`.

    Supported inputs:
      - Block height: `3400000`, `#3,400,000`, `0` -> `("height", int_height, "")`
      - 64-char hex (block hash or TxID) -> `("hash", lower_hex, "")`
      - 32-char hex CPID -> `("cpid", lower_cpid, "")`
      - UTC Date/Time: `2026-12-25` or `2026-12-25 14:30` -> `("date", unix_ts, "")`
      - Keywords: `latest` / `tip` / `head` -> `("latest", None, "")`
      - Keywords: `superblock` / `sb` / `lastsb` -> `("superblock", None, "")`
    """
    raw = str(query if query is not None else "").strip()
    if not raw:
        return None, None, "Enter a block height, 64-char hash/TxID, 32-char CPID, date (YYYY-MM-DD), 'latest', or 'superblock'."
    low = raw.lower()
    if low in ("latest", "tip", "head", "best"):
        return "latest", None, ""
    if low in ("superblock", "sb", "lastsb", "last_superblock"):
        return "superblock", None, ""
    if _HEX64_RE.match(raw):
        return "hash", low, ""
    if _HEX32_RE.match(raw):
        return "cpid", low, ""

    dm = _DATE_RE.match(raw)
    if dm:
        try:
            y, mo, d = int(dm.group(1)), int(dm.group(2)), int(dm.group(3))
            hh = int(dm.group(4) or 0)
            mm = int(dm.group(5) or 0)
            ss = int(dm.group(6) or 0)
            dt = datetime.datetime(y, mo, d, hh, mm, ss, tzinfo=datetime.timezone.utc)
            return "date", int(dt.timestamp()), ""
        except ValueError as exc:
            return None, None, f"Invalid date/time: {exc}"

    cleaned = raw.lstrip("#").replace(",", "").replace("_", "").replace(" ", "")
    if cleaned.isdigit():
        h = int(cleaned)
        if h < 0:
            return None, None, "Block height must be >= 0."
        return "height", h, ""

    return None, None, "Invalid query. Use height, 64-char hash/TxID, 32-char CPID, YYYY-MM-DD date, 'latest', or 'superblock'."


def find_block_by_timestamp(node_cfg, target_ts, timeout=12.0):
    """Binary search `getblockbynumber` to find the block closest to UTC `target_ts` (~22 RPCs)."""
    try:
        tip_h = _safe_int(gridcoin_rpc.rpc_call(node_cfg, "getblockcount", [], timeout=timeout), -1)
        if tip_h < 0:
            return None, "Daemon did not return a valid best block height."

        def _fetch_h(h):
            try:
                return gridcoin_rpc.rpc_call(node_cfg, "getblockbynumber", [int(h), False], timeout=timeout)
            except Exception:
                bh = gridcoin_rpc.rpc_call(node_cfg, "getblockhash", [int(h)], timeout=timeout)
                return gridcoin_rpc.rpc_call(node_cfg, "getblock", [str(bh).strip(), False], timeout=timeout)

        tip_blk = _fetch_h(tip_h)
        if not isinstance(tip_blk, dict):
            return None, "Could not fetch chain tip block."
        if _safe_int(tip_blk.get("time"), 0) <= target_ts:
            return normalize_block_detail(tip_blk), ""

        lo = 1 if tip_h >= 1 else 0
        lo_blk = _fetch_h(lo)
        if isinstance(lo_blk, dict) and _safe_int(lo_blk.get("time"), 0) >= target_ts:
            return normalize_block_detail(lo_blk), ""

        hi = tip_h
        best_blk = tip_blk
        best_diff = abs(_safe_int(tip_blk.get("time"), 0) - target_ts)
        for _ in range(28):
            if lo > hi:
                break
            mid = (lo + hi) // 2
            blk = _fetch_h(mid)
            if not isinstance(blk, dict):
                break
            b_ts = _safe_int(blk.get("time"), 0)
            diff = abs(b_ts - target_ts)
            if diff < best_diff:
                best_diff = diff
                best_blk = blk
            if b_ts < target_ts:
                lo = mid + 1
            elif b_ts > target_ts:
                hi = mid - 1
            else:
                return normalize_block_detail(blk), ""
        return normalize_block_detail(best_blk), ""
    except Exception as exc:
        return None, redact_secrets(str(exc))


def lookup_block(node_cfg, query, timeout=10.0):
    """Fetch any single block O(1) via JSON-RPC (`getblockbynumber`, `getblock`, or date binary search).

    Returns `(block_dict, err_str)`. Never writes to disk or maintains heavy caches.
    """
    kind, val, perr = parse_block_query(query)
    if perr:
        return None, perr
    if kind == "cpid":
        return None, "CPID queries should be opened with CPID Inspector."
    if kind == "date":
        return find_block_by_timestamp(node_cfg, val, timeout=max(timeout, 12.0))

    try:
        if kind == "latest":
            tip = gridcoin_rpc.rpc_call(node_cfg, "getblockcount", [], timeout=timeout)
            val = _safe_int(tip, -1)
            if val < 0:
                return None, "Daemon did not return a valid best block height."
            kind = "height"
        elif kind == "superblock":
            sb = gridcoin_rpc.rpc_call(node_cfg, "superblockage", [], timeout=timeout)
            val = _safe_int((sb or {}).get("Superblock Block Number") if isinstance(sb, dict) else 0, -1)
            if val <= 0:
                return None, "Could not determine latest superblock height from daemon."
            kind = "height"

        raw_blk = None
        if kind == "height":
            try:
                raw_blk = gridcoin_rpc.rpc_call(node_cfg, "getblockbynumber", [int(val), False], timeout=timeout)
            except Exception as exc_num:
                # Fallback to getblockhash -> getblock for maximum compatibility
                try:
                    bh = gridcoin_rpc.rpc_call(node_cfg, "getblockhash", [int(val)], timeout=timeout)
                    if isinstance(bh, str) and bh.strip():
                        raw_blk = gridcoin_rpc.rpc_call(node_cfg, "getblock", [bh.strip(), False], timeout=timeout)
                    else:
                        return None, redact_secrets(str(exc_num))
                except Exception as exc_fb:
                    return None, redact_secrets(str(exc_fb))
        else:
            raw_blk = gridcoin_rpc.rpc_call(node_cfg, "getblock", [val, False], timeout=timeout)

        if not isinstance(raw_blk, dict):
            return None, "Daemon returned an unexpected block payload."
        return normalize_block_detail(raw_blk), ""
    except Exception as exc:
        return None, redact_secrets(str(exc))


def summarize_decoded_tx(tx_obj):
    """Parse a decoded Gridcoin transaction dict (from `getblock true` or `getrawtransaction 1`)."""
    if not isinstance(tx_obj, dict):
        return None
    txid = str(tx_obj.get("txid") or "").strip()
    vins = tx_obj.get("vin") if isinstance(tx_obj.get("vin"), list) else []
    vouts = tx_obj.get("vout") if isinstance(tx_obj.get("vout"), list) else []
    contracts_raw = tx_obj.get("contracts") if isinstance(tx_obj.get("contracts"), list) else []

    is_coinbase = any(isinstance(v, dict) and ("coinbase" in v) for v in vins)
    outputs = []
    total_out = 0.0
    has_nonstd_empty = False
    for idx, vo in enumerate(vouts):
        if not isinstance(vo, dict):
            continue
        val = _safe_float(vo.get("value"), 0.0)
        total_out += val
        spk = vo.get("scriptPubKey") if isinstance(vo.get("scriptPubKey"), dict) else {}
        otype = str(spk.get("type") or "")
        addrs = spk.get("addresses") if isinstance(spk.get("addresses"), list) else []
        if not addrs and spk.get("address"):
            addrs = [str(spk["address"])]
        if idx == 0 and val == 0.0 and otype in ("nonstandard", "nulldata", ""):
            has_nonstd_empty = True
        addr_disp = ", ".join(str(a) for a in addrs) if addrs else (otype or "script")
        outputs.append({
            "n": _safe_int(vo.get("n"), idx),
            "value": round(val, 8),
            "addresses": [str(a) for a in addrs],
            "address_display": addr_disp,
            "type": otype,
        })

    is_coinstake = (not is_coinbase) and has_nonstd_empty and len(vouts) >= 2

    contracts = []
    for c in contracts_raw:
        if not isinstance(c, dict):
            continue
        ctype = str(c.get("type") or c.get("contract_type") or "contract").strip()
        action = str(c.get("action") or "").strip()
        body = c.get("body") if isinstance(c.get("body"), dict) else c
        summary_parts = []
        for k in ("cpid", "address", "title", "poll_title", "project", "name", "key", "value", "status", "fee", "claim"):
            v = body.get(k)
            if v is not None and v != "" and not isinstance(v, (dict, list)):
                summary_parts.append(f"{k}={v}")
        contracts.append({
            "type": ctype,
            "action": action,
            "summary": ", ".join(summary_parts[:5]) if summary_parts else f"{ctype} ({action or 'payload'})",
            "raw": c,
        })

    if contracts:
        kind = f"Contract: {contracts[0]['type']}"
    elif is_coinstake:
        kind = "CoinStake"
    elif is_coinbase:
        kind = "CoinBase"
    else:
        kind = "Transfer"

    return {
        "txid": txid,
        "txid_short": (txid[:10] + "…" + txid[-6:]) if len(txid) > 18 else txid,
        "version": tx_obj.get("version", ""),
        "time": _safe_int(tx_obj.get("time"), 0),
        "size": _safe_int(tx_obj.get("size"), 0),
        "confirmations": _safe_int(tx_obj.get("confirmations"), 0),
        "blockhash": str(tx_obj.get("blockhash") or ""),
        "kind": kind,
        "is_coinbase": is_coinbase,
        "is_coinstake": is_coinstake,
        "vin_count": len(vins),
        "vout_count": len(outputs),
        "total_out": round(total_out, 8),
        "outputs": outputs,
        "contracts": contracts,
        "raw": tx_obj,
    }


def fetch_block_transactions(node_cfg, block_dict, timeout=12.0):
    """Fetch & decode all transactions + Gridcoin contracts inside a block via `getblock <hash> true`.

    Works on every Gridcoin full node WITHOUT requiring `txindex=1`.
    Returns `(decoded_list, err_str)`.
    """
    b = block_dict if isinstance(block_dict, dict) else {}
    bhash = str(b.get("hash") or "").strip()
    height = _safe_int(b.get("height"), -1)
    if not bhash and height < 0:
        return [], "Missing block hash/height."
    try:
        if bhash:
            raw_blk = gridcoin_rpc.rpc_call(node_cfg, "getblock", [bhash, True], timeout=timeout)
        else:
            raw_blk = gridcoin_rpc.rpc_call(node_cfg, "getblockbynumber", [height, True], timeout=timeout)
        if not isinstance(raw_blk, dict):
            return [], "Daemon returned unexpected verbose block payload."
        txs = raw_blk.get("tx") if isinstance(raw_blk.get("tx"), list) else []
        out = []
        for item in txs:
            if isinstance(item, dict):
                s = summarize_decoded_tx(item)
                if s:
                    if not s["blockhash"] and bhash:
                        s["blockhash"] = bhash
                    out.append(s)
            elif isinstance(item, str):
                out.append({
                    "txid": item,
                    "txid_short": (item[:10] + "…" + item[-6:]) if len(item) > 18 else item,
                    "kind": "TxID",
                    "vin_count": 0,
                    "vout_count": 0,
                    "total_out": 0.0,
                    "outputs": [],
                    "contracts": [],
                    "blockhash": bhash,
                    "raw": {"txid": item},
                })
        return out, ""
    except Exception as exc:
        return [], redact_secrets(str(exc))


def lookup_transaction(node_cfg, txid, timeout=10.0):
    """Lookup a transaction by 64-char TxID (`getrawtransaction` -> `gettransaction` + block decode)."""
    tid = str(txid or "").strip().lower()
    if not _HEX64_RE.match(tid):
        return None, "Invalid 64-character TxID."
    err_raw = ""
    try:
        res = gridcoin_rpc.rpc_call(node_cfg, "getrawtransaction", [tid, 1], timeout=timeout)
        if isinstance(res, dict) and res.get("txid"):
            return summarize_decoded_tx(res), ""
    except Exception as exc:
        err_raw = redact_secrets(str(exc))

    # Fallback: wallet transaction via `gettransaction` (works without txindex=1)
    try:
        wtx = gridcoin_rpc.rpc_call(node_cfg, "gettransaction", [tid], timeout=timeout)
        if isinstance(wtx, dict) and wtx.get("txid"):
            bh = str(wtx.get("blockhash") or "").strip()
            if bh:
                decoded, _ = fetch_block_transactions(node_cfg, {"hash": bh}, timeout=timeout)
                for d in decoded:
                    if d["txid"].lower() == tid:
                        d["confirmations"] = _safe_int(wtx.get("confirmations"), d.get("confirmations", 0))
                        return d, ""
            return {
                "txid": str(wtx.get("txid")),
                "txid_short": f"{tid[:10]}…{tid[-6:]}",
                "version": "",
                "time": _safe_int(wtx.get("time"), 0),
                "size": 0,
                "confirmations": _safe_int(wtx.get("confirmations"), 0),
                "blockhash": bh,
                "kind": "Wallet Tx",
                "is_coinbase": False,
                "is_coinstake": False,
                "vin_count": 0,
                "vout_count": len(wtx.get("details") or []),
                "total_out": round(abs(_safe_float(wtx.get("amount"), 0.0)), 8),
                "outputs": [
                    {
                        "n": idx,
                        "value": round(_safe_float(d.get("amount"), 0.0), 8),
                        "addresses": [str(d.get("address") or "")],
                        "address_display": str(d.get("address") or d.get("category") or "-"),
                        "type": str(d.get("category") or ""),
                    }
                    for idx, d in enumerate(wtx.get("details") or [])
                    if isinstance(d, dict)
                ],
                "contracts": [],
                "raw": wtx,
            }, ""
    except Exception as exc_w:
        if not err_raw:
            err_raw = redact_secrets(str(exc_w))

    hint = " (Note: non-wallet TxID lookups require txindex=1 in gridcoinresearch.conf.)"
    return None, (err_raw or "Transaction not found.") + hint


def universal_lookup(node_cfg, query, timeout=12.0):
    """Unified explorer resolver: returns `(result_type, payload, err_str)`.

    `result_type` is one of: `"block"`, `"tx"`, `"cpid"`, or `None` on error.
    """
    kind, val, perr = parse_block_query(query)
    if perr:
        return None, None, perr
    if kind == "cpid":
        data, err = fetch_cpid_inspection(node_cfg, val, lookback=30, timeout=timeout)
        return ("cpid", data, "") if (data and not err) else (None, None, err)
    if kind == "hash":
        blk, berr = lookup_block(node_cfg, val, timeout=timeout)
        if blk and not berr:
            return "block", blk, ""
        tx, terr = lookup_transaction(node_cfg, val, timeout=timeout)
        if tx and not terr:
            return "tx", tx, ""
        return None, None, f"Not found as block hash or TxID. {terr or berr}"
    blk, berr = lookup_block(node_cfg, query, timeout=timeout)
    return ("block", blk, "") if (blk and not berr) else (None, None, berr)


def find_adjacent_superblock(node_cfg, current_height, direction=-1, timeout=10.0):
    """Find previous (`direction < 0`) or next (`direction > 0`) superblock height near `current_height`."""
    cur_h = _safe_int(current_height, 0)
    try:
        sbs = gridcoin_rpc.rpc_call(node_cfg, "superblocks", [120, False], timeout=timeout)
        if not isinstance(sbs, list) or not sbs:
            return None, "No superblock history returned by daemon."
        heights = sorted({_safe_int(r.get("height") or r.get("block_height"), 0) for r in sbs if isinstance(r, dict) and _safe_int(r.get("height") or r.get("block_height"), 0) > 0})
        if not heights:
            return None, "No superblock heights found."
        if direction < 0:
            prevs = [h for h in heights if h < cur_h]
            if not prevs:
                return None, "No earlier superblock within the recent 120-superblock window."
            return prevs[-1], ""
        nxts = [h for h in heights if h > cur_h]
        if not nxts:
            return None, "Already at or past the latest superblock."
        return nxts[0], ""
    except Exception as exc:
        return None, redact_secrets(str(exc))


def compare_superblock_rows(sb_a, sb_b):
    """Compare any two normalized superblock rows (automatically orders newer vs older)."""
    if not isinstance(sb_a, dict) or not isinstance(sb_b, dict):
        return None
    if _safe_int(sb_a.get("height"), 0) >= _safe_int(sb_b.get("height"), 0):
        newer, older = sb_a, sb_b
    else:
        newer, older = sb_b, sb_a
    nh, oh = _safe_int(newer.get("height"), 0), _safe_int(older.get("height"), 0)
    nts, ots = _safe_int(newer.get("ts"), 0), _safe_int(older.get("ts"), 0)
    hrs = round((nts - ots) / 3600.0, 2) if (nts > 0 and ots > 0 and nts >= ots) else None
    nb, ob = _safe_int(newer.get("active_beacons"), 0), _safe_int(older.get("active_beacons"), 0)
    nc, oc = _safe_int(newer.get("total_cpids"), 0), _safe_int(older.get("total_cpids"), 0)
    nm, om = _safe_float(newer.get("total_magnitude"), 0.0), _safe_float(older.get("total_magnitude"), 0.0)
    np_, op_ = _safe_int(newer.get("total_projects"), 0), _safe_int(older.get("total_projects"), 0)
    um_n, um_o = newer.get("user_magnitude"), older.get("user_magnitude")
    return {
        "latest_height": nh,
        "prev_height": oh,
        "latest_date": newer.get("date") or "-",
        "prev_date": older.get("date") or "-",
        "interval_hours": hrs,
        "interval_blocks": nh - oh,
        "beacons_now": nb,
        "beacons_prev": ob,
        "beacons_delta": (nb - ob) if (nb and ob) else None,
        "cpids_now": nc,
        "cpids_prev": oc,
        "cpids_delta": (nc - oc) if (nc and oc) else None,
        "total_mag_now": nm,
        "total_mag_prev": om,
        "total_mag_delta": round(nm - om, 2),
        "projects_now": np_,
        "projects_prev": op_,
        "projects_delta": (np_ - op_) if (np_ and op_) else None,
        "user_mag_now": um_n,
        "user_mag_prev": um_o,
        "user_mag_delta": round(um_n - um_o, 2) if (um_n is not None and um_o is not None) else None,
    }


def fetch_cpid_inspection(node_cfg, cpid, lookback=30, timeout=12.0):
    """Inspect ANY 32-char Gridcoin researcher CPID via native RPCs (zero DB, no txindex needed)."""
    c = str(cpid or "").strip().lower()
    if not _HEX32_RE.match(c):
        return None, "CPID must be a 32-character hex string."
    lb = max(2, min(90, _safe_int(lookback, 30)))
    calls = [
        ("getmininginfo", []),
        ("beaconstatus", [c]),
        ("explainmagnitude", [c]),
        ("superblocks", [lb, False, c]),
    ]
    try:
        res = gridcoin_rpc.rpc_batch(node_cfg, calls, timeout=timeout)
    except Exception as exc:
        return None, redact_secrets(str(exc))

    mi_raw, err_mi = res.get(0, (None, None))
    b_raw, err_b = res.get(1, (None, None))
    em_raw, err_em = res.get(2, (None, None))
    sb_raw, err_sb = res.get(3, (None, None))
    rpc_errors = {}
    for k_err, v_err in (("getmininginfo", err_mi), ("beaconstatus", err_b), ("explainmagnitude", err_em), ("superblocks", err_sb)):
        if v_err:
            rpc_errors[k_err] = redact_secrets(str(v_err))

    # Parse beacon status flexibly (`{"active": [...], "pending": [...]}` or flat dict)
    beacon_info = {"status": "Unknown / Not Found", "address": "-", "timestamp": "-", "expiration": "-", "renewable": False}
    if isinstance(b_raw, dict):
        entry = None
        if isinstance(b_raw.get("active"), list) and b_raw["active"]:
            entry = b_raw["active"][0]
            beacon_info["status"] = "Active"
        elif isinstance(b_raw.get("pending"), list) and b_raw["pending"]:
            entry = b_raw["pending"][0]
            beacon_info["status"] = "Pending"
        elif any(k in b_raw for k in ("cpid", "address", "timestamp", "status")):
            entry = b_raw
            beacon_info["status"] = str(b_raw.get("status") or "Active")
        if isinstance(entry, dict):
            beacon_info["address"] = str(entry.get("address") or "-")
            beacon_info["timestamp"] = str(entry.get("timestamp") or "-")
            beacon_info["expiration"] = str(entry.get("expiration") or entry.get("expiration_timestamp") or "-")
            beacon_info["renewable"] = bool(entry.get("renewable"))
            if entry.get("status"):
                beacon_info["status"] = str(entry["status"])

    # Parse explainmagnitude
    projs = []
    if isinstance(em_raw, list):
        for item in em_raw:
            if not isinstance(item, dict):
                continue
            pname = str(item.get("project") or item.get("Project") or "").strip()
            if not pname:
                continue
            projs.append({
                "project": pname,
                "rac": _safe_float(item.get("rac") or item.get("RAC"), 0.0),
                "magnitude": _safe_float(item.get("magnitude") or item.get("Magnitude"), 0.0),
                "share_pct": 0.0,
            })
    tot_mag = sum(p["magnitude"] for p in projs)
    for p in projs:
        p["share_pct"] = (p["magnitude"] / tot_mag * 100.0) if tot_mag > 0 else 0.0
    projs.sort(key=lambda p: (-p["magnitude"], -p["rac"], p["project"].lower()))

    # Parse superblocks history for this CPID
    hist = []
    for item in (sb_raw if isinstance(sb_raw, list) else []):
        norm = _normalize_superblock_row(item)
        if norm:
            hist.append({
                "height": norm["height"],
                "date": norm["date"],
                "magnitude": norm["user_magnitude"] if norm["user_magnitude"] is not None else 0.0,
                "delta": None,
            })
    hist.sort(key=lambda r: r["height"], reverse=True)
    for i in range(len(hist) - 1):
        hist[i]["delta"] = round(hist[i]["magnitude"] - hist[i + 1]["magnitude"], 2)

    if tot_mag <= 0 and hist:
        tot_mag = hist[0]["magnitude"]

    mag_unit = 0.0
    if isinstance(mi_raw, dict):
        for mk in ("Magnitude Unit", "magnitude_unit", "current_magnitude_unit"):
            if mi_raw.get(mk) is not None:
                mag_unit = _safe_float(mi_raw.get(mk), 0.0)
                if mag_unit > 0:
                    break
    if mag_unit <= 0:
        mag_unit = 0.25
    est_daily = round(tot_mag * mag_unit, 4)
    est_monthly = round(est_daily * 30.0, 2)

    mags = [h["magnitude"] for h in hist]
    mag_delta_win = round(mags[0] - mags[-1], 2) if len(mags) >= 2 else None
    chron_mags = list(reversed(mags))
    mag_trend = compute_linear_trend(chron_mags, step_unit="SB", unit_label="mag")

    return {
        "cpid": c,
        "beacon": beacon_info,
        "magnitude": round(tot_mag, 2),
        "magnitude_unit": mag_unit,
        "est_daily_grc": est_daily,
        "est_monthly_grc": est_monthly,
        "projects": projs,
        "history": hist,
        "mag_min": round(min(mags), 2) if mags else 0.0,
        "mag_max": round(max(mags), 2) if mags else 0.0,
        "mag_avg": round(sum(mags) / len(mags), 2) if mags else 0.0,
        "mag_window_delta": mag_delta_win,
        "trend": mag_trend,
        "raw": {
            "cpid": c,
            "beaconstatus": b_raw if b_raw is not None else {},
            "explainmagnitude": em_raw if em_raw is not None else [],
            "superblocks_count": len(hist),
            **({"rpc_errors": rpc_errors} if rpc_errors else {}),
        },
    }, ""


def compute_linear_trend(values, step_unit="SB", unit_label=""):
    """Compute ordinary least-squares linear regression trend for chronological `values`.

    Returns dict with `slope`, `intercept`, `trend_points`, `delta`, `pct_change`,
    `direction` ('rising'|'falling'|'flat'), and human-readable `summary`.
    """
    vals = [float(v) for v in (values or [])]
    n = len(vals)
    if n == 0:
        return {
            "count": 0,
            "slope": 0.0,
            "intercept": 0.0,
            "trend_points": [],
            "delta": 0.0,
            "pct_change": None,
            "direction": "flat",
            "summary": "No data",
        }
    if n == 1:
        return {
            "count": 1,
            "slope": 0.0,
            "intercept": vals[0],
            "trend_points": [vals[0]],
            "delta": 0.0,
            "pct_change": 0.0,
            "direction": "flat",
            "summary": "→ Single point (need >= 2 for trend)",
        }

    xs = list(range(n))
    mean_x = (n - 1) / 2.0
    mean_y = sum(vals) / float(n)
    denom = sum((x - mean_x) ** 2 for x in xs)
    slope = (sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, vals)) / denom) if denom > 0 else 0.0
    intercept = mean_y - slope * mean_x
    t_pts = [round(intercept + slope * x, 4) for x in xs]
    delta = round(vals[-1] - vals[0], 4)
    pct = round((delta / vals[0]) * 100.0, 2) if abs(vals[0]) > 1e-9 else None

    # Deadband so tiny random noise reads as Stable
    total_fit_shift = slope * (n - 1)
    deadband = max(0.05, abs(mean_y) * 0.006)
    if total_fit_shift > deadband:
        direction = "rising"
        arrow = "↗ Rising"
    elif total_fit_shift < -deadband:
        direction = "falling"
        arrow = "↘ Falling"
    else:
        direction = "flat"
        arrow = "→ Stable"

    u_sfx = f" {unit_label}" if unit_label else ""
    pct_s = f" ({pct:+.1f}%)" if pct is not None else ""
    per_week = slope * 7.0
    if step_unit == "SB":
        summary = f"{arrow}: {slope:+.2f}{u_sfx}/SB  ({per_week:+.2f}/7d)  •  Net {delta:+.2f}{pct_s}"
    else:
        summary = f"{arrow}: {slope:+.2f}{u_sfx}/{step_unit}  •  Net {delta:+.2f}{pct_s}"

    return {
        "count": n,
        "slope": round(slope, 4),
        "intercept": round(intercept, 4),
        "trend_points": t_pts,
        "delta": delta,
        "pct_change": pct,
        "direction": direction,
        "summary": summary,
    }


def build_block_summary_pairs(b, is_testnet=False):
    """Build structured `(label, value)` rows for GTK 4 and TUI Block Inspectors."""
    b = b if isinstance(b, dict) else {}
    unit = "tGRC" if is_testnet else "GRC"
    height = _safe_int(b.get("height"), 0)
    b_sub = _safe_float(b.get("block_subsidy"), 0.0)
    r_sub = _safe_float(b.get("research_subsidy"), 0.0)
    mint = _safe_float(b.get("mint"), 0.0)
    mag_u = _safe_float(b.get("magnitude_unit"), 0.0)
    pairs = [
        ("Height", f"{height:,}"),
        ("Time", f"{gridcoin_rpc.fmt_timestamp(b.get('time'))} ({gridcoin_rpc.fmt_age(b.get('time'))})"),
        ("Type", b.get("type") or "-"),
        ("Confirmations", f"{_safe_int(b.get('confirmations'), 0):,}"),
        ("Transactions", str(_safe_int(b.get("tx_count"), len(b.get("txids") or [])))),
        ("Difficulty", f"{_safe_float(b.get('difficulty'), 0.0):.6f}"),
        (f"Mint ({unit})", f"{mint:.8f}"),
    ]
    if b_sub > 0 or r_sub > 0:
        pairs.append((f"Block / Research Subsidy", f"{b_sub:.8f} PoS  +  {r_sub:.8f} POR {unit}"))
    else:
        pairs.append((f"Research Subsidy ({unit})", f"{r_sub:.8f}"))
    pairs.extend([
        ("CPID", b.get("cpid") or "-"),
        ("Magnitude", f"{_safe_float(b.get('magnitude'), 0.0):.2f}" + (f"  (Unit: {mag_u:.5f})" if mag_u > 0 else "")),
        ("Organization (org)", b.get("organization") or "-"),
        ("Staker Client", b.get("client_version") or "-"),
        ("Block Version / Size", f"v{b.get('version', '-')}  •  {gridcoin_rpc.fmt_bytes(b.get('size', 0))}"),
    ])
    if b.get("is_superblock"):
        q_hash = b.get("quorum_hash") or "-"
        pairs.append(("Superblock Quorum Hash", q_hash))
    pairs.extend([
        ("Block Hash", b.get("hash") or "-"),
        ("Previous Block Hash", b.get("prev_hash") or "-"),
        ("Next Block Hash", b.get("next_hash") or "(Chain Tip)"),
    ])
    if b.get("merkleroot"):
        pairs.append(("Merkle Root", b.get("merkleroot")))
    pairs.append(("Flags", b.get("flags") or "-"))
    return pairs


# ---------------------------------------------------------------------------
# Superblock Analysis Engine
# ---------------------------------------------------------------------------

def _normalize_superblock_row(item):
    """Normalize a single entry from Gridcoin's `superblocks` RPC across 5.4/5.5 schemas."""
    if not isinstance(item, dict):
        return None
    height = _safe_int(item.get("height") or item.get("block_height"), 0)
    bhash = str(item.get("block") or item.get("block_hash") or item.get("hash") or "").strip()
    date_str = str(item.get("date") or "").strip()
    ts = _safe_int(item.get("timestamp") or item.get("time"), 0) or _parse_sb_timestamp(date_str)
    if not date_str and ts > 0:
        date_str = gridcoin_rpc.fmt_timestamp(ts)

    tot_cpids = _safe_int(item.get("total_cpids") or item.get("total_researchers"), 0)
    act_beacons = _safe_int(item.get("active_beacons"), 0)
    inact_beacons = _safe_int(item.get("inactive_beacons"), 0)
    tot_mag = _safe_float(item.get("total_magnitude"), 0.0)
    avg_mag = _safe_float(item.get("average_magnitude"), 0.0)
    if avg_mag <= 0 and tot_mag > 0 and act_beacons > 0:
        avg_mag = tot_mag / float(act_beacons)
    tot_proj = _safe_int(item.get("total_projects"), 0)
    wver = str(item.get("wallet_version") or item.get("client_version") or "").strip()
    user_mag = item.get("magnitude")
    user_mag_val = _safe_float(user_mag, None) if user_mag is not None and user_mag != "" else None

    return {
        "height": height,
        "hash": bhash,
        "hash_short": (bhash[:10] + "…" + bhash[-6:]) if len(bhash) > 18 else bhash,
        "date": date_str,
        "ts": ts,
        "wallet_version": wver or "-",
        "total_cpids": tot_cpids,
        "active_beacons": act_beacons,
        "inactive_beacons": inact_beacons,
        "total_magnitude": round(tot_mag, 2),
        "average_magnitude": round(avg_mag, 2),
        "total_projects": tot_proj,
        "user_magnitude": round(user_mag_val, 2) if user_mag_val is not None else None,
        "interval_hours": None,
        "interval_blocks": None,
        "delta_beacons": None,
        "delta_user_mag": None,
        "delta_projects": None,
        "is_late": False,
        "raw": item,
    }


def _summarize_latest_manifests(manifests_raw):
    """Reduce `listmanifests` dict into `{scraper_addr: {datetime, ts, content_hash, count}}`."""
    out = {}
    if not isinstance(manifests_raw, dict):
        return out
    for _mhash, info in manifests_raw.items():
        if not isinstance(info, dict):
            continue
        addr = str(info.get("scraper (manifest) address") or info.get("address") or "").strip()
        if not addr:
            continue
        dt_str = str(info.get("manifest datetime") or info.get("datetime") or "").strip()
        ts = _parse_sb_timestamp(dt_str)
        chash = str(info.get("manifest content hash") or info.get("content_hash") or "").strip()
        rec = out.get(addr)
        if rec is None:
            out[addr] = {"datetime": dt_str, "ts": ts, "content_hash": chash, "count": 1}
        else:
            rec["count"] += 1
            if ts > rec["ts"] or (ts == rec["ts"] and dt_str > rec["datetime"]):
                rec["datetime"] = dt_str
                rec["ts"] = ts
                rec["content_hash"] = chash
    return out


def _parse_convergence_report(raw_conv, manifests_raw=None):
    """Parse Gridcoin `convergencereport` JSON (real 5.4/5.5 schema + fallback keys) & optional `listmanifests`."""
    latest_manifests = _summarize_latest_manifests(manifests_raw)
    if not isinstance(raw_conv, dict) or not raw_conv:
        return {
            "available": False,
            "converged": None,
            "status_text": "Unavailable (daemon did not return convergencereport)",
            "convergence_datetime": "",
            "convergence_timestamp": 0,
            "active_scrapers": 0,
            "converged_scrapers": 0,
            "excluded_scrapers_count": 0,
            "not_publishing_count": 0,
            "min_required": 0,
            "quorum_hash": "",
            "scrapers": [],
            "converged_projects": [],
            "excluded_projects": [],
            "greylisted_projects": [],
            "projects": [],
            "manifests_count": len(manifests_raw) if isinstance(manifests_raw, dict) else 0,
            "raw": raw_conv if raw_conv is not None else {},
        }

    # 1. Detect convergence boolean across real `superblock_well_formed` and fallback keys
    converged = None
    for k in (
        "superblock_well_formed",
        "Convergence",
        "convergence",
        "converged",
        "Current Convergence",
        "current_convergence",
        "bConvergence",
    ):
        if k in raw_conv:
            v = raw_conv[k]
            if isinstance(v, bool):
                converged = v
            elif isinstance(v, str):
                vl = v.strip().lower()
                if vl in ("true", "yes", "passed", "converged", "ok"):
                    converged = True
                elif vl in ("false", "no", "failed", "not converged"):
                    converged = False
            elif isinstance(v, (int, float)):
                converged = bool(v)
            break

    conv_ts = _safe_int(raw_conv.get("convergence_timestamp"), 0)
    conv_dt = str(raw_conv.get("convergence_datetime") or "").strip()
    if not conv_dt and conv_ts > 0:
        conv_dt = gridcoin_rpc.fmt_timestamp(conv_ts)

    # 2. Extract scrapers: real Gridcoin 5.4/5.5 uses `included_scrapers`, `excluded_scrapers`, `scrapers_not_publishing`
    scrapers = []
    inc_list = raw_conv.get("included_scrapers")
    exc_list = raw_conv.get("excluded_scrapers")
    silent_list = raw_conv.get("scrapers_not_publishing")
    has_real_scraper_lists = any(isinstance(x, list) for x in (inc_list, exc_list, silent_list))

    inc_cnt = 0
    exc_cnt = 0
    silent_cnt = 0
    if has_real_scraper_lists:
        for addr in (inc_list or []):
            a = str(addr)
            lm = latest_manifests.get(a) or {}
            scrapers.append({
                "id": a,
                "status": "Included",
                "hash": str(lm.get("content_hash") or "")[:16],
                "last_seen": str(lm.get("datetime") or ""),
                "manifests": int(lm.get("count") or 0),
                "projects": 0,
            })
            inc_cnt += 1
        for addr in (exc_list or []):
            a = str(addr)
            lm = latest_manifests.get(a) or {}
            scrapers.append({
                "id": a,
                "status": "Excluded",
                "hash": str(lm.get("content_hash") or "")[:16],
                "last_seen": str(lm.get("datetime") or ""),
                "manifests": int(lm.get("count") or 0),
                "projects": 0,
            })
            exc_cnt += 1
        for addr in (silent_list or []):
            a = str(addr)
            lm = latest_manifests.get(a) or {}
            scrapers.append({
                "id": a,
                "status": "Not Publishing",
                "hash": str(lm.get("content_hash") or "")[:16],
                "last_seen": str(lm.get("datetime") or ""),
                "manifests": int(lm.get("count") or 0),
                "projects": 0,
            })
            silent_cnt += 1
        conv_cnt = inc_cnt
        active_cnt = inc_cnt + exc_cnt + silent_cnt
    else:
        active_cnt = 0
        conv_cnt = 0
        for k in ("Active Scrapers", "active_scrapers", "scrapers_active", "total_scrapers", "Total Scrapers"):
            if k in raw_conv and isinstance(raw_conv[k], (int, float)):
                active_cnt = int(raw_conv[k])
                break
        for k in ("Converged Scrapers", "converged_scrapers", "scrapers_met", "scrapers_converged", "matching_scrapers"):
            if k in raw_conv and isinstance(raw_conv[k], (int, float)):
                conv_cnt = int(raw_conv[k])
                break
        for sk in ("Scrapers", "scrapers", "Manifests", "manifests", "scraper_details", "Scraper Details"):
            sv = raw_conv.get(sk)
            if isinstance(sv, dict):
                for name, info in sv.items():
                    if isinstance(info, dict):
                        scrapers.append({
                            "id": str(name),
                            "status": str(
                                info.get("status")
                                or info.get("Status")
                                or info.get("state")
                                or ("Converged" if info.get("converged") else "Active")
                            ),
                            "hash": str(info.get("hash") or info.get("manifest_hash") or info.get("content_hash") or "")[:16],
                            "projects": _safe_int(info.get("projects") or info.get("project_count"), 0),
                        })
                    else:
                        scrapers.append({"id": str(name), "status": str(info), "hash": "", "projects": 0})
                break
            elif isinstance(sv, list):
                for idx, info in enumerate(sv):
                    if isinstance(info, dict):
                        scrapers.append({
                            "id": str(info.get("id") or info.get("name") or info.get("scraper") or f"Scraper #{idx + 1}"),
                            "status": str(info.get("status") or info.get("state") or ("Converged" if info.get("converged") else "Active")),
                            "hash": str(info.get("hash") or info.get("manifest_hash") or "")[:16],
                            "projects": _safe_int(info.get("projects") or info.get("project_count"), 0),
                        })
                break
        if active_cnt == 0 and scrapers:
            active_cnt = len(scrapers)
        if conv_cnt == 0 and scrapers:
            conv_cnt = sum(
                1 for s in scrapers
                if any(tok in s["status"].lower() for tok in ("converg", "includ", "ok", "match"))
            )

    min_req = 0
    for k in ("Minimum Required", "min_required", "required_scrapers", "quorum_threshold"):
        if k in raw_conv and isinstance(raw_conv[k], (int, float)):
            min_req = int(raw_conv[k])
            break

    # 3. Extract project convergence lists (`converged_projects`, `excluded_projects`, `greylisted_projects`)
    conv_projs = [str(p) for p in (raw_conv.get("converged_projects") or []) if str(p).strip()]
    excl_projs = [str(p) for p in (raw_conv.get("excluded_projects") or []) if str(p).strip()]
    grey_projs = []
    for gp in (raw_conv.get("greylisted_projects") or []):
        if isinstance(gp, dict):
            pname = str(gp.get("project_name") or gp.get("name") or "").strip()
            pstat = str(gp.get("status") or "Greylisted").strip()
            if pname:
                grey_projs.append({"project_name": pname, "status": pstat})
        elif str(gp).strip():
            grey_projs.append({"project_name": str(gp).strip(), "status": "Greylisted"})

    projects = []
    if conv_projs or excl_projs or grey_projs:
        grey_map = {re.sub(r"[^a-z0-9]", "", g["project_name"].lower()): g["status"] for g in grey_projs}
        excl_set = {re.sub(r"[^a-z0-9]", "", e.lower()) for e in excl_projs}
        seen_k = set()
        for pname in conv_projs:
            k = re.sub(r"[^a-z0-9]", "", pname.lower())
            seen_k.add(k)
            st = grey_map.get(k, "Converged")
            projects.append({"name": pname, "status": st, "scrapers": conv_cnt})
        for pname in excl_projs:
            k = re.sub(r"[^a-z0-9]", "", pname.lower())
            if k not in seen_k:
                seen_k.add(k)
                projects.append({"name": pname, "status": "Excluded", "scrapers": 0})
        for g in grey_projs:
            k = re.sub(r"[^a-z0-9]", "", g["project_name"].lower())
            if k not in seen_k and k not in excl_set:
                seen_k.add(k)
                projects.append({"name": g["project_name"], "status": g["status"], "scrapers": 0})
    else:
        for pk in ("Projects", "projects", "project_convergence", "Project Convergence"):
            pv = raw_conv.get(pk)
            if isinstance(pv, dict):
                for pname, pval in sorted(pv.items()):
                    if isinstance(pval, dict):
                        projects.append({
                            "name": str(pname),
                            "status": str(pval.get("status") or pval.get("convergence") or ("OK" if pval.get("converged") else "-")),
                            "scrapers": _safe_int(pval.get("scrapers") or pval.get("count"), 0),
                        })
                    else:
                        projects.append({"name": str(pname), "status": str(pval), "scrapers": 0})
                break

    q_hash = str(
        raw_conv.get("quorum_hash")
        or raw_conv.get("Quorum Hash")
        or raw_conv.get("Current Convergence Hash")
        or ""
    ).strip()

    proj_note = f", {len(conv_projs)} projects" if conv_projs else ""
    if excl_projs:
        proj_note += f", {len(excl_projs)} excluded"

    if converged is True:
        st_txt = f"WELL-FORMED / CONVERGED ({conv_cnt}/{active_cnt} scrapers{proj_note})" if active_cnt else f"CONVERGED{proj_note}"
    elif converged is False:
        st_txt = f"NOT CONVERGED ({conv_cnt}/{active_cnt} scrapers{proj_note})" if active_cnt else "NOT CONVERGED"
    else:
        st_txt = f"Active ({active_cnt} scrapers{proj_note})" if active_cnt else "Reported (see Raw JSON)"

    return {
        "available": True,
        "converged": converged,
        "status_text": st_txt,
        "convergence_datetime": conv_dt,
        "convergence_timestamp": conv_ts,
        "active_scrapers": active_cnt,
        "converged_scrapers": conv_cnt,
        "excluded_scrapers_count": exc_cnt,
        "not_publishing_count": silent_cnt,
        "min_required": min_req,
        "quorum_hash": q_hash,
        "scrapers": scrapers,
        "converged_projects": conv_projs,
        "excluded_projects": excl_projs,
        "greylisted_projects": grey_projs,
        "projects": projects,
        "manifests_count": len(manifests_raw) if isinstance(manifests_raw, dict) else 0,
        "latest_manifests": latest_manifests,
        "raw": raw_conv,
    }


def _build_project_breakdown(contract_avg, explain_mag, projects_map, contract_projects=None, convergence=None):
    """Merge `currentcontractaverage`, `explainmagnitude`, `listprojects` & `convergencereport`."""
    by_key = {}

    def _norm_key(name):
        return re.sub(r"[^a-z0-9]", "", str(name or "").lower())

    def _ensure(name):
        k = _norm_key(name)
        if not k:
            return None
        if k not in by_key:
            by_key[k] = {
                "name": str(name).strip(),
                "status": "Active",
                "avg_rac": 0.0,
                "total_rac": 0.0,
                "total_credit": 0.0,
                "cpid_count": 0,
                "user_rac": 0.0,
                "user_mag": 0.0,
                "user_share_pct": 0.0,
            }
        return by_key[k]

    # 1. Whitelist projects
    if isinstance(projects_map, dict):
        for pname, info in projects_map.items():
            rec = _ensure(pname)
            if not rec:
                continue
            if isinstance(info, dict):
                st = str(info.get("status") or "").strip()
                if st:
                    rec["status"] = st
                elif info.get("greylisted"):
                    rec["status"] = "Greylisted"

    # 1b. Enrich with live convergence report project states (`converged_projects`, `greylisted_projects`, `excluded_projects`)
    if isinstance(convergence, dict):
        for pname in (convergence.get("converged_projects") or []):
            _ensure(pname)
        for gp in (convergence.get("greylisted_projects") or []):
            rec = _ensure(gp.get("project_name"))
            if rec:
                st_g = str(gp.get("status") or "Greylisted")
                rec["status"] = "Auto-Greylisted" if "auto" in st_g.lower() else st_g
        for pname in (convergence.get("excluded_projects") or []):
            rec = _ensure(pname)
            if rec:
                rec["status"] = "Excluded"

    # 2. `currentcontractaverage` (typically {project_name: {avg_rac/rac/total_rac/cpids/...}} or {project_name: float})
    if isinstance(contract_avg, dict):
        for pname, val in contract_avg.items():
            if str(pname).lower() in ("total", "summary", "average", "version", "timestamp"):
                continue
            rec = _ensure(pname)
            if not rec:
                continue
            if isinstance(val, dict):
                rec["avg_rac"] = _safe_float(
                    val.get("avg_rac") or val.get("average_rac") or val.get("Average RAC") or val.get("rac") or val.get("RAC"),
                    rec["avg_rac"],
                )
                rec["total_rac"] = _safe_float(
                    val.get("total_rac") or val.get("Total RAC") or val.get("team_rac"),
                    rec["total_rac"],
                )
                rec["total_credit"] = _safe_float(
                    val.get("total_credit") or val.get("Total Credit"),
                    rec["total_credit"],
                )
                rec["cpid_count"] = _safe_int(
                    val.get("cpid_count") or val.get("researchers_count") or val.get("cpids") or val.get("users"),
                    rec["cpid_count"],
                )
            elif isinstance(val, (int, float)):
                rec["avg_rac"] = float(val)

    # 3. Optional embedded superblock contract projects
    if isinstance(contract_projects, dict):
        for pname, val in contract_projects.items():
            rec = _ensure(pname)
            if not rec or not isinstance(val, dict):
                continue
            if rec["total_rac"] <= 0:
                rec["total_rac"] = _safe_float(val.get("total_rac") or val.get("rac"), 0.0)
            if rec["avg_rac"] <= 0:
                rec["avg_rac"] = _safe_float(val.get("avg_rac") or val.get("average_rac") or val.get("rac"), 0.0)
            if rec["total_credit"] <= 0:
                rec["total_credit"] = _safe_float(val.get("total_credit"), 0.0)
            if rec["cpid_count"] <= 0:
                rec["cpid_count"] = _safe_int(val.get("researchers_count") or val.get("cpid_count") or val.get("cpids"), 0)

    # 4. User's `explainmagnitude`
    if isinstance(explain_mag, list):
        for item in explain_mag:
            if not isinstance(item, dict):
                continue
            pname = item.get("project") or item.get("Project") or ""
            rec = _ensure(pname)
            if not rec:
                continue
            rec["user_rac"] = _safe_float(item.get("rac") or item.get("RAC"), 0.0)
            rec["user_mag"] = _safe_float(item.get("magnitude") or item.get("Magnitude"), 0.0)

    rows = list(by_key.values())
    tot_user_mag = sum(r["user_mag"] for r in rows)
    for r in rows:
        r["user_share_pct"] = (r["user_mag"] / tot_user_mag * 100.0) if tot_user_mag > 0 else 0.0
    rows.sort(key=lambda r: (-r["user_mag"], -r["total_rac"], -r["avg_rac"], r["name"].lower()))
    return rows


def analyze_superblocks(
    superblocks_raw,
    superblock_age=None,
    convergence_raw=None,
    contract_avg=None,
    explain_mag=None,
    projects_map=None,
    cpid="",
    manifests_raw=None,
):
    """Pure-function Superblock Analysis builder (easy to unit test with synthetic data)."""
    sb_age = superblock_age if isinstance(superblock_age, dict) else {}
    cur_h = _safe_int(sb_age.get("Superblock Block Number"), 0)
    pend_h = _safe_int(sb_age.get("Pending Superblock Height"), 0)
    age_sec = sb_age.get("Superblock Age")
    age_hours = (float(age_sec) / 3600.0) if isinstance(age_sec, (int, float)) else None
    cur_ts_str = str(sb_age.get("Superblock Timestamp") or "-")

    # Normalize & sort newest-first
    rows = []
    contract_projects = None
    for item in (superblocks_raw or []):
        norm = _normalize_superblock_row(item)
        if norm:
            rows.append(norm)
            if contract_projects is None and isinstance(item, dict):
                c_obj = item.get("contract") if isinstance(item.get("contract"), dict) else None
                if c_obj and isinstance(c_obj.get("projects"), dict):
                    contract_projects = c_obj["projects"]

    rows.sort(key=lambda r: r["height"], reverse=True)

    # Compute intervals & deltas vs previous superblock (rows are newest-first)
    intervals = []
    late_count = 0
    for i, r in enumerate(rows):
        if i + 1 < len(rows):
            prev = rows[i + 1]
            if r["ts"] > 0 and prev["ts"] > 0 and r["ts"] >= prev["ts"]:
                hrs = (r["ts"] - prev["ts"]) / 3600.0
                r["interval_hours"] = round(hrs, 2)
                intervals.append(hrs)
                if hrs > SB_LATE_HOURS:
                    r["is_late"] = True
                    late_count += 1
            if r["height"] > 0 and prev["height"] > 0:
                r["interval_blocks"] = r["height"] - prev["height"]
            if r["active_beacons"] > 0 and prev["active_beacons"] > 0:
                r["delta_beacons"] = r["active_beacons"] - prev["active_beacons"]
            if r["total_projects"] > 0 and prev["total_projects"] > 0:
                r["delta_projects"] = r["total_projects"] - prev["total_projects"]
            if r["user_magnitude"] is not None and prev["user_magnitude"] is not None:
                r["delta_user_mag"] = round(r["user_magnitude"] - prev["user_magnitude"], 2)

    if cur_h <= 0 and rows:
        cur_h = rows[0]["height"]

    # Window summary stats
    latest = rows[0] if rows else None
    oldest = rows[-1] if len(rows) >= 2 else None
    prev_sb = rows[1] if len(rows) >= 2 else None

    avg_interval = (sum(intervals) / len(intervals)) if intervals else None
    min_interval = min(intervals) if intervals else None
    max_interval = max(intervals) if intervals else None

    beacon_trend = None
    if latest and oldest and latest["active_beacons"] > 0 and oldest["active_beacons"] > 0:
        beacon_trend = latest["active_beacons"] - oldest["active_beacons"]

    mag_trend = None
    if latest and oldest and latest["user_magnitude"] is not None and oldest["user_magnitude"] is not None:
        mag_trend = round(latest["user_magnitude"] - oldest["user_magnitude"], 2)

    is_overdue = bool(age_hours is not None and age_hours > SB_LATE_HOURS)
    if age_hours is None:
        health_status = "Unknown"
    elif is_overdue:
        health_status = f"OVERDUE ({age_hours:.1f}h since last SB)"
    elif age_hours > SB_EXPECTED_HOURS:
        health_status = f"Due Soon ({age_hours:.1f}h elapsed)"
    else:
        rem = max(0.0, SB_EXPECTED_HOURS - age_hours)
        health_status = f"Healthy (~{rem:.1f}h to next SB)"

    # Latest vs Previous superblock comparison
    diff = None
    if latest and prev_sb:
        diff = {
            "latest_height": latest["height"],
            "prev_height": prev_sb["height"],
            "interval_hours": latest["interval_hours"],
            "interval_blocks": latest["interval_blocks"],
            "beacons_now": latest["active_beacons"],
            "beacons_prev": prev_sb["active_beacons"],
            "beacons_delta": latest["delta_beacons"],
            "cpids_now": latest["total_cpids"],
            "cpids_prev": prev_sb["total_cpids"],
            "cpids_delta": (latest["total_cpids"] - prev_sb["total_cpids"]) if (latest["total_cpids"] and prev_sb["total_cpids"]) else None,
            "total_mag_now": latest["total_magnitude"],
            "total_mag_prev": prev_sb["total_magnitude"],
            "total_mag_delta": round(latest["total_magnitude"] - prev_sb["total_magnitude"], 2),
            "projects_now": latest["total_projects"],
            "projects_prev": prev_sb["total_projects"],
            "projects_delta": latest["delta_projects"],
            "user_mag_now": latest["user_magnitude"],
            "user_mag_prev": prev_sb["user_magnitude"],
            "user_mag_delta": latest["delta_user_mag"],
        }

    convergence = _parse_convergence_report(convergence_raw, manifests_raw=manifests_raw)
    projects = _build_project_breakdown(
        contract_avg,
        explain_mag,
        projects_map,
        contract_projects=contract_projects,
        convergence=convergence,
    )

    return {
        "cpid": str(cpid or ""),
        "current_height": cur_h,
        "pending_height": pend_h,
        "current_timestamp": cur_ts_str,
        "age_sec": age_sec,
        "age_hours": round(age_hours, 2) if age_hours is not None else None,
        "age_str": gridcoin_rpc.fmt_duration(age_sec) if isinstance(age_sec, (int, float)) else "N/A",
        "is_overdue": is_overdue,
        "health_status": health_status,
        "count": len(rows),
        "avg_interval_hours": round(avg_interval, 2) if avg_interval is not None else None,
        "min_interval_hours": round(min_interval, 2) if min_interval is not None else None,
        "max_interval_hours": round(max_interval, 2) if max_interval is not None else None,
        "late_count": late_count,
        "latest": latest,
        "beacon_window_delta": beacon_trend,
        "user_mag_window_delta": mag_trend,
        "diff": diff,
        "convergence": convergence,
        "projects": projects,
        "history": rows,
        "raw": {
            "superblockage": sb_age,
            "convergencereport": convergence["raw"],
            "latest_manifests_by_scraper": convergence.get("latest_manifests") or {},
            "currentcontractaverage": contract_avg if contract_avg is not None else {},
            "superblocks_count": len(rows),
            "latest_superblock": latest["raw"] if latest else {},
        },
    }


def fetch_superblock_analysis(node_cfg, lookback=30, cpid="", timeout=12.0):
    """Fetch all live superblock diagnostic RPCs in a single batched round-trip."""
    lb = max(2, min(120, _safe_int(lookback, 30)))
    c_str = str(cpid or "").strip()
    valid_cpid = c_str if (c_str and c_str.upper() not in ("INVESTOR", "NONE", "-")) else ""

    # If caller didn't pass CPID, try fetching getmininginfo alongside everything else
    sb_params = [lb, False, valid_cpid] if valid_cpid else [lb, False]
    calls = [
        ("superblockage", []),
        ("superblocks", sb_params),
        ("convergencereport", []),
        ("currentcontractaverage", []),
        ("explainmagnitude", []),
        ("listprojects", []),
        ("listmanifests", []),
    ]
    if not valid_cpid:
        calls.append(("getmininginfo", []))

    try:
        res = gridcoin_rpc.rpc_batch(node_cfg, calls, timeout=timeout)
    except Exception as exc:
        return None, redact_secrets(str(exc))

    sb_age, err_age = res.get(0, (None, None))
    sb_list, err_sb = res.get(1, (None, None))
    conv_raw, _ = res.get(2, (None, None))
    contract_avg, _ = res.get(3, (None, None))
    explain_mag, _ = res.get(4, (None, None))
    projects_map, _ = res.get(5, (None, None))
    manifests_raw, _ = res.get(6, (None, None))

    if not valid_cpid and 7 in res:
        mi, _ = res.get(7, (None, None))
        if isinstance(mi, dict):
            found = str(mi.get("CPID") or mi.get("cpid") or "").strip()
            if found and found.upper() not in ("INVESTOR", "NONE", "-"):
                valid_cpid = found
                # Re-query superblocks with CPID so user magnitude history is populated
                try:
                    sb_with_cpid = gridcoin_rpc.rpc_call(node_cfg, "superblocks", [lb, False, valid_cpid], timeout=timeout)
                    if isinstance(sb_with_cpid, list):
                        sb_list = sb_with_cpid
                except Exception:
                    pass

    if not isinstance(sb_list, list) and not isinstance(sb_age, dict):
        err_txt = err_sb or err_age or "Daemon did not return superblock data."
        return None, redact_secrets(str(err_txt))

    data = analyze_superblocks(
        superblocks_raw=sb_list if isinstance(sb_list, list) else [],
        superblock_age=sb_age if isinstance(sb_age, dict) else {},
        convergence_raw=conv_raw if isinstance(conv_raw, dict) else {},
        contract_avg=contract_avg if isinstance(contract_avg, dict) else {},
        explain_mag=explain_mag if isinstance(explain_mag, list) else [],
        projects_map=projects_map if isinstance(projects_map, dict) else {},
        cpid=valid_cpid,
        manifests_raw=manifests_raw if isinstance(manifests_raw, dict) else {},
    )
    return data, ""
