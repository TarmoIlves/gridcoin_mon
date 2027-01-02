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
import time

from core import gridcoin_rpc
from core.ssh_remote import redact_secrets

_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_HEX32_RE = re.compile(r"^[0-9a-fA-F]{32}$")
_GRC_ADDR_RE = re.compile(r"^[SRmn][A-Za-z0-9]{29,35}$")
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
      - Gridcoin Base58 address (`S...`/`R...`/`m...`/`n...`) -> `("address", raw_addr, "")`
      - UTC Date/Time: `2026-12-25` or `2026-12-25 14:30` -> `("date", unix_ts, "")`
      - Keywords: `latest` / `tip` / `head` -> `("latest", None, "")`
      - Keywords: `superblock` / `sb` / `lastsb` -> `("superblock", None, "")`
    """
    raw = str(query if query is not None else "").strip()
    if not raw:
        return None, None, "Enter a block height, 64-char hash/TxID, 32-char CPID, GRC address, date (YYYY-MM-DD), 'latest', or 'superblock'."
    low = raw.lower()
    if low in ("latest", "tip", "head", "best"):
        return "latest", None, ""
    if low in ("superblock", "sb", "lastsb", "last_superblock"):
        return "superblock", None, ""
    if _HEX64_RE.match(raw):
        return "hash", low, ""
    if _HEX32_RE.match(raw):
        return "cpid", low, ""
    if _GRC_ADDR_RE.match(raw):
        return "address", raw, ""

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

    return None, None, "Invalid query. Use height, 64-char hash/TxID, 32-char CPID, GRC address, YYYY-MM-DD date, 'latest', or 'superblock'."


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


def extract_tx_cpids(tx_summary):
    """Return unique valid 32-char hex CPIDs found inside a decoded transaction's contracts."""
    if not isinstance(tx_summary, dict):
        return []
    found = []
    seen = set()

    def _check(v):
        s = str(v or "").strip().lower()
        if _HEX32_RE.match(s) and s not in seen:
            seen.add(s)
            found.append(s)

    for c in (tx_summary.get("contracts") or []):
        if not isinstance(c, dict):
            continue
        raw_c = c.get("raw") if isinstance(c.get("raw"), dict) else c
        body = raw_c.get("body") if isinstance(raw_c.get("body"), dict) else raw_c
        for src in (raw_c, body):
            for k in ("cpid", "CPID", "cpid_hash"):
                if k in src:
                    _check(src.get(k))
            for v in src.values():
                if isinstance(v, dict):
                    for k in ("cpid", "CPID"):
                        if k in v:
                            _check(v.get(k))
    return found


def universal_lookup(node_cfg, query, timeout=12.0):
    """Unified explorer resolver: returns `(result_type, payload, err_str)`.

    `result_type` is one of: `"block"`, `"tx"`, `"cpid"`, or `None` on error.
    Supports block height, 64-char hash/TxID, 32-char CPID, GRC address (via `beaconreport`),
    UTC date (`YYYY-MM-DD`), `'latest'`, or `'superblock'`.
    """
    kind, val, perr = parse_block_query(query)
    if perr:
        return None, None, perr
    if kind == "cpid":
        data, err = fetch_cpid_inspection(node_cfg, val, lookback=30, timeout=timeout)
        return ("cpid", data, "") if (data and not err) else (None, None, err)
    if kind == "address":
        cpid, b_entry, aerr = resolve_address_to_cpid(node_cfg, val, timeout=timeout)
        if aerr or not cpid:
            return None, None, aerr or f"No beacon linked to Gridcoin address {val}."
        data, err = fetch_cpid_inspection(node_cfg, cpid, lookback=30, timeout=timeout)
        if data and not err:
            data["resolved_from_address"] = val
            if isinstance(b_entry, dict):
                data["resolved_beacon"] = b_entry
            return "cpid", data, ""
        return None, None, err or f"Failed to inspect resolved CPID {cpid}."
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

    # Parse explainmagnitude (skip summary "Total" row)
    projs = []
    if isinstance(em_raw, list):
        for item in em_raw:
            if not isinstance(item, dict):
                continue
            pname = str(item.get("project") or item.get("Project") or "").strip()
            if not pname or pname.lower() in ("total", "summary"):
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
        "mrc_summary": None,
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
        pairs.append((f"Block / Research Subsidy", f"{b_sub:.8f} PoS  +  {r_sub:.8f} Research {unit}"))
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


