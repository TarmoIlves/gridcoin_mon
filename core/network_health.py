"""Pure on-chain Network Client Version, Consensus & Orphan Monitor.

Built directly on real Gridcoin 5.4/5.5 RPCs:
- `versionreport <lookback>` — fast daemon-computed staker client adoption (100/200/500/1000 blocks)
- `getblockbynumber [h, False]` — bounded block `version` (Block v15/v16 hard-fork signaling) & spacing
- `getpeerinfo` — peer client `subver`, protocol distribution & Peer Height Consensus (ahead/behind drift)
- `getcheckpoint` — hardened sync checkpoint height, hash & timestamp
- `listtransactions ["", 100]` — local wallet orphan stake count & orphan rate (Gridcoin has no `getchaintips`)
"""

import re
import threading

from core import gridcoin_rpc
from core.config_manager import redact_secrets


BLOCK_WINDOW_CHOICES = (100, 200, 500, 1000)
_MAX_BLOCK_HEADER_SCAN = 200

_HEALTH_BLOCK_LOCK = threading.Lock()
_HEALTH_BLOCK_CACHE = {}
_MAX_HEALTH_CACHE = 400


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


def normalize_client_version(raw_ver):
    """Normalize `versionreport`, `claim.client_version` or peer `subver` into a clean version label."""
    s = str(raw_ver or "").strip().strip("/")
    if not s:
        return "Unknown"
    if ":" in s:
        s = s.split(":", 1)[1].strip()
    s = re.sub(r"\([^)]*\)$", "", s).strip()
    if s.startswith(("v", "V")) and len(s) > 1 and s[1].isdigit():
        s = s[1:]
    s = re.sub(r"-unk$", "", s, flags=re.IGNORECASE).strip()
    m = re.match(r"^(\d+\.\d+\.\d+(?:\.\d+)?(?:-(?:dev|rc\d*|alpha\d*|beta\d*))?)", s, flags=re.IGNORECASE)
    if m:
        return m.group(1)
    return s[:28] if s else "Unknown"


def _version_tuple_key(ver_str):
    """Canonical comparison key so `5.5.3` matches `5.5.3.0` when marking local client."""
    s = str(ver_str or "").strip().lower()
    m = re.match(r"^(\d+(?:\.\d+)*)(.*)$", s)
    if not m:
        return s
    parts = [int(x) for x in m.group(1).split(".")]
    while len(parts) > 3 and parts[-1] == 0:
        parts.pop()
    return ".".join(str(x) for x in parts) + m.group(2)


def _build_distribution(counter_map, total, local_key="", extra_meta=None):
    rows = []
    tot = max(0, int(total or 0))
    meta = extra_meta if isinstance(extra_meta, dict) else {}
    local_canon = _version_tuple_key(local_key) if local_key else ""
    for label, count in sorted(counter_map.items(), key=lambda kv: (-kv[1], str(kv[0]))):
        pct = round((float(count) / float(tot)) * 100.0, 1) if tot > 0 else 0.0
        row = {
            "label": str(label),
            "count": int(count),
            "pct": pct,
            "is_local": bool(local_canon and _version_tuple_key(label) == local_canon),
        }
        if label in meta:
            row.update(meta[label])
        rows.append(row)
    return rows


def parse_version_report(raw_report, local_norm=""):
    """Parse real Gridcoin `versionreport <lookback>` array into normalized sorted adoption rows."""
    if not isinstance(raw_report, list) or not raw_report:
        return [], 0
    counts = {}
    for item in raw_report:
        if not isinstance(item, dict):
            continue
        ver = normalize_client_version(item.get("version") or "")
        cnt = _safe_int(item.get("count"), 0)
        if cnt > 0:
            counts[ver] = counts.get(ver, 0) + cnt
    tot = sum(counts.values())
    if tot <= 0:
        return [], 0
    return _build_distribution(counts, tot, local_key=local_norm), tot


