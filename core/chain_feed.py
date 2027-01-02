"""Pure on-chain Contract Activity Feed & Supply / Emission Telemetry.

Built on real Gridcoin 5.4/5.5 RPCs without heavy full-chain scans:
- `getinfo` — live `moneysupply`
- `getblockstats 1 960` — fast daemon-computed 24h PoS (CBR) vs Research emission, spacing vs 90s target & top stakers
- `getblockbynumber [h, False]` + `getblockbynumber [h, True]` ONLY on non-empty blocks (`len(tx) > 2` or superblocks)
  so contract extraction works even when `txindex=0` and stays lightweight.
"""

import re
import threading

from core import gridcoin_rpc
from core.config_manager import redact_secrets


FEED_WINDOW_CHOICES = (100, 200, 400)
TARGET_BLOCK_SPACING_SEC = 90.0
_MAX_VERBOSE_BLOCKS = 80

_FEED_LOCK = threading.Lock()
_FEED_VERBOSE_CACHE = {}
_MAX_FEED_CACHE = 400

_HEX32_RE = re.compile(r"^[0-9a-fA-F]{32}$")

FEED_CATEGORIES = (
    ("all", "All"),
    ("mrc", "MRC"),
    ("beacon", "Beacon"),
    ("governance", "Poll / Vote"),
    ("protocol", "Protocol / Proj"),
    ("superblock", "Superblock"),
)


def _safe_int(val, default=0):
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _safe_float(val, default=0.0):
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _normalize_contract_category(ctype_raw):
    t = str(ctype_raw or "").strip().lower()
    if "mrc" in t:
        return "mrc", "MRC Claim"
    if "beacon" in t:
        return "beacon", "Beacon"
    if "vote" in t:
        return "governance", "Vote"
    if "poll" in t:
        return "governance", "Poll"
    if "protocol" in t:
        return "protocol", "Protocol"
    if "project" in t or "whitelist" in t:
        return "protocol", "Project"
    if "scraper" in t:
        return "protocol", "Scraper"
    if "superblock" in t:
        return "superblock", "Superblock"
    if "sidestake" in t:
        return "other", "Side-Stake"
    if "message" in t:
        return "other", "Message"
    return "other", (ctype_raw or "Contract").strip().title()


def _extract_contract_summary(cat, ctype, action, body):
    """Produce a concise human-readable summary & optional CPID / amount for one contract."""
    b = body if isinstance(body, dict) else {}
    cpid = ""
    for ck in ("cpid", "mining_id", "CPID"):
        v = str(b.get(ck) or "").strip()
        if _HEX32_RE.match(v):
            cpid = v
            break

    act_s = f"[{action}] " if action else ""
    if cat == "mrc":
        amt = _safe_float(b.get("research_subsidy") or b.get("claim") or b.get("amount") or b.get("reward"), 0.0)
        fee = _safe_float(b.get("fee") or b.get("mrc_fee") or b.get("fee_grc"), 0.0)
        net = max(0.0, amt - fee) if amt > 0 else 0.0
        fee_pct = (fee / amt * 100.0) if (amt > 0 and fee > 0) else None
        parts = []
        if cpid:
            parts.append(f"CPID {cpid[:8]}…{cpid[-4:]}")
        if amt > 0:
            parts.append(f"Net {net:,.2f} GRC")
            if fee > 0 and fee_pct is not None:
                parts.append(f"Fee {fee:,.2f} ({fee_pct:.1f}%)")
        elif fee > 0:
            parts.append(f"Fee {fee:,.2f} GRC")
        return (" • ".join(parts) if parts else f"{act_s}MRC request"), cpid, amt

    if cat == "beacon":
        addr = str(b.get("address") or b.get("public_key") or "").strip()
        act_lbl = "Revoke" if "remov" in action.lower() else "Advertise / Renew"
        bits = [act_lbl]
        if cpid:
            bits.append(f"CPID {cpid[:8]}…{cpid[-4:]}")
        if addr:
            bits.append(addr[:14] + "…" if len(addr) > 16 else addr)
        return " • ".join(bits), cpid, 0.0

    if cat == "governance":
        title = str(b.get("title") or b.get("poll_title") or b.get("question") or "").strip()
        val = str(b.get("value") or b.get("choices") or b.get("response") or b.get("answers") or "").strip()
        poll_tx = str(b.get("poll_txid") or b.get("poll") or "").strip()
        if "vote" in str(ctype).lower():
            bits = []
            if title:
                bits.append(title[:46])
            elif poll_tx:
                bits.append(f"Poll {poll_tx[:10]}…")
            if val:
                bits.append(f"→ {val[:26]}")
            return (" ".join(bits) if bits else "Poll vote cast"), cpid, 0.0
        return (f"New Poll: {title[:60]}" if title else "New governance poll"), cpid, 0.0

    if cat == "protocol":
        key = str(b.get("key") or b.get("name") or b.get("project") or b.get("address") or "").strip()
        val = str(b.get("value") or b.get("status") or "").strip()
        bits = [f"{act_s}{key}" if key else f"{act_s}{ctype}"]
        if val:
            bits.append(f"= {val[:38]}")
        return " ".join(bits).strip(), cpid, 0.0

    if cat == "superblock":
        projs = _safe_int(b.get("projects") or b.get("total_projects"), 0)
        return (f"Superblock contract ({projs} projects)" if projs > 0 else "Superblock contract"), cpid, 0.0

    # Generic contract fallback
    bits = []
    for k in ("cpid", "address", "title", "project", "name", "key", "value", "status", "message"):
        v = b.get(k)
        if v is not None and v != "" and not isinstance(v, (dict, list)):
            bits.append(f"{k}={str(v)[:28]}")
    return (f"{act_s}{', '.join(bits[:4])}" if bits else f"{act_s}{ctype} contract").strip(), cpid, 0.0