def _unwrap_contract_average(contract_avg):
    """Extract metadata, projects map, magnitudes map, greylist & all-CPID credits from `currentcontractaverage`.

    Supports both the real Gridcoin 5.4/5.5 nested `{"contract": {...}, "beacon_count": ..., ...}`
    schema and flat legacy `{project_name: {...}}` dicts.
    """
    if not isinstance(contract_avg, dict) or not contract_avg:
        return {
            "meta": {},
            "projects": {},
            "magnitudes": {},
            "greylist_map": {},
            "all_cpid_credits": {},
        }

    contract = contract_avg.get("contract") if isinstance(contract_avg.get("contract"), dict) else None
    meta = {
        "beacon_count": _safe_int(contract_avg.get("beacon_count"), 0),
        "beacon_participant_count": _safe_int(contract_avg.get("beacon_participant_count"), 0),
        "avg_mag": _safe_float(contract_avg.get("avg_mag"), 0.0),
        "superblock_valid": contract_avg.get("superblock_valid") if isinstance(contract_avg.get("superblock_valid"), bool) else None,
        "quorum_hash": str(contract_avg.get("quorum_hash") or "").strip(),
        "size": _safe_int(contract_avg.get("size"), 0),
        "contract_version": _safe_int((contract or {}).get("version"), 0),
    }

    if contract is not None:
        projects = contract.get("projects") if isinstance(contract.get("projects"), dict) else {}
        magnitudes = contract.get("magnitudes") if isinstance(contract.get("magnitudes"), dict) else {}
        greylist_map = {}
        for item in (contract.get("project_greylist_status") or []):
            if isinstance(item, dict):
                pn = str(item.get("project") or item.get("project_name") or item.get("name") or "").strip()
                st = str(item.get("status") or "Greylisted").strip()
                if pn:
                    greylist_map[re.sub(r"[^a-z0-9]", "", pn.lower())] = (pn, st)
        all_cpid_credits = {}
        for item in (contract.get("project_all_cpid_total_credits") or []):
            if isinstance(item, dict):
                pn = str(item.get("project") or item.get("project_name") or item.get("name") or "").strip()
                cr = _safe_float(item.get("all_cpid_total_credit") or item.get("total_credit"), 0.0)
                if pn and cr > 0:
                    all_cpid_credits[re.sub(r"[^a-z0-9]", "", pn.lower())] = cr
        return {
            "meta": meta,
            "projects": projects,
            "magnitudes": magnitudes,
            "greylist_map": greylist_map,
            "all_cpid_credits": all_cpid_credits,
        }

    # Flat legacy fallback (`{project_name: {avg_rac, total_rac, ...}}`)
    skip_keys = {
        "total", "summary", "average", "version", "timestamp",
        "beacon_count", "beacon_participant_count", "avg_mag",
        "superblock_valid", "quorum_hash", "size",
    }
    flat_projs = {k: v for k, v in contract_avg.items() if str(k).lower() not in skip_keys}
    return {
        "meta": meta,
        "projects": flat_projs,
        "magnitudes": {},
        "greylist_map": {},
        "all_cpid_credits": {},
    }


def _summarize_contract_avg_raw(contract_avg):
    """Return a UI-safe copy of `currentcontractaverage` without dumping 1,200+ raw magnitude keys."""
    if not isinstance(contract_avg, dict) or not contract_avg:
        return {}
    c = contract_avg.get("contract")
    if not isinstance(c, dict):
        return contract_avg
    mags = c.get("magnitudes")
    beacons = c.get("beacons")
    if (not isinstance(mags, dict) or len(mags) <= 20) and (not isinstance(beacons, list) or len(beacons) <= 20):
        return contract_avg
    out = dict(contract_avg)
    c_copy = dict(c)
    if isinstance(mags, dict) and len(mags) > 20:
        ranked = sorted(
            ((str(k), _safe_float(v, 0.0)) for k, v in mags.items()),
            key=lambda kv: (-kv[1], kv[0]),
        )
        c_copy.pop("magnitudes", None)
        c_copy["magnitudes_count"] = len(ranked)
        c_copy["top_15_magnitudes"] = {k: v for k, v in ranked[:15]}
    if isinstance(beacons, list) and len(beacons) > 20:
        c_copy.pop("beacons", None)
        c_copy["beacons_count"] = len(beacons)
    out["contract"] = c_copy
    return out


def estimate_project_rac_rewards(project_row, target_rac, magnitude_unit=0.25):
    """Pure "What-If" RAC calculator for a single BOINC project row.

    Estimates resulting magnitude, daily/monthly GRC, and share of project RAC if the user
    achieves `target_rac` on this project (accounting for the user's current RAC in the pool).
    """
    p = project_row if isinstance(project_row, dict) else {}
    t_rac = max(0.0, _safe_float(target_rac, 0.0))
    mag_u = _safe_float(magnitude_unit, 0.25)
    if mag_u <= 0:
        mag_u = 0.25

    total_rac = max(0.0, _safe_float(p.get("total_rac"), 0.0))
    user_rac = max(0.0, _safe_float(p.get("user_rac"), 0.0))
    mag_pool = max(0.0, _safe_float(p.get("project_mag_pool"), 0.0))
    is_active = bool(p.get("is_active", mag_pool > 0))

    if t_rac <= 0 or not is_active or mag_pool <= 0:
        return {
            "target_rac": round(t_rac, 2),
            "est_mag": 0.0,
            "est_daily_grc": 0.0,
            "est_monthly_grc": 0.0,
            "est_share_pct": 0.0,
            "project_mag_pool": round(mag_pool, 2),
            "rac_per_1_mag": _safe_float(p.get("rac_per_1_mag"), 0.0),
            "magnitude_unit": mag_u,
            "is_active": is_active,
        }

    # Replace user's existing RAC in the pool if present, otherwise add to total pool
    other_rac = max(0.0, total_rac - user_rac) if (user_rac > 0 and total_rac >= user_rac) else total_rac
    denom = other_rac + t_rac
    frac = (t_rac / denom) if denom > 0 else 1.0
    est_mag = frac * mag_pool
    est_daily = est_mag * mag_u
    est_monthly = est_daily * 30.0
    return {
        "target_rac": round(t_rac, 2),
        "est_mag": round(est_mag, 2),
        "est_daily_grc": round(est_daily, 4),
        "est_monthly_grc": round(est_monthly, 2),
        "est_share_pct": round(frac * 100.0, 3),
        "project_mag_pool": round(mag_pool, 2),
        "rac_per_1_mag": round(total_rac / mag_pool, 1) if total_rac > 0 else 0.0,
        "magnitude_unit": mag_u,
        "is_active": is_active,
    }