def analyze_network_health(
    blocks_raw,
    peers_raw=None,
    version_report_raw=None,
    checkpoint_raw=None,
    wallet_txs_raw=None,
    blockchain_info=None,
    local_subver="",
    window_requested=100,
):
    """Pure-function analyzer for client adoption, block-version signaling, peer consensus & orphans."""
    bci = blockchain_info if isinstance(blockchain_info, dict) else {}
    local_norm = normalize_client_version(local_subver) if str(local_subver or "").strip() else ""
    blocks = [b for b in (blocks_raw or []) if isinstance(b, dict)]
    blocks.sort(key=lambda b: _safe_int(b.get("height"), 0), reverse=True)

    tip_height = _safe_int(bci.get("blocks"), 0)
    if tip_height <= 0 and blocks:
        tip_height = _safe_int(blocks[0].get("height"), 0)

    # 1. Recent blocks: block.version signaling, fallback staker client versions, spacing & research %
    blk_ver_counts = {}
    fallback_staker_counts = {}
    staker_ver_meta = {}
    times = []
    research_blocks = 0
    superblocks_in_window = 0

    for b in blocks:
        h = _safe_int(b.get("height"), 0)
        t = _safe_int(b.get("time"), 0)
        if t > 0:
            times.append(t)
        bver = _safe_int(b.get("version"), 0)
        if bver > 0:
            blk_ver_counts[bver] = blk_ver_counts.get(bver, 0) + 1

        claim = b.get("claim") if isinstance(b.get("claim"), dict) else {}
        cver = normalize_client_version(claim.get("client_version") or b.get("client_version") or "")
        fallback_staker_counts[cver] = fallback_staker_counts.get(cver, 0) + 1
        prev_m = staker_ver_meta.get(cver)
        if prev_m is None or h > prev_m["latest_height"]:
            staker_ver_meta[cver] = {"latest_height": h}

        res_sub = _safe_float(claim.get("research_subsidy") if "research_subsidy" in claim else b.get("research_subsidy"), 0.0)
        if res_sub > 0:
            research_blocks += 1
        if bool(b.get("IsSuperBlock") or b.get("is_super_block") or b.get("is_superblock")):
            superblocks_in_window += 1

    blk_total = len(blocks)
    block_versions = []
    for bv in sorted(blk_ver_counts.keys(), reverse=True):
        cnt = blk_ver_counts[bv]
        pct = round((float(cnt) / float(blk_total)) * 100.0, 1) if blk_total > 0 else 0.0
        block_versions.append({
            "version": bv,
            "label": f"Block v{bv}",
            "count": cnt,
            "pct": pct,
        })

    highest_bv = block_versions[0]["version"] if block_versions else 0
    highest_bv_pct = block_versions[0]["pct"] if block_versions else 0.0
    if not block_versions:
        readiness_state = "unknown"
        readiness_label = "No block version data"
    elif len(block_versions) == 1:
        readiness_state = "consensus"
        readiness_label = f"Block v{highest_bv}: 100.0% (Full Consensus)"
    elif highest_bv_pct >= 90.0:
        readiness_state = "ready"
        readiness_label = f"Block v{highest_bv}: {highest_bv_pct:.1f}% (Threshold Reached)"
    elif highest_bv_pct >= 50.0:
        readiness_state = "rolling"
        readiness_label = f"Block v{highest_bv}: {highest_bv_pct:.1f}% (Majority Signaling)"
    else:
        readiness_state = "early"
        readiness_label = f"Block v{highest_bv}: {highest_bv_pct:.1f}% (Early Adoption)"

    # Prefer official Gridcoin `versionreport` RPC (supports 100..1000+ blocks instantaneously)
    vr_rows, vr_total = parse_version_report(version_report_raw, local_norm=local_norm)
    if vr_rows:
        staker_versions = vr_rows
        staker_source = "versionreport"
        staker_sample_size = vr_total
    else:
        staker_versions = _build_distribution(
            fallback_staker_counts, blk_total, local_key=local_norm, extra_meta=staker_ver_meta
        )
        staker_source = "block_headers"
        staker_sample_size = blk_total

    avg_block_sec = None
    if len(times) >= 2:
        span = max(times) - min(times)
        if span > 0:
            avg_block_sec = round(float(span) / float(len(times) - 1), 1)
    research_pct = round((float(research_blocks) / float(blk_total)) * 100.0, 1) if blk_total > 0 else 0.0

    # 2. Connected Peers: version adoption + Peer Height Consensus (conntime-aware so long-lived
    #    Gridcoin peers with static `startingheight` are not falsely flagged as "Behind").
    peers = [p for p in (peers_raw or []) if isinstance(p, dict)]
    peer_ver_counts = {}
    peer_proto_counts = {}
    peer_consensus = []
    inbound_cnt = 0
    outbound_cnt = 0
    synced_cnt = 0
    ahead_cnt = 0
    behind_cnt = 0
    max_ahead = 0
    ref_now = max(times) if times else 0

    for p in peers:
        sv = normalize_client_version(p.get("subver") or p.get("version") or "")
        peer_ver_counts[sv] = peer_ver_counts.get(sv, 0) + 1
        pv = str(_safe_int(p.get("version"), 0) or "-")
        peer_proto_counts[pv] = peer_proto_counts.get(pv, 0) + 1
        is_in = bool(p.get("inbound"))
        if is_in:
            inbound_cnt += 1
        else:
            outbound_cnt += 1

        has_live_synced = p.get("synced_blocks") is not None and _safe_int(p.get("synced_blocks"), -1) > 0
        ph = _safe_int(p.get("synced_blocks") if has_live_synced else p.get("startingheight"), 0)
        delta_h = (ph - tip_height) if (tip_height > 0 and ph > 0) else None

        # When only `startingheight` is available, adjust for connection age (~90s/block) so
        # healthy long-lived peers aren't falsely marked as Behind.
        conntime = _safe_int(p.get("conntime"), 0)
        conn_age_blks = 0
        if (not has_live_synced) and conntime > 0 and ref_now > conntime:
            conn_age_blks = int((ref_now - conntime) / 90.0)

        if delta_h is None:
            p_status, p_sev = "Unknown", "muted"
        elif delta_h > 5:
            p_status, p_sev = "Ahead", "err"
            ahead_cnt += 1
            if delta_h > max_ahead:
                max_ahead = delta_h
        elif has_live_synced and delta_h < -20:
            p_status, p_sev = "Syncing", "warn"
            behind_cnt += 1
        elif (not has_live_synced) and (delta_h + conn_age_blks) < -60:
            p_status, p_sev = "Syncing", "warn"
            behind_cnt += 1
        else:
            p_status, p_sev = "Synced" if has_live_synced or delta_h >= -20 else "Connected", "ok"
            synced_cnt += 1

        ping_s = _safe_float(p.get("pingtime"), -1.0)
        peer_consensus.append({
            "addr": str(p.get("addr") or "-"),
            "direction": "In" if is_in else "Out",
            "version": sv,
            "protocol": pv,
            "height": ph,
            "delta_blocks": delta_h,
            "banscore": _safe_int(p.get("banscore"), 0),
            "ping_ms": round(ping_s * 1000.0, 0) if ping_s >= 0 else None,
            "status": p_status,
            "severity": p_sev,
        })

    # Show ahead/drifting peers first so potential splits stand out immediately
    sev_rank = {"err": 0, "warn": 1, "ok": 2, "muted": 3}
    peer_consensus.sort(key=lambda r: (sev_rank.get(r["severity"], 9), -(abs(r["delta_blocks"] or 0)), r["addr"]))

    peer_versions = _build_distribution(peer_ver_counts, len(peers), local_key=local_norm)
    peer_protocols = _build_distribution(peer_proto_counts, len(peers))

    # 3. Hardened Sync Checkpoint (`getcheckpoint`)
    cp = checkpoint_raw if isinstance(checkpoint_raw, dict) else {}
    cp_h = _safe_int(cp.get("height"), 0)
    cp_hash = str(cp.get("synccheckpoint") or cp.get("hash") or "").strip()
    checkpoint = {
        "available": bool(cp_h > 0 or cp_hash),
        "height": cp_h,
        "hash": cp_hash,
        "hash_short": (cp_hash[:12] + "…" + cp_hash[-8:]) if len(cp_hash) > 22 else cp_hash,
        "timestamp": str(cp.get("timestamp") or "-").strip(),
        "blocks_above": max(0, tip_height - cp_h) if (tip_height > 0 and cp_h > 0) else None,
    }

    # 4. Recent Wallet Orphan / Conflicted Stakes (`listtransactions`)
    orphan_stakes = []
    confirmed_stakes = 0
    for tx in (wallet_txs_raw or []):
        if not isinstance(tx, dict):
            continue
        cat = str(tx.get("category") or "").strip().lower()
        confs = _safe_int(tx.get("confirmations"), 0)
        is_gen = cat in ("generate", "immature", "stake", "stake-mined", "por", "research")
        is_orphan = cat == "orphan" or (confs < 0 and (is_gen or bool(tx.get("generated"))))
        if is_orphan:
            txid = str(tx.get("txid") or "").strip()
            ts = _safe_int(tx.get("time") or tx.get("timereceived"), 0)
            orphan_stakes.append({
                "txid": txid,
                "txid_short": (txid[:10] + "…" + txid[-6:]) if len(txid) > 18 else txid,
                "time": ts,
                "time_str": gridcoin_rpc.fmt_timestamp(ts) if ts > 0 else "-",
                "amount": round(_safe_float(tx.get("amount"), 0.0), 4),
                "confirmations": confs,
                "category": cat or "orphan",
            })
        elif is_gen:
            confirmed_stakes += 1
    orphan_stakes.sort(key=lambda r: -r["time"])
    total_stakes_seen = confirmed_stakes + len(orphan_stakes)
    orphan_rate_pct = (
        round((float(len(orphan_stakes)) / float(total_stakes_seen)) * 100.0, 1)
        if total_stakes_seen > 0
        else 0.0
    )

    # 5. Honest Consensus Health Assessment (only warn on peers AHEAD of us, not inbound peers syncing from us)
    if len(peers) == 0:
        consensus_health = "Isolated (0 Peers)"
        consensus_severity = "err"
    elif ahead_cnt >= 2 or max_ahead >= 15:
        consensus_health = f"Behind / Split (+{max_ahead} blks)"
        consensus_severity = "err"
    elif ahead_cnt == 1:
        consensus_health = f"Watch (1 peer +{max_ahead} ahead)"
        consensus_severity = "warn"
    else:
        consensus_health = "In Sync"
        consensus_severity = "ok"

    warnings_txt = str(bci.get("warnings") or "").strip()
    if warnings_txt:
        overall_status = "Daemon Warning"
        overall_severity = "err"
    elif consensus_severity == "err":
        overall_status = consensus_health
        overall_severity = "err"
    elif len(block_versions) > 1:
        overall_status = "Upgrade Signaling"
        overall_severity = "warn" if highest_bv_pct < 90.0 else "ok"
    elif consensus_severity == "warn":
        overall_status = consensus_health
        overall_severity = "warn"
    else:
        overall_status = "Healthy Consensus"
        overall_severity = "ok"

    return {
        "tip_height": tip_height,
        "chain": str(bci.get("chain") or ""),
        "warnings": warnings_txt,
        "local_version": local_norm or "-",
        "local_subver": str(local_subver or "").strip(),
        "window_requested": int(window_requested or 100),
        "blocks_scanned": blk_total,
        "height_from": _safe_int(blocks[-1].get("height"), 0) if blocks else 0,
        "height_to": _safe_int(blocks[0].get("height"), 0) if blocks else 0,
        "avg_block_sec": avg_block_sec,
        "research_blocks": research_blocks,
        "research_pct": research_pct,
        "superblocks_in_window": superblocks_in_window,
        "block_versions": block_versions,
        "highest_block_version": highest_bv,
        "highest_block_version_pct": highest_bv_pct,
        "readiness_state": readiness_state,
        "readiness_label": readiness_label,
        "staker_versions": staker_versions,
        "staker_source": staker_source,
        "staker_sample_size": staker_sample_size,
        "peers_total": len(peers),
        "peers_inbound": inbound_cnt,
        "peers_outbound": outbound_cnt,
        "peers_synced": synced_cnt,
        "peers_ahead": ahead_cnt,
        "peers_behind": behind_cnt,
        "max_ahead": max_ahead,
        "peer_versions": peer_versions,
        "peer_protocols": peer_protocols,
        "peer_consensus": peer_consensus,
        "checkpoint": checkpoint,
        "wallet_orphan_stakes": orphan_stakes,
        "wallet_orphan_count": len(orphan_stakes),
        "wallet_confirmed_stakes": confirmed_stakes,
        "wallet_orphan_rate_pct": orphan_rate_pct,
        "consensus_health": consensus_health,
        "consensus_severity": consensus_severity,
        "overall_status": overall_status,
        "overall_severity": overall_severity,
        "raw": {
            "blockchain_info": bci,
            "versionreport": version_report_raw if isinstance(version_report_raw, list) else [],
            "checkpoint": cp,
            "peers_total": len(peers),
            "blocks_header_scanned": blk_total,
            "wallet_orphan_count": len(orphan_stakes),
        },
    }