def extract_contract_events(blocks_verbose):
    """Extract normalized on-chain contract & superblock events from decoded blocks (newest first)."""
    events = []
    counts = {
        "all": 0,
        "mrc": 0,
        "beacon": 0,
        "governance": 0,
        "protocol": 0,
        "superblock": 0,
        "other": 0,
    }
    ordered = sorted(
        (b for b in (blocks_verbose or []) if isinstance(b, dict)),
        key=lambda b: _safe_int(b.get("height"), 0),
        reverse=True,
    )

    for blk in ordered:
        h = _safe_int(blk.get("height"), 0)
        bhash = str(blk.get("hash") or "").strip()
        ts = _safe_int(blk.get("time"), 0)
        t_str = gridcoin_rpc.fmt_timestamp(ts) if ts > 0 else "-"
        is_sb = bool(blk.get("IsSuperBlock") or blk.get("is_super_block") or blk.get("is_superblock"))
        sb_emitted = False

        txs = blk.get("tx") if isinstance(blk.get("tx"), list) else []
        for tx in txs:
            if not isinstance(tx, dict):
                continue
            txid = str(tx.get("txid") or "").strip()
            tx_ts = _safe_int(tx.get("time"), ts) or ts
            tx_t_str = gridcoin_rpc.fmt_timestamp(tx_ts) if tx_ts > 0 else t_str
            contracts = tx.get("contracts") if isinstance(tx.get("contracts"), list) else []
            for c in contracts:
                if not isinstance(c, dict):
                    continue
                ctype = str(c.get("type") or c.get("contract_type") or "contract").strip()
                action = str(c.get("action") or "").strip()
                body = c.get("body") if isinstance(c.get("body"), dict) else c
                cat, type_label = _normalize_contract_category(ctype)
                if cat == "superblock":
                    sb_emitted = True
                summary, cpid, amt = _extract_contract_summary(cat, ctype, action, body)
                events.append({
                    "height": h,
                    "block_hash": bhash,
                    "txid": txid,
                    "txid_short": (txid[:10] + "…" + txid[-6:]) if len(txid) > 18 else txid,
                    "time": tx_ts,
                    "time_str": tx_t_str,
                    "category": cat,
                    "type_raw": ctype,
                    "type_label": type_label,
                    "action": action,
                    "summary": summary,
                    "cpid": cpid,
                    "amount": round(amt, 4) if amt > 0 else 0.0,
                })
                counts["all"] += 1
                counts[cat] = counts.get(cat, 0) + 1

        # Emit superblock event even if block didn't carry a decoded `contracts` entry
        if is_sb and not sb_emitted:
            claim = blk.get("claim") if isinstance(blk.get("claim"), dict) else {}
            qh = str(claim.get("quorum_hash") or "").strip()
            q_note = f"Quorum {qh[:12]}…" if (qh and set(qh) != {"0"}) else "Network superblock"
            events.append({
                "height": h,
                "block_hash": bhash,
                "txid": "",
                "txid_short": (bhash[:10] + "…" + bhash[-6:]) if len(bhash) > 18 else bhash,
                "time": ts,
                "time_str": t_str,
                "category": "superblock",
                "type_raw": "superblock",
                "type_label": "Superblock",
                "action": "mint",
                "summary": f"Superblock #{h:,} • {q_note}",
                "cpid": "",
                "amount": 0.0,
            })
            counts["all"] += 1
            counts["superblock"] += 1

    return events, counts