def _build_leaderboard(magnitudes_map, meta=None, cpid="", magnitude_unit=0.25, top_n=50):
    """Build Network CPID Leaderboard + user rank/percentile from `contract.magnitudes`."""
    meta = meta if isinstance(meta, dict) else {}
    mag_u = _safe_float(magnitude_unit, 0.25)
    if mag_u <= 0:
        mag_u = 0.25
    user_cpid = str(cpid or "").strip().lower()

    entries = []
    if isinstance(magnitudes_map, dict):
        for k, v in magnitudes_map.items():
            c = str(k or "").strip().lower()
            m = _safe_float(v, 0.0)
            if c and m > 0:
                entries.append((c, m))
    entries.sort(key=lambda kv: (-kv[1], kv[0]))

    total_participants = len(entries) or _safe_int(meta.get("beacon_participant_count"), 0)
    total_mag = sum(m for _c, m in entries)
    avg_mag = _safe_float(meta.get("avg_mag"), 0.0)
    if avg_mag <= 0 and entries:
        avg_mag = total_mag / float(len(entries))

    user_rank = None
    user_mag = None
    user_percentile = None
    user_vs_avg_pct = None
    if user_cpid and entries:
        for idx, (c, m) in enumerate(entries, 1):
            if c == user_cpid:
                user_rank = idx
                user_mag = round(m, 2)
                user_percentile = round((idx / float(len(entries))) * 100.0, 2)
                if avg_mag > 0:
                    user_vs_avg_pct = round(((m - avg_mag) / avg_mag) * 100.0, 1)
                break

    top_cpids = []
    for idx, (c, m) in enumerate(entries[: max(1, int(top_n))], 1):
        top_cpids.append({
            "rank": idx,
            "cpid": c,
            "cpid_short": f"{c[:10]}…{c[-6:]}" if len(c) > 18 else c,
            "magnitude": round(m, 2),
            "share_pct": round((m / total_mag * 100.0), 3) if total_mag > 0 else 0.0,
            "est_daily_grc": round(m * mag_u, 2),
            "is_user": bool(user_cpid and c == user_cpid),
        })

    return {
        "available": bool(entries),
        "total_participants": total_participants,
        "beacon_count": _safe_int(meta.get("beacon_count"), 0),
        "total_magnitude": round(total_mag, 2),
        "avg_mag": round(avg_mag, 2),
        "magnitude_unit": mag_u,
        "user_cpid": user_cpid,
        "user_rank": user_rank,
        "user_mag": user_mag,
        "user_percentile": user_percentile,
        "user_vs_avg_pct": user_vs_avg_pct,
        "top_cpids": top_cpids,
    }