def _fetch_blocks_window(node_cfg, tip_height, count, timeout=16.0):
    """Fetch last `count` lightweight block headers/claims via `getblockbynumber [h, False]` with caching."""
    tip = int(tip_height or 0)
    if tip <= 0:
        return []
    n = max(10, min(_MAX_BLOCK_HEADER_SCAN, int(count or 100)))
    start_h = max(1, tip - n + 1)
    heights = list(range(tip, start_h - 1, -1))
    nkey = gridcoin_rpc._node_cache_key(node_cfg)

    with _HEALTH_BLOCK_LOCK:
        cache = _HEALTH_BLOCK_CACHE.setdefault(nkey, {})
        missing = [h for h in heights if (h not in cache) or (tip - h < 2)]

    chunk_size = 50
    for off in range(0, len(missing), chunk_size):
        chunk = missing[off : off + chunk_size]
        calls = [("getblockbynumber", [int(h), False]) for h in chunk]
        try:
            res = gridcoin_rpc.rpc_batch(node_cfg, calls, timeout=timeout)
        except Exception:
            break
        with _HEALTH_BLOCK_LOCK:
            cache = _HEALTH_BLOCK_CACHE.setdefault(nkey, {})
            for idx, h in enumerate(chunk):
                blk, err = res.get(idx, (None, "missing"))
                if isinstance(blk, dict) and not err:
                    compact = {
                        "height": blk.get("height", h),
                        "hash": blk.get("hash", ""),
                        "time": blk.get("time", 0),
                        "version": blk.get("version", 0),
                        "IsSuperBlock": blk.get("IsSuperBlock") or blk.get("is_super_block"),
                        "claim": blk.get("claim") if isinstance(blk.get("claim"), dict) else {},
                    }
                    cache[h] = compact
            if len(cache) > _MAX_HEALTH_CACHE:
                keep_min = tip - _MAX_HEALTH_CACHE
                for old_h in list(cache.keys()):
                    if old_h < keep_min:
                        cache.pop(old_h, None)

    with _HEALTH_BLOCK_LOCK:
        cache = _HEALTH_BLOCK_CACHE.get(nkey, {})
        return [dict(cache[h]) for h in heights if h in cache]