def parse_supply_and_emission(info_raw, stats_24h_raw, stats_win_raw=None):
    """Parse `getinfo` + `getblockstats 1 960` into Supply, Emission & Spacing telemetry."""
    info = info_raw if isinstance(info_raw, dict) else {}
    s24 = stats_24h_raw if isinstance(stats_24h_raw, dict) else {}
    swin = stats_win_raw if isinstance(stats_win_raw, dict) else {}

    moneysupply = _safe_float(info.get("moneysupply"), 0.0)
    gen = s24.get("general") if isinstance(s24.get("general"), dict) else {}
    cnt = s24.get("counts") if isinstance(s24.get("counts"), dict) else {}
    tot = s24.get("totals") if isinstance(s24.get("totals"), dict) else {}
    avg = s24.get("averages") if isinstance(s24.get("averages"), dict) else {}
    cpids_map = s24.get("cpids") if isinstance(s24.get("cpids"), dict) else {}

    blocks_24 = _safe_int(gen.get("blocks") or cnt.get("block"), 0)
    span_hours = _safe_float(gen.get("time_span_hour"), 0.0)
    spacing_sec = _safe_float(avg.get("spacing_sec"), 0.0)
    blocks_per_day = _safe_float(avg.get("block_per_day"), 0.0)
    if blocks_per_day <= 0 and spacing_sec > 0:
        blocks_per_day = 86400.0 / spacing_sec

    # Note: Gridcoin's RPC key is legacy `totals.interest`, which represents PoS CBR block rewards.
    pos_cbr_raw = _safe_float(tot.get("interest"), 0.0)
    research_raw = _safe_float(tot.get("research"), 0.0)
    mint_raw = _safe_float(tot.get("mint"), 0.0)
    if mint_raw <= 0 and (pos_cbr_raw > 0 or research_raw > 0):
        mint_raw = pos_cbr_raw + research_raw
    fees_raw = _safe_float(tot.get("fees"), 0.0)

    # Normalize to an exact 24.0h daily rate if `time_span_hour` != 24h
    day_scale = (24.0 / span_hours) if span_hours > 0.25 else 1.0
    pos_cbr_24h = round(pos_cbr_raw * day_scale, 2)
    research_24h = round(research_raw * day_scale, 2)
    total_mint_24h = round(mint_raw * day_scale, 2)
    fees_24h = round(fees_raw * day_scale, 4)

    em_sum = pos_cbr_raw + research_raw
    pos_share_pct = round((pos_cbr_raw / em_sum) * 100.0, 1) if em_sum > 0 else 0.0
    research_share_pct = round((research_raw / em_sum) * 100.0, 1) if em_sum > 0 else 0.0
    annual_inflation_pct = (
        round((total_mint_24h * 365.25 / moneysupply) * 100.0, 2)
        if (moneysupply > 0 and total_mint_24h > 0)
        else None
    )

    empty_cnt = _safe_int(cnt.get("empty_block"), 0)
    boinc_cnt = _safe_int(cnt.get("boincreward"), 0)
    tx_cnt = _safe_int(cnt.get("transaction"), 0)
    sb_cnt = _safe_int(cnt.get("super"), 0)
    empty_pct = round((empty_cnt / float(blocks_24)) * 100.0, 1) if blocks_24 > 0 else 0.0
    research_blk_pct = round((boinc_cnt / float(blocks_24)) * 100.0, 1) if blocks_24 > 0 else 0.0

    # Top stakers from `getblockstats.cpids` (fractions 0.0..1.0)
    top_stakers = []
    noncruncher_pct = 0.0
    for cid, frac in sorted(cpids_map.items(), key=lambda kv: (-_safe_float(kv[1], 0.0), str(kv[0]))):
        pct = round(_safe_float(frac, 0.0) * 100.0, 1)
        if pct <= 0:
            continue
        is_nc = str(cid).upper() in ("NONCRUNCHER", "INVESTOR", "")
        if is_nc:
            noncruncher_pct = round(noncruncher_pct + pct, 1)
        top_stakers.append({
            "cpid": str(cid),
            "is_noncruncher": is_nc,
            "pct": pct,
            "est_blocks": int(round(_safe_float(frac, 0.0) * blocks_24)) if blocks_24 > 0 else 0,
        })

    w_gen = swin.get("general") if isinstance(swin.get("general"), dict) else {}
    w_tot = swin.get("totals") if isinstance(swin.get("totals"), dict) else {}
    w_avg = swin.get("averages") if isinstance(swin.get("averages"), dict) else {}

    return {
        "moneysupply": round(moneysupply, 4),
        "annual_inflation_pct": annual_inflation_pct,
        "blocks_sample": blocks_24,
        "first_height": _safe_int(gen.get("first_height"), 0),
        "last_height": _safe_int(gen.get("last_height"), 0),
        "time_span_hours": round(span_hours, 2),
        "avg_spacing_sec": round(spacing_sec, 1) if spacing_sec > 0 else None,
        "spacing_delta_sec": round(spacing_sec - TARGET_BLOCK_SPACING_SEC, 1) if spacing_sec > 0 else None,
        "blocks_per_day": round(blocks_per_day, 1) if blocks_per_day > 0 else None,
        "pos_cbr_24h": pos_cbr_24h,
        "research_24h": research_24h,
        "total_mint_24h": total_mint_24h,
        "fees_24h": fees_24h,
        "pos_share_pct": pos_share_pct,
        "research_share_pct": research_share_pct,
        "empty_block_pct": empty_pct,
        "research_block_pct": research_blk_pct,
        "tx_count_sample": tx_cnt,
        "superblocks_sample": sb_cnt,
        "avg_block_size_kb": round(_safe_float(avg.get("blocksizek"), 0.0), 2),
        "max_block_size_kb": round(_safe_float(gen.get("max_blocksizek"), 0.0), 2),
        "avg_pos_diff": round(_safe_float(avg.get("posdiff"), 0.0), 3),
        "min_pos_diff": round(_safe_float(gen.get("min_posdiff"), 0.0), 3),
        "max_pos_diff": round(_safe_float(gen.get("max_posdiff"), 0.0), 3),
        "noncruncher_pct": noncruncher_pct,
        "top_stakers": top_stakers[:12],
        "window_stats": {
            "blocks": _safe_int(w_gen.get("blocks"), 0),
            "pos_cbr": round(_safe_float(w_tot.get("interest"), 0.0), 2),
            "research": round(_safe_float(w_tot.get("research"), 0.0), 2),
            "mint": round(_safe_float(w_tot.get("mint"), 0.0), 2),
            "spacing_sec": round(_safe_float(w_avg.get("spacing_sec"), 0.0), 1),
        },
    }