def _build_project_breakdown(
    contract_avg,
    explain_mag,
    projects_map,
    contract_projects=None,
    convergence=None,
    magnitude_unit=0.25,
):
    """Merge `currentcontractaverage`, `explainmagnitude`, `listprojects` & `convergencereport`."""
    by_key = {}
    mag_u = _safe_float(magnitude_unit, 0.25)
    if mag_u <= 0:
        mag_u = 0.25

    unwrapped = _unwrap_contract_average(contract_avg)
    ca_projects = unwrapped["projects"]
    ca_greylist = unwrapped["greylist_map"]
    ca_all_credits = unwrapped["all_cpid_credits"]

    def _norm_key(name):
        return re.sub(r"[^a-z0-9]", "", str(name or "").lower())

    def _ensure(name):
        k = _norm_key(name)
        if not k or k == "total":
            return None
        if k not in by_key:
            by_key[k] = {
                "name": str(name).strip(),
                "display_name": str(name).strip(),
                "status": "Active",
                "whitelist_status": "",
                "is_whitelisted": False,
                "is_greylisted": False,
                "is_excluded": False,
                "is_active": True,
                "display_url": "",
                "stats_url": "",
                "gdpr_controls": None,
                "requires_external_adapter": None,
                "whitelisted_time": "",
                "avg_rac": 0.0,
                "total_rac": 0.0,
                "team_total_credit": 0.0,
                "total_credit": 0.0,
                "all_cpid_total_credit": 0.0,
                "gridcoin_credit_share_pct": 0.0,
                "cpid_count": 0,
                "project_mag_pool": 0.0,
                "rac_per_1_mag": 0.0,
                "rac_per_1_grc_day": 0.0,
                "user_rac": 0.0,
                "user_mag": 0.0,
                "user_share_pct": 0.0,
                "user_rac_share_pct": 0.0,
                "raw_whitelist": {},
                "raw_contract": {},
            }
        return by_key[k]

    # 1. Whitelist projects (`listprojects`)
    if isinstance(projects_map, dict):
        for pname, info in projects_map.items():
            rec = _ensure(pname)
            if not rec:
                continue
            rec["is_whitelisted"] = True
            if isinstance(info, dict):
                rec["raw_whitelist"] = dict(info)
                dn = str(info.get("display_name") or "").strip()
                if dn:
                    rec["display_name"] = dn
                url = str(info.get("display_url") or info.get("base_url") or info.get("url") or "").strip()
                if url.endswith("/@"):
                    url = url[:-1]
                rec["display_url"] = url
                rec["stats_url"] = str(info.get("stats_url") or "").strip()
                if isinstance(info.get("gdpr_controls"), bool):
                    rec["gdpr_controls"] = info["gdpr_controls"]
                if isinstance(info.get("requires_external_adapter"), bool):
                    rec["requires_external_adapter"] = info["requires_external_adapter"]
                rec["whitelisted_time"] = str(info.get("time") or "").strip()
                st = str(info.get("status") or "").strip()
                if st:
                    rec["whitelist_status"] = st
                    rec["status"] = "Active (Override)" if "override" in st.lower() else st
                    if "grey" in st.lower() and "active" not in st.lower():
                        rec["is_greylisted"] = True
                elif info.get("greylisted"):
                    rec["status"] = "Greylisted"
                    rec["is_greylisted"] = True

    # 1b. Enrich with `currentcontractaverage.contract.project_greylist_status`
    for _k, (pname, st_g) in ca_greylist.items():
        rec = _ensure(pname)
        if rec and not ("override" in rec["whitelist_status"].lower()):
            rec["is_greylisted"] = True
            rec["status"] = "Auto-Greylisted" if "auto" in st_g.lower() else st_g

    # 1c. Enrich with live convergence report project states (`converged_projects`, `greylisted_projects`, `excluded_projects`)
    if isinstance(convergence, dict):
        for pname in (convergence.get("converged_projects") or []):
            _ensure(pname)
        for gp in (convergence.get("greylisted_projects") or []):
            rec = _ensure(gp.get("project_name"))
            if rec and not ("override" in rec["whitelist_status"].lower()):
                st_g = str(gp.get("status") or "Greylisted")
                rec["is_greylisted"] = True
                rec["status"] = "Auto-Greylisted" if "auto" in st_g.lower() else st_g
        for pname in (convergence.get("excluded_projects") or []):
            rec = _ensure(pname)
            if rec:
                rec["is_excluded"] = True
                rec["status"] = "Excluded"

    # 2. `currentcontractaverage` (real nested `contract.projects`: {average_rac, rac, total_credit} or flat fallback)
    if isinstance(ca_projects, dict):
        for pname, val in ca_projects.items():
            if str(pname).lower() in ("total", "summary", "average", "version", "timestamp"):
                continue
            rec = _ensure(pname)
            if not rec:
                continue
            if isinstance(val, dict):
                rec["raw_contract"] = dict(val)
                has_avg = any(k in val for k in ("average_rac", "avg_rac", "Average RAC"))
                has_tot = any(k in val for k in ("total_rac", "Total RAC", "team_rac"))
                avg_v = _safe_float(
                    val.get("average_rac") if "average_rac" in val else (val.get("avg_rac") or val.get("Average RAC")),
                    0.0,
                )
                # Real Gridcoin 5.4/5.5 uses `average_rac` (per-CPID avg) + `rac` (project total RAC)!
                if has_tot:
                    tot_v = _safe_float(val.get("total_rac") or val.get("Total RAC") or val.get("team_rac"), 0.0)
                elif has_avg and ("rac" in val or "RAC" in val):
                    tot_v = _safe_float(val.get("rac") if "rac" in val else val.get("RAC"), 0.0)
                else:
                    tot_v = 0.0
                    if avg_v <= 0:
                        avg_v = _safe_float(val.get("rac") or val.get("RAC"), 0.0)

                if avg_v > 0:
                    rec["avg_rac"] = avg_v
                if tot_v > 0:
                    rec["total_rac"] = tot_v
                tc = _safe_float(val.get("total_credit") or val.get("Total Credit"), 0.0)
                if tc > 0:
                    rec["team_total_credit"] = tc
                    rec["total_credit"] = tc
                cp = _safe_int(
                    val.get("cpid_count") or val.get("researchers_count") or val.get("cpids") or val.get("users"),
                    0,
                )
                if cp > 0:
                    rec["cpid_count"] = cp
            elif isinstance(val, (int, float)):
                rec["avg_rac"] = float(val)

    # 2b. `project_all_cpid_total_credits` -> Gridcoin share of total project credit %
    for k, all_cr in ca_all_credits.items():
        rec = by_key.get(k)
        if rec and all_cr > 0:
            rec["all_cpid_total_credit"] = all_cr
            if rec["team_total_credit"] > 0:
                pct = (rec["team_total_credit"] / all_cr) * 100.0
                rec["gridcoin_credit_share_pct"] = round(min(100.0, max(0.0, pct)), 2)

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
            if rec["team_total_credit"] <= 0:
                tc = _safe_float(val.get("total_credit"), 0.0)
                rec["team_total_credit"] = tc
                rec["total_credit"] = tc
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

    # 5. Derive estimated CPID counts, active pool size, competition metrics & user shares
    rows = list(by_key.values())
    active_rows = []
    for r in rows:
        if r["cpid_count"] <= 0 and r["total_rac"] > 0 and r["avg_rac"] > 0:
            r["cpid_count"] = max(1, int(round(r["total_rac"] / r["avg_rac"])))
        r["is_active"] = (not r["is_excluded"]) and (not r["is_greylisted"]) and (
            r["is_whitelisted"] or r["total_rac"] > 0 or r["avg_rac"] > 0 or r["user_mag"] > 0
        )
        if r["is_active"]:
            active_rows.append(r)

    active_count = len(active_rows)
    pool_per_project = (115000.0 / float(active_count)) if active_count > 0 else 0.0
    tot_user_mag = sum(r["user_mag"] for r in rows)

    for r in rows:
        r["user_share_pct"] = (r["user_mag"] / tot_user_mag * 100.0) if tot_user_mag > 0 else 0.0
        if r["user_rac"] > 0 and r["total_rac"] > 0:
            r["user_rac_share_pct"] = round((r["user_rac"] / r["total_rac"]) * 100.0, 4)
        if r["is_active"] and pool_per_project > 0:
            r["project_mag_pool"] = round(pool_per_project, 2)
            if r["total_rac"] > 0:
                rac_per_mag = r["total_rac"] / pool_per_project
                r["rac_per_1_mag"] = round(rac_per_mag, 1)
                r["rac_per_1_grc_day"] = round(rac_per_mag / mag_u, 1)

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
    magnitude_unit=0.25,
):
    """Pure-function Superblock Analysis builder (easy to unit test with synthetic data)."""
    sb_age = superblock_age if isinstance(superblock_age, dict) else {}
    cur_h = _safe_int(sb_age.get("Superblock Block Number"), 0)
    pend_h = _safe_int(sb_age.get("Pending Superblock Height"), 0)
    age_sec = sb_age.get("Superblock Age")
    age_hours = (float(age_sec) / 3600.0) if isinstance(age_sec, (int, float)) else None
    cur_ts_str = str(sb_age.get("Superblock Timestamp") or "-")
    mag_u = _safe_float(magnitude_unit, 0.25)
    if mag_u <= 0:
        mag_u = 0.25

    # Normalize & sort newest-first
    rows = []
    contract_projects = None
    for item in (superblocks_raw or []):
        norm = _normalize_superblock_row(item)
        if norm:
            rows.append(norm)
            if contract_projects is None and isinstance(item, dict):
                c_obj = item.get("contract_contents") if isinstance(item.get("contract_contents"), dict) else (
                    item.get("contract") if isinstance(item.get("contract"), dict) else None
                )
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

    unwrapped_ca = _unwrap_contract_average(contract_avg)
    contract_meta = unwrapped_ca["meta"]
    convergence = _parse_convergence_report(convergence_raw, manifests_raw=manifests_raw)
    if not convergence.get("quorum_hash") and contract_meta.get("quorum_hash"):
        convergence["quorum_hash"] = contract_meta["quorum_hash"]

    projects = _build_project_breakdown(
        contract_avg,
        explain_mag,
        projects_map,
        contract_projects=contract_projects,
        convergence=convergence,
        magnitude_unit=mag_u,
    )
    leaderboard = _build_leaderboard(
        unwrapped_ca["magnitudes"],
        meta=contract_meta,
        cpid=cpid,
        magnitude_unit=mag_u,
        top_n=50,
    )
    active_project_count = sum(1 for p in projects if p.get("is_active"))

    return {
        "cpid": str(cpid or ""),
        "magnitude_unit": mag_u,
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
        "contract_meta": contract_meta,
        "active_project_count": active_project_count,
        "projects": projects,
        "leaderboard": leaderboard,
        "history": rows,
        "raw": {
            "superblockage": sb_age,
            "convergencereport": convergence["raw"],
            "latest_manifests_by_scraper": convergence.get("latest_manifests") or {},
            "currentcontractaverage": _summarize_contract_avg_raw(contract_avg),
            "superblocks_count": len(rows),
            "latest_superblock": latest["raw"] if latest else {},
        },
    }