def fetch_network_health(node_cfg, window=100, timeout=16.0):
    """Fetch live client adoption (`versionreport`), block version signaling, peer consensus & checkpoint."""
    win = int(window or 100)
    if win not in BLOCK_WINDOW_CHOICES:
        win = max(50, min(1000, win))

    calls = [
        ("getblockchaininfo", []),
        ("getnetworkinfo", []),
        ("getpeerinfo", []),
        ("versionreport", [win]),
        ("getcheckpoint", []),
        ("listtransactions", ["*", 100, 0]),
    ]
    try:
        res = gridcoin_rpc.rpc_batch(node_cfg, calls, timeout=timeout)
    except Exception as exc:
        return None, redact_secrets(str(exc))

    bci, err_bci = res.get(0, (None, None))
    ni, _ = res.get(1, (None, None))
    peers, err_p = res.get(2, (None, None))
    vrep, _ = res.get(3, (None, None))
    cp, _ = res.get(4, (None, None))
    wtxs, _ = res.get(5, (None, None))

    if err_bci and err_p:
        return None, redact_secrets(str(err_bci))

    bci_d = bci if isinstance(bci, dict) else {}
    tip_h = _safe_int(bci_d.get("blocks"), 0)
    if tip_h <= 0:
        try:
            bc = gridcoin_rpc.rpc_call(node_cfg, "getblockcount", [], timeout=timeout)
            tip_h = _safe_int(bc, 0)
            bci_d["blocks"] = tip_h
        except Exception:
            pass

    header_scan_n = min(win, _MAX_BLOCK_HEADER_SCAN)
    blocks = _fetch_blocks_window(node_cfg, tip_h, header_scan_n, timeout=timeout) if tip_h > 0 else []
    local_sv = str((ni or {}).get("subversion") or "").strip() if isinstance(ni, dict) else ""

    data = analyze_network_health(
        blocks_raw=blocks,
        peers_raw=peers if isinstance(peers, list) else [],
        version_report_raw=vrep if isinstance(vrep, list) else [],
        checkpoint_raw=cp if isinstance(cp, dict) else {},
        wallet_txs_raw=wtxs if isinstance(wtxs, list) else [],
        blockchain_info=bci_d,
        local_subver=local_sv,
        window_requested=win,
    )
    return data, ""