def _scan_non_empty_blocks_verbose(node_cfg, tip_height, window, timeout=18.0):
    """Two-phase lightweight scan: headers first, verbose `txinfo=True` ONLY on blocks with >2 txs or superblocks."""
    tip = int(tip_height or 0)
    if tip <= 0:
        return [], 0, 0
    n = max(20, min(400, int(window or 100)))
    start_h = max(1, tip - n + 1)
    heights = list(range(tip, start_h - 1, -1))
    nkey = gridcoin_rpc._node_cache_key(node_cfg)

    # Phase 1: Lightweight `getblockbynumber [h, False]` to find blocks containing extra txs / superblocks
    candidate_heights = []
    scanned_headers = 0
    chunk_hdr = 50
    for off in range(0, len(heights), chunk_hdr):
        chunk = heights[off : off + chunk_hdr]
        try:
            res = gridcoin_rpc.rpc_batch(node_cfg, [("getblockbynumber", [int(h), False]) for h in chunk], timeout=timeout)
        except Exception:
            break
        for idx, h in enumerate(chunk):
            blk, err = res.get(idx, (None, "missing"))
            if isinstance(blk, dict) and not err:
                scanned_headers += 1
                txs = blk.get("tx") if isinstance(blk.get("tx"), list) else []
                is_sb = bool(blk.get("IsSuperBlock") or blk.get("is_super_block"))
                # Include blocks with >2 txs (contracts/transfers) or superblocks; also check every block's coinstake
                # only if it's a superblock or has extra txs (keeps RPC load minimal on 68%-empty blocks).
                if len(txs) > 2 or is_sb:
                    candidate_heights.append(h)

    # Bound verbose fetches to stay responsive even on busy windows
    candidate_heights = candidate_heights[:_MAX_VERBOSE_BLOCKS]

    # Phase 2: Fetch verbose `getblockbynumber [h, True]` only for uncached candidate heights
    with _FEED_LOCK:
        cache = _FEED_VERBOSE_CACHE.setdefault(nkey, {})
        missing = [h for h in candidate_heights if (h not in cache) or (tip - h < 2)]

    chunk_v = 20
    for off in range(0, len(missing), chunk_v):
        chunk = missing[off : off + chunk_v]
        try:
            res = gridcoin_rpc.rpc_batch(node_cfg, [("getblockbynumber", [int(h), True]) for h in chunk], timeout=timeout)
        except Exception:
            break
        with _FEED_LOCK:
            cache = _FEED_VERBOSE_CACHE.setdefault(nkey, {})
            for idx, h in enumerate(chunk):
                blk, err = res.get(idx, (None, "missing"))
                if isinstance(blk, dict) and not err:
                    cache[h] = blk
            if len(cache) > _MAX_FEED_CACHE:
                keep_min = tip - _MAX_FEED_CACHE
                for old_h in list(cache.keys()):
                    if old_h < keep_min:
                        cache.pop(old_h, None)

    with _FEED_LOCK:
        cache = _FEED_VERBOSE_CACHE.get(nkey, {})
        verbose_blocks = [cache[h] for h in candidate_heights if h in cache]
    return verbose_blocks, scanned_headers, len(candidate_heights)