def _extract_mag_unit(mining_info):
    if isinstance(mining_info, dict):
        for mk in ("Magnitude Unit", "magnitude_unit", "current_magnitude_unit"):
            if mining_info.get(mk) is not None:
                v = _safe_float(mining_info.get(mk), 0.0)
                if v > 0:
                    return v
    return 0.25


def fetch_superblock_analysis(node_cfg, lookback=30, cpid="", timeout=12.0):
    """Fetch all live superblock diagnostic RPCs in a single batched round-trip."""
    lb = max(2, min(120, _safe_int(lookback, 30)))
    c_str = str(cpid or "").strip()
    valid_cpid = c_str if (c_str and c_str.upper() not in ("INVESTOR", "NONE", "-")) else ""

    sb_params = [lb, False, valid_cpid] if valid_cpid else [lb, False]
    calls = [
        ("superblockage", []),
        ("superblocks", sb_params),
        ("convergencereport", []),
        ("currentcontractaverage", []),
        ("explainmagnitude", []),
        ("listprojects", []),
        ("listmanifests", []),
        ("getmininginfo", []),
    ]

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
    mi, _ = res.get(7, (None, None))
    mag_unit = _extract_mag_unit(mi)

    if not valid_cpid and isinstance(mi, dict):
        found = str(mi.get("CPID") or mi.get("cpid") or "").strip()
        if found and found.upper() not in ("INVESTOR", "NONE", "-"):
            valid_cpid = found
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
        magnitude_unit=mag_unit,
    )
    return data, ""


def fetch_project_detail(node_cfg, project_name, timeout=12.0):
    """Fetch live competition, RAC, credit share & whitelist details for any single BOINC project."""
    target_key = re.sub(r"[^a-z0-9]", "", str(project_name or "").lower())
    if not target_key:
        return None, 0.25, "Missing project name."

    calls = [
        ("currentcontractaverage", []),
        ("listprojects", []),
        ("explainmagnitude", []),
        ("getmininginfo", []),
        ("convergencereport", []),
    ]
    try:
        res = gridcoin_rpc.rpc_batch(node_cfg, calls, timeout=timeout)
    except Exception as exc:
        return None, 0.25, redact_secrets(str(exc))

    contract_avg, _ = res.get(0, (None, None))
    projects_map, _ = res.get(1, (None, None))
    explain_mag, _ = res.get(2, (None, None))
    mi, _ = res.get(3, (None, None))
    conv_raw, _ = res.get(4, (None, None))
    mag_unit = _extract_mag_unit(mi)

    conv = _parse_convergence_report(conv_raw if isinstance(conv_raw, dict) else {})
    rows = _build_project_breakdown(
        contract_avg if isinstance(contract_avg, dict) else {},
        explain_mag if isinstance(explain_mag, list) else [],
        projects_map if isinstance(projects_map, dict) else {},
        convergence=conv,
        magnitude_unit=mag_unit,
    )
    for r in rows:
        if re.sub(r"[^a-z0-9]", "", r["name"].lower()) == target_key or re.sub(r"[^a-z0-9]", "", r["display_name"].lower()) == target_key:
            return r, mag_unit, ""
    return None, mag_unit, f"Project '{project_name}' not found in current contract or whitelist."


def format_short_sb_date(date_str, ts=0, height=0):
    """Format a superblock timestamp/date string cleanly as `MM-DD` for chart X-axis labels."""
    if isinstance(ts, (int, float)) and ts > 0:
        return datetime.datetime.fromtimestamp(int(ts), tz=datetime.timezone.utc).strftime("%m-%d")
    s = str(date_str or "").strip()
    if len(s) >= 10:
        if s[4] in ("-", "/") and s[7] in ("-", "/"):
            return s[5:10]
        if s[2] in ("-", "/") and s[5] in ("-", "/"):
            return s[:5]
    return f"#{height}" if height else (s[:10] or "-")


def analyze_project_history(superblocks_raw, project_name, user_rac=0.0):
    """Extract historical per-superblock stats for a single BOINC project from `superblocks [N, True]`.

    Pure function (zero DB, zero network) that computes chronological competition metrics:
    `total_rac`, `avg_rac`, `cpid_count`, `rac_per_1_mag`, `total_credit`, and OLS trends.
    """
    target_key = re.sub(r"[^a-z0-9]", "", str(project_name or "").lower())
    u_rac = max(0.0, _safe_float(user_rac, 0.0))
    rows = []

    for item in (superblocks_raw or []):
        if not isinstance(item, dict):
            continue
        norm = _normalize_superblock_row(item)
        if not norm:
            continue
        c_obj = item.get("contract_contents") if isinstance(item.get("contract_contents"), dict) else (
            item.get("contract") if isinstance(item.get("contract"), dict) else None
        )
        projs_map = None
        if c_obj and isinstance(c_obj.get("projects"), dict):
            projs_map = c_obj["projects"]
        elif isinstance(item.get("projects"), dict):
            projs_map = item["projects"]
        if not isinstance(projs_map, dict) or not projs_map:
            continue

        matched_val = None
        for pname, pval in projs_map.items():
            if re.sub(r"[^a-z0-9]", "", str(pname).lower()) == target_key:
                matched_val = pval
                break
        if not isinstance(matched_val, dict):
            continue

        has_avg = any(k in matched_val for k in ("average_rac", "avg_rac", "Average RAC"))
        has_tot = any(k in matched_val for k in ("total_rac", "Total RAC", "team_rac"))
        avg_v = _safe_float(
            matched_val.get("average_rac") if "average_rac" in matched_val else (matched_val.get("avg_rac") or matched_val.get("Average RAC")),
            0.0,
        )
        if has_tot:
            tot_v = _safe_float(matched_val.get("total_rac") or matched_val.get("Total RAC") or matched_val.get("team_rac"), 0.0)
        elif has_avg and ("rac" in matched_val or "RAC" in matched_val):
            tot_v = _safe_float(matched_val.get("rac") if "rac" in matched_val else matched_val.get("RAC"), 0.0)
        else:
            tot_v = _safe_float(matched_val.get("rac") or matched_val.get("RAC"), 0.0)

        tc = _safe_float(matched_val.get("total_credit") or matched_val.get("Total Credit"), 0.0)
        cp = _safe_int(matched_val.get("cpid_count") or matched_val.get("researchers_count") or matched_val.get("cpids"), 0)
        if cp <= 0 and tot_v > 0 and avg_v > 0:
            cp = max(1, int(round(tot_v / avg_v)))

        grey_cnt = 0
        if c_obj and isinstance(c_obj.get("project_greylist_status"), list):
            grey_cnt = len(c_obj["project_greylist_status"])
        # Active project pool denominator = total projects minus greylisted projects when total_projects includes greylisted
        tot_p_raw = norm["total_projects"] if norm["total_projects"] > 0 else len(projs_map)
        active_p = max(1, len(projs_map) - grey_cnt) if (grey_cnt > 0 and len(projs_map) > grey_cnt) else max(1, tot_p_raw)
        pool = (115000.0 / float(active_p)) if active_p > 0 else 0.0
        r1m = round(tot_v / pool, 1) if (tot_v > 0 and pool > 0) else 0.0
        u_share_est = round((u_rac / tot_v) * 100.0, 3) if (u_rac > 0 and tot_v > 0) else None

        rows.append({
            "height": norm["height"],
            "date": norm["date"],
            "short_date": format_short_sb_date(norm["date"], norm["ts"], norm["height"]),
            "ts": norm["ts"],
            "total_rac": round(tot_v, 1),
            "avg_rac": round(avg_v, 1),
            "cpid_count": cp,
            "rac_per_1_mag": r1m,
            "total_credit": round(tc, 1),
            "total_projects": active_p,
            "project_mag_pool": round(pool, 2),
            "user_share_at_current_rac": u_share_est,
            "delta_total_rac": None,
            "delta_cpids": None,
        })

    rows.sort(key=lambda r: r["height"], reverse=True)
    for i in range(len(rows) - 1):
        rows[i]["delta_total_rac"] = round(rows[i]["total_rac"] - rows[i + 1]["total_rac"], 1)
        if rows[i]["cpid_count"] > 0 and rows[i + 1]["cpid_count"] > 0:
            rows[i]["delta_cpids"] = rows[i]["cpid_count"] - rows[i + 1]["cpid_count"]

    chron = list(reversed(rows))
    trends = {
        "total_rac": compute_linear_trend([r["total_rac"] for r in chron], step_unit="SB", unit_label="RAC"),
        "avg_rac": compute_linear_trend([r["avg_rac"] for r in chron], step_unit="SB", unit_label="RAC"),
        "cpid_count": compute_linear_trend([r["cpid_count"] for r in chron], step_unit="SB", unit_label="CPIDs"),
        "rac_per_1_mag": compute_linear_trend([r["rac_per_1_mag"] for r in chron], step_unit="SB", unit_label="RAC"),
    }

    return {
        "project": str(project_name or ""),
        "count": len(rows),
        "user_rac": u_rac,
        "history": rows,
        "trends": trends,
    }


def fetch_project_history(node_cfg, project_name, lookback=30, user_rac=0.0, timeout=20.0):
    """Fetch on-chain project history across `lookback` superblocks via `superblocks [N, True]`."""
    lb = max(2, min(120, _safe_int(lookback, 30)))
    try:
        sb_list = gridcoin_rpc.rpc_call(node_cfg, "superblocks", [lb, True], timeout=max(16.0, float(timeout)))
    except Exception as exc:
        return None, redact_secrets(str(exc))
    if not isinstance(sb_list, list):
        return None, "Daemon did not return superblock contract history."
    data = analyze_project_history(sb_list, project_name, user_rac=user_rac)
    return data, ""


# ---------------------------------------------------------------------------
# Sortable Projects Helper (Shared by GTK 4 & TUI)
# ---------------------------------------------------------------------------

PROJECT_SORT_KEYS = (
    ("user_mag", "Your Mag"),
    ("total_rac", "Total RAC"),
    ("avg_rac", "Avg RAC"),
    ("cpid_count", "CPIDs"),
    ("rac_per_1_mag", "RAC/1Mag"),
    ("user_share_pct", "Share"),
    ("name", "Project"),
    ("status", "Status"),
)