def fetch_chain_feed(node_cfg, window=100, timeout=18.0):
    """Fetch live Supply/Emission telemetry (`getinfo` + `getblockstats`) & recent Contract Activity Feed."""
    win = int(window or 100)
    if win not in FEED_WINDOW_CHOICES:
        win = max(50, min(400, win))

    calls = [
        ("getinfo", []),
        ("getblockstats", [1, 960]),
        ("getblockstats", [1, win]),
    ]
    try:
        res = gridcoin_rpc.rpc_batch(node_cfg, calls, timeout=timeout)
    except Exception as exc:
        return None, redact_secrets(str(exc))

    info_raw, err_info = res.get(0, (None, None))
    stats_24h, err_s24 = res.get(1, (None, None))
    stats_win, _ = res.get(2, (None, None))

    if err_info and err_s24:
        return None, redact_secrets(str(err_info))

    info_d = info_raw if isinstance(info_raw, dict) else {}
    tip_h = _safe_int(info_d.get("blocks"), 0)
    if tip_h <= 0 and isinstance(stats_24h, dict):
        tip_h = _safe_int((stats_24h.get("general") or {}).get("last_height"), 0)

    supply = parse_supply_and_emission(info_d, stats_24h, stats_win)
    verbose_blocks, scanned_headers, non_empty_cnt = (
        _scan_non_empty_blocks_verbose(node_cfg, tip_h, win, timeout=timeout) if tip_h > 0 else ([], 0, 0)
    )
    events, counts_by_type = extract_contract_events(verbose_blocks)

    return {
        "tip_height": tip_h,
        "window_requested": win,
        "blocks_scanned": scanned_headers,
        "non_empty_blocks": non_empty_cnt,
        "supply": supply,
        "events": events,
        "counts_by_type": counts_by_type,
        "raw": {
            "moneysupply": supply["moneysupply"],
            "getblockstats_960": stats_24h if isinstance(stats_24h, dict) else {},
            "events_count": len(events),
            "counts_by_type": counts_by_type,
        },
    }, ""