def sort_projects(projects, sort_key="user_mag", ascending=False):
    """Return a newly sorted list of project rows by `sort_key` and direction."""
    rows = list(projects or [])
    k = str(sort_key or "user_mag")
    if k in ("name", "display_name", "status"):
        def _txt_key(r):
            if k == "status":
                return (str(r.get("status") or "").lower(), str(r.get("display_name") or r.get("name") or "").lower())
            return (str(r.get("display_name") or r.get("name") or "").lower(),)
        rows.sort(key=_txt_key, reverse=(not ascending))
        return rows

    def _num_key(r):
        v = _safe_float(r.get(k), 0.0)
        return (v, str(r.get("display_name") or r.get("name") or "").lower())

    rows.sort(key=_num_key, reverse=(not ascending))
    return rows


# ---------------------------------------------------------------------------
# Network Beacons Explorer & GRC Address -> CPID Resolver (`beaconreport`)
# ---------------------------------------------------------------------------

def parse_beacon_report(raw_beacons, now_ts=None):
    """Parse real `beaconreport` list into normalized rows, summary KPIs & address/CPID indexes."""
    now = int(now_ts) if now_ts is not None else int(time.time())
    items = raw_beacons if isinstance(raw_beacons, list) else []
    rows = []
    by_addr = {}
    by_addr_low = {}
    by_cpid = {}
    cnt_active = 0
    cnt_pending = 0
    cnt_other = 0
    cnt_expiring = 0
    cnt_recent_30d = 0

    for entry in items:
        if not isinstance(entry, dict):
            continue
        cpid = str(entry.get("cpid") or "").strip().lower()
        addr = str(entry.get("address") or "").strip()
        if not cpid and not addr:
            continue
        ts = _safe_int(entry.get("timestamp"), 0)
        st_text = str(entry.get("status_text") or entry.get("status") or "Unknown").strip()
        st_low = st_text.lower()
        age_days = round(max(0.0, (now - ts) / 86400.0), 1) if ts > 0 else None
        days_left = round(180.0 - age_days, 1) if age_days is not None else None
        is_active = "active" in st_low or entry.get("status") == 2
        is_pending = "pend" in st_low or entry.get("status") == 1
        # Flag expiring soon strictly for beacons approaching the 180-day renewal window (0 < left <= 30)
        expiring_soon = bool(is_active and days_left is not None and 0.0 < days_left <= 30.0)
        recent_30d = bool(age_days is not None and age_days <= 30.0)

        if is_active:
            cnt_active += 1
        elif is_pending:
            cnt_pending += 1
        else:
            cnt_other += 1
        if expiring_soon:
            cnt_expiring += 1
        if recent_30d:
            cnt_recent_30d += 1

        row = {
            "cpid": cpid,
            "address": addr,
            "timestamp": ts,
            "registered_utc": gridcoin_rpc.fmt_timestamp(ts) if ts > 0 else "-",
            "age_days": age_days,
            "days_left": days_left,
            "expiring_soon": expiring_soon,
            "recent_30d": recent_30d,
            "status_code": entry.get("status"),
            "status_text": st_text,
            "is_active": is_active,
            "is_pending": is_pending,
            "hash": str(entry.get("hash") or "").strip(),
            "prev_beacon_hash": str(entry.get("prev_beacon_hash") or "").strip(),
            "raw": entry,
        }
        rows.append(row)
        if addr:
            by_addr[addr] = row
            by_addr_low[addr.lower()] = row
        if cpid:
            by_cpid[cpid] = row

    # Sort newest beacons first so recent registrations & renewals are immediately visible
    rows.sort(key=lambda r: (0 if r["is_pending"] else (1 if r["expiring_soon"] else 2), -(r["timestamp"] or 0), r["cpid"]))
    return {
        "total": len(rows),
        "active": cnt_active,
        "pending": cnt_pending,
        "other": cnt_other,
        "expiring_30d": cnt_expiring,
        "recent_30d": cnt_recent_30d,
        "beacons": rows,
        "by_address": by_addr,
        "by_address_lower": by_addr_low,
        "by_cpid": by_cpid,
    }


def fetch_beacons_report(node_cfg, timeout=14.0):
    """Fetch & parse live network beacons via `beaconreport`."""
    try:
        raw = gridcoin_rpc.rpc_call(node_cfg, "beaconreport", [], timeout=timeout)
    except Exception as exc:
        return None, redact_secrets(str(exc))
    if not isinstance(raw, list):
        return None, "Daemon did not return a beaconreport array."
    return parse_beacon_report(raw), ""


def resolve_address_to_cpid(node_cfg, address, timeout=12.0):
    """Resolve a Gridcoin Base58 address (`S...`/`R...`/`m...`/`n...`) to its linked CPID via `beaconreport`."""
    addr = str(address or "").strip()
    if not addr:
        return None, None, "Empty Gridcoin address."
    rep, err = fetch_beacons_report(node_cfg, timeout=timeout)
    if err or not rep:
        return None, None, err or "Could not query beaconreport."
    hit = rep["by_address"].get(addr) or rep["by_address_lower"].get(addr.lower())
    if not hit or not hit.get("cpid"):
        return None, None, f"No active/pending beacon found for address {addr}."
    return hit["cpid"], hit, ""


# ---------------------------------------------------------------------------
# On-Chain Protocol Rules (`listprotocolentries`) + Network MRC Economics
# ---------------------------------------------------------------------------

_PROTOCOL_DESCRIPTIONS = {
    "blockreward1": "Constant Block Reward (CBR) PoS subsidy per staked block (in Halfords / 1e8 = GRC).",
    "magnitudeunit": "GRC earned per 1.0 Magnitude per day (exact on-chain rational fraction).",
    "magnitudeweightfactor": "Weight multiplier applied to researcher Magnitude in PoS staking weight.",
    "REQUIRE_TEAM_WHITELIST_MEMBERSHIP": "Whether BOINC crunchers must join a whitelisted team to earn rewards.",
    "TEAM_WHITELIST": "Approved BOINC team names when team membership is required.",
    "EXTERNAL_ADAPTER_PROJECTS": "Projects requiring an external stats adapter (e.g., Folding@home).",
    "ALLOW_NONSCRAPER_NODE_STATS_DOWNLOAD": "Whether non-scraper nodes are permitted to download BOINC stats directly.",
    "SCRAPER_MISBEHAVING_NODE_BANSCORE": "Banscore penalty applied to peers serving invalid scraper manifest data.",
    "superblock_spacing": "Target spacing between consecutive superblocks.",
}


def _decode_protocol_value(key, raw_val):
    """Decode rational fractions, Halford amounts, and team lists into human-friendly text."""
    k = str(key or "").strip()
    v = str(raw_val if raw_val is not None else "").strip()
    if not v:
        return "-", None

    # Rational fraction like "103050/100000" or "618034/1000000"
    if "/" in v and len(v.split("/")) == 2:
        num_s, den_s = v.split("/", 1)
        try:
            num_v, den_v = float(num_s), float(den_s)
            if den_v != 0:
                dec = num_v / den_v
                if k.lower() == "magnitudeunit":
                    return f"{dec:.5f} GRC/Mag/day  ({v})", dec
                return f"{dec:.6f}  ({v})", dec
        except ValueError:
            pass

    # Block reward in Halfords (1 GRC = 100,000,000 Halfords)
    if k.lower().startswith("blockreward") and v.isdigit():
        iv = int(v)
        if iv >= 1_000_000:
            grc = iv / 1e8
            return f"{grc:,.8f} GRC  (raw {iv:,})", grc
        return f"{iv} GRC", float(iv)

    # Team whitelist separated by <> or |
    if k.upper() == "TEAM_WHITELIST":
        primary = v.split("|", 1)[0]
        teams = [t.strip() for t in primary.split("<>") if t.strip()]
        if teams:
            return f"{len(teams)} teams: {', '.join(teams[:6])}" + (f" (+{len(teams) - 6} more)" if len(teams) > 6 else ""), len(teams)

    return v, None


def parse_protocol_entries(raw):
    """Parse real `listprotocolentries` JSON into active/deleted structured entries."""
    if isinstance(raw, dict):
        items = raw.get("current_protocol_entries")
        if not isinstance(items, list):
            items = []
    elif isinstance(raw, list):
        items = raw
    else:
        items = []

    entries = []
    active_cnt = 0
    deleted_cnt = 0
    decoded_map = {}

    for item in items:
        if not isinstance(item, dict):
            continue
        key = str(item.get("protocol_entry_key") or item.get("key") or "").strip()
        if not key:
            continue
        raw_val = str(item.get("protocol_entry_value") if item.get("protocol_entry_value") is not None else item.get("value", "")).strip()
        status = str(item.get("protocol_entry_status") or item.get("status") or "Active").strip()
        is_deleted = "delet" in status.lower()
        if is_deleted:
            deleted_cnt += 1
        else:
            active_cnt += 1
        disp_val, num_val = _decode_protocol_value(key, raw_val)
        ts = _safe_int(item.get("protocol_entry_timestamp"), 0)
        time_str = str(item.get("protocol_entry_time") or (gridcoin_rpc.fmt_timestamp(ts) if ts > 0 else "-")).strip()
        tx_hash = str(item.get("current_protocol_entry_tx_hash") or "").strip()
        if tx_hash.lower() == "null":
            tx_hash = ""
        desc = _PROTOCOL_DESCRIPTIONS.get(key) or _PROTOCOL_DESCRIPTIONS.get(key.lower()) or "On-chain Gridcoin protocol governance directive."

        row = {
            "key": key,
            "raw_value": raw_val,
            "display_value": disp_val,
            "numeric_value": num_val,
            "status": status,
            "is_deleted": is_deleted,
            "timestamp": ts,
            "time_utc": time_str,
            "tx_hash": tx_hash,
            "description": desc,
            "raw": item,
        }
        entries.append(row)
        if not is_deleted:
            decoded_map[key] = row

    entries.sort(key=lambda r: (1 if r["is_deleted"] else 0, r["key"].lower()))
    return {
        "total": len(entries),
        "active_count": active_cnt,
        "deleted_count": deleted_cnt,
        "entries": entries,
        "by_key": decoded_map,
        "raw": raw if raw is not None else {},
    }


def fetch_protocol_rules(node_cfg, timeout=12.0):
    """Fetch instant in-memory on-chain protocol rules (`listprotocolentries` + `getmininginfo`).

    Note: Does NOT run unbounded `getmrcinfo '*'` automatically because scanning from V12 to tip
    walks ~1.5M blocks on disk and can spike RAM/CPU on daemons.
    """
    from core import node_ops

    calls = [
        ("listprotocolentries", []),
        ("getmininginfo", []),
    ]
    try:
        res = gridcoin_rpc.rpc_batch(node_cfg, calls, timeout=timeout)
    except Exception as exc:
        return None, redact_secrets(str(exc))

    proto_raw, err_p = res.get(0, (None, None))
    mi_raw, err_m = res.get(1, (None, None))

    if err_p and err_m:
        return None, redact_secrets(str(err_p))

    proto = parse_protocol_entries(proto_raw if not err_p else {})
    mag_u = _extract_mag_unit(mi_raw)
    return {
        "protocol": proto,
        "network_mrc": node_ops.normalize_mrc_info(None),
        "magnitude_unit": mag_u,
        "protocol_err": redact_secrets(str(err_p)) if err_p else "",
        "mrc_err": "",
        "raw": {
            "listprotocolentries": proto_raw if proto_raw is not None else {},
            "getmininginfo": mi_raw if isinstance(mi_raw, dict) else {},
        },
    }, ""
