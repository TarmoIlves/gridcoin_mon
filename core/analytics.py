"""On-chain Statistics & Analytics engine (zero local database, zero pip deps).

All historical data is fetched directly from the connected `gridcoinresearchd`
blockchain & wallet RPCs (explorer-style) with lightweight in-memory session
caching for immutable confirmed blocks:
  1. Earnings (PoS vs Research) & Cumulative GRC: `listtransactions` enriched via
     confirmed stake `getblock` (`claim.block_subsidy` vs `claim.research_subsidy`)
     plus `magnitude` RPC projections (Expected Daily/14d Research, Lifetime Paid).
  2. Staking Frequency: actual avg/median/min/max stake intervals vs daemon
     `getstakinginfo` `expectedtime`.
  3. UTXO & Staking Health: `listunspent` Mature (>16h) vs Immature histogram,
     active staking %, cooldown %, next-mature ETA, dust & concentration health.
  4. On-Chain Trends (no local DB required):
     - User CPID Magnitude & Active Beacons across historical `superblocks`
     - Network Difficulty & Magnitude Unit sampled directly via `getblockbynumber`
  5. BOINC Project Breakdown (`explainmagnitude` * `Magnitude Unit`) +
     in-memory Live Network Traffic (`getnettotals`).
"""

import datetime
import re
import statistics
import threading
import time

from core import coin_control, gridcoin_rpc
from core.config_manager import redact_secrets

_TRAFFIC_LOCK = threading.Lock()
_TRAFFIC_HISTORY = {}  # node_key -> list of {ts, recv, sent, rx_kbs, tx_kbs}
_MAX_TRAFFIC_SAMPLES = 40

# In-memory caches for immutable confirmed on-chain blocks (cleared on process exit)
_CHAIN_CACHE_LOCK = threading.Lock()
_STAKE_BLOCK_CACHE = {}   # (node_key, blockhash) -> {pos, por, mint, mag, mag_unit, diff, time}
_HEIGHT_SAMPLE_CACHE = {}  # (node_key, height) -> {height, time, difficulty, magnitude_unit}
_MAX_STAKE_CACHE = 800
_MAX_HEIGHT_CACHE = 400

BLOCKS_PER_DAY = 960  # Gridcoin target ~90s block spacing (86400 / 90)
MATURE_CONFS = 640    # 16h staking cooldown = 640 blocks
BLOCK_TIME_SEC = 90

TIMEFRAME_DAYS = {
    "7d": 7,
    "30d": 30,
    "90d": 90,
    "all": None,
}

_HEX_CPID_RE = re.compile(r"^[0-9a-fA-F]{32}$")


def node_metrics_key(node_cfg, chain="main"):
    host = str((node_cfg or {}).get("host") or "127.0.0.1").strip().lower()
    port = int((node_cfg or {}).get("rpc_port") or 15715)
    ch = str(chain or (node_cfg or {}).get("network") or "main").strip().lower()
    return f"{host}:{port}:{ch}"


def _is_valid_cpid(val):
    s = str(val or "").strip()
    return bool(_HEX_CPID_RE.match(s))


def _safe_float(val, default=0.0):
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _parse_date_to_ts(date_str):
    """Parse Gridcoin TimestampToHRDate strings into UTC unix timestamp (or 0)."""
    s = str(date_str or "").strip()
    if not s:
        return 0
    cleaned = s.replace("T", " ").replace("Z", "").split(".")[0].strip()
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%m-%d-%Y %H:%M:%S",
        "%Y/%m/%d %H:%M:%S",
        "%m/%d/%Y %H:%M:%S",
        "%Y-%m-%d",
        "%m-%d-%Y",
    ):
        try:
            dt = datetime.datetime.strptime(cleaned, fmt).replace(tzinfo=datetime.timezone.utc)
            return int(dt.timestamp())
        except ValueError:
            continue
    return 0


def _short_date_label(ts, fallback=""):
    if ts and ts > 0:
        return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%m-%d")
    s = str(fallback or "").strip()
    if len(s) >= 10:
        # Handle YYYY-MM-DD or MM-DD-YYYY
        if s[4] in ("-", "/") and s[7] in ("-", "/"):
            return s[5:10]
        if s[2] in ("-", "/") and s[5] in ("-", "/"):
            return s[:5]
    return s[:10] if s else "-"


def _full_date_label(ts, fallback=""):
    if ts and ts > 0:
        return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")
    return str(fallback or "-")[:16]


def _batched_rpc(node_cfg, calls, chunk_size=36, timeout=12.0):
    """Execute a potentially long list of RPC calls in bounded JSON-RPC batches."""
    merged = {}
    if not calls:
        return merged
    for start in range(0, len(calls), chunk_size):
        chunk = calls[start:start + chunk_size]
        res = gridcoin_rpc.rpc_batch(node_cfg, chunk, timeout=timeout)
        for local_idx, val in res.items():
            merged[start + local_idx] = val
    return merged


# ---------------------------------------------------------------------------
# 1. Earnings & Cumulative GRC Series (PoS vs Research enriched from on-chain blocks)
# ---------------------------------------------------------------------------

def build_earnings_series(txs, days=30, block_rewards=None, now_ts=None):
    """Aggregate confirmed PoS block rewards (CBR) & Research/MRC earnings into daily or weekly buckets."""
    now = int(now_ts if now_ts is not None else time.time())
    cutoff = (now - int(days) * 86400) if days else 0
    blk_map = block_rewards if isinstance(block_rewards, dict) else {}

    filtered = []
    for tx in (txs or []):
        if not isinstance(tx, dict):
            continue
        ts = int(tx.get("time") or 0)
        if ts <= 0 or (cutoff and ts < cutoff):
            continue
        kind = str(tx.get("type") or "")
        cat = str(tx.get("category") or "").lower()
        conf = int(tx.get("confirmations") or 0)
        if kind == "Orphan" or cat == "orphan" or conf < 0:
            continue
        if kind == "Immature" or "immature" in cat:
            continue
        amt = _safe_float(tx.get("amount"), 0.0)
        if amt <= 0:
            continue

        is_stake = kind == "Staked" or cat == "generate" or "stake" in cat
        raw = tx.get("raw") if isinstance(tx.get("raw"), dict) else {}
        is_mrc = "mrc" in str(raw.get("comment") or tx.get("label") or "").lower()
        if not (is_stake or is_mrc):
            continue

        bhash = str(tx.get("blockhash") or raw.get("blockhash") or "").strip()
        pos_part = 0.0
        por_part = 0.0

        if is_stake and bhash and bhash in blk_map:
            bi = blk_map[bhash]
            blk_por = max(0.0, _safe_float(bi.get("por"), 0.0))
            blk_pos = max(0.0, _safe_float(bi.get("pos"), 0.0))
            if blk_por > 0.0 or blk_pos > 0.0:
                por_part = min(amt, blk_por)
                pos_part = max(0.0, amt - por_part)
            else:
                pos_part = amt
        else:
            por_explicit = 0.0
            for rk in ("research_subsidy", "research_reward", "por_reward"):
                if raw.get(rk) is not None:
                    por_explicit = max(0.0, _safe_float(raw.get(rk), 0.0))
                    break
            if is_mrc and por_explicit <= 0.0:
                por_explicit = amt
            por_part = min(amt, por_explicit)
            pos_part = max(0.0, amt - por_part)

        filtered.append((ts, amt, pos_part, por_part, is_stake))

    if not filtered:
        return {
            "granularity": "day",
            "labels": [],
            "full_dates": [],
            "stake_vals": [],
            "por_vals": [],
            "total_vals": [],
            "cumulative_vals": [],
            "stake_counts": [],
            "total_pos_grc": 0.0,
            "total_por_grc": 0.0,
            "total_grc": 0.0,
            "total_stakes": 0,
            "avg_per_day": 0.0,
        }

    min_ts = min(t[0] for t in filtered)
    span_days = max(1, int((now - min_ts) // 86400) + 1)
    eff_days = int(days) if days else span_days
    use_weekly = eff_days > 95

    bucket_keys = []
    if use_weekly:
        start_dt = datetime.datetime.fromtimestamp(min_ts, tz=datetime.timezone.utc).date()
        end_dt = datetime.datetime.fromtimestamp(now, tz=datetime.timezone.utc).date()
        cur = start_dt - datetime.timedelta(days=start_dt.weekday())
        while cur <= end_dt:
            bucket_keys.append(cur.strftime("%Y-%m-%d"))
            cur += datetime.timedelta(days=7)
    else:
        start_ts = cutoff if cutoff else min_ts
        start_dt = datetime.datetime.fromtimestamp(start_ts, tz=datetime.timezone.utc).date()
        end_dt = datetime.datetime.fromtimestamp(now, tz=datetime.timezone.utc).date()
        if (end_dt - start_dt).days > 120:
            start_dt = end_dt - datetime.timedelta(days=90)
        cur = start_dt
        while cur <= end_dt:
            bucket_keys.append(cur.strftime("%Y-%m-%d"))
            cur += datetime.timedelta(days=1)

    agg = {k: {"stake": 0.0, "por": 0.0, "total": 0.0, "cnt": 0} for k in bucket_keys}
    for ts, amt, pos_part, por_part, is_stake in filtered:
        d = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).date()
        if use_weekly:
            d = d - datetime.timedelta(days=d.weekday())
        k = d.strftime("%Y-%m-%d")
        if k not in agg:
            continue
        agg[k]["total"] += amt
        agg[k]["stake"] += pos_part
        agg[k]["por"] += por_part
        if is_stake:
            agg[k]["cnt"] += 1

    labels = [k[5:] for k in bucket_keys]
    stake_vals = [round(agg[k]["stake"], 4) for k in bucket_keys]
    por_vals = [round(agg[k]["por"], 4) for k in bucket_keys]
    total_vals = [round(agg[k]["total"], 4) for k in bucket_keys]
    stake_counts = [agg[k]["cnt"] for k in bucket_keys]

    cum = []
    running = 0.0
    for v in total_vals:
        running = round(running + v, 4)
        cum.append(running)

    total_pos = round(sum(stake_vals), 4)
    total_por = round(sum(por_vals), 4)
    total_grc = round(sum(total_vals), 4)
    total_stakes = sum(stake_counts)
    avg_day = round(total_grc / max(1, eff_days), 4)

    return {
        "granularity": "week" if use_weekly else "day",
        "labels": labels,
        "full_dates": bucket_keys,
        "stake_vals": stake_vals,
        "por_vals": por_vals,
        "total_vals": total_vals,
        "cumulative_vals": cum,
        "stake_counts": stake_counts,
        "total_pos_grc": total_pos,
        "total_por_grc": total_por,
        "total_grc": total_grc,
        "total_stakes": total_stakes,
        "avg_per_day": avg_day,
    }


# ---------------------------------------------------------------------------
# 2. Staking Frequency Analytics
# ---------------------------------------------------------------------------

def build_stake_frequency(txs, days=30, expected_time_sec=None, block_rewards=None, now_ts=None):
    """Compute stake intervals (avg/median/min/max) vs daemon expected time-to-stake."""
    now = int(now_ts if now_ts is not None else time.time())
    cutoff = (now - int(days) * 86400) if days else 0

    stake_times = []
    for tx in (txs or []):
        if not isinstance(tx, dict):
            continue
        ts = int(tx.get("time") or 0)
        if ts <= 0 or (cutoff and ts < cutoff):
            continue
        kind = str(tx.get("type") or "")
        cat = str(tx.get("category") or "").lower()
        conf = int(tx.get("confirmations") or 0)
        if kind == "Orphan" or cat == "orphan" or conf < 0:
            continue
        if kind == "Staked" or cat == "generate" or "stake" in cat:
            stake_times.append(ts)

    stake_times.sort()
    gaps = [stake_times[i] - stake_times[i - 1] for i in range(1, len(stake_times)) if stake_times[i] > stake_times[i - 1]]
    avg_gap = float(sum(gaps)) / len(gaps) if gaps else None
    med_gap = float(statistics.median(gaps)) if gaps else None
    min_gap = float(min(gaps)) if gaps else None
    max_gap = float(max(gaps)) if gaps else None
    exp_sec = float(expected_time_sec) if isinstance(expected_time_sec, (int, float)) and expected_time_sec > 0 else None

    series = build_earnings_series(txs, days=days, block_rewards=block_rewards, now_ts=now)
    return {
        "granularity": series["granularity"],
        "labels": series["labels"],
        "counts": series["stake_counts"],
        "total_stakes": len(stake_times),
        "avg_interval_sec": avg_gap,
        "median_interval_sec": med_gap,
        "min_interval_sec": min_gap,
        "max_interval_sec": max_gap,
        "expected_time_sec": exp_sec,
        "avg_interval_str": gridcoin_rpc.fmt_duration(avg_gap) if avg_gap else "N/A",
        "median_interval_str": gridcoin_rpc.fmt_duration(med_gap) if med_gap else "N/A",
        "min_interval_str": gridcoin_rpc.fmt_duration(min_gap) if min_gap else "N/A",
        "max_interval_str": gridcoin_rpc.fmt_duration(max_gap) if max_gap else "N/A",
        "expected_time_str": gridcoin_rpc.fmt_duration(exp_sec) if exp_sec else "N/A",
    }


# ---------------------------------------------------------------------------
# 3. UTXO Size Distribution Histogram & Practical Staking Health
# ---------------------------------------------------------------------------

def build_utxo_histogram(utxos, staking_info=None):
    """Build 5-bucket mature vs immature UTXO histogram + staking health insights."""
    ul = list(utxos or [])
    summary = coin_control.summarize_utxos(ul)
    buckets = []
    for b in summary["buckets"]:
        lo = b["min"]
        hi = b["max"]
        mat_c = 0
        mat_g = 0.0
        imm_c = 0
        imm_g = 0.0
        for u in ul:
            amt = _safe_float(u.get("amount"), 0.0)
            if amt >= lo and (hi is None or amt < hi):
                if u.get("mature"):
                    mat_c += 1
                    mat_g += amt
                else:
                    imm_c += 1
                    imm_g += amt
        buckets.append({
            "label": b["label"],
            "mature_count": mat_c,
            "mature_grc": round(mat_g, 4),
            "immature_count": imm_c,
            "immature_grc": round(imm_g, 4),
            "total_count": mat_c + imm_c,
            "total_grc": round(mat_g + imm_g, 4),
        })

    tot_grc = float(summary.get("total_grc") or 0.0)
    mat_grc = float(summary.get("mature_grc") or 0.0)
    imm_grc = float(summary.get("immature_grc") or 0.0)
    mature_pct = round((mat_grc / tot_grc) * 100.0, 1) if tot_grc > 0 else 0.0
    immature_pct = round((imm_grc / tot_grc) * 100.0, 1) if tot_grc > 0 else 0.0
    avg_utxo = round(tot_grc / len(ul), 2) if ul else 0.0
    dust_count = sum(1 for u in ul if _safe_float(u.get("amount"), 0.0) < 10.0)
    largest_grc = max((_safe_float(u.get("amount"), 0.0) for u in ul), default=0.0)
    largest_pct = round((largest_grc / tot_grc) * 100.0, 1) if tot_grc > 0 else 0.0

    # Closest immature UTXO to reaching 640 confirmations (16h cooldown)
    immature_confs = [
        int(u.get("confirmations") or 0)
        for u in ul
        if not u.get("mature")
    ]
    next_mature_sec = None
    if immature_confs:
        best_conf = max(immature_confs)
        rem_blocks = max(1, MATURE_CONFS - best_conf)
        next_mature_sec = rem_blocks * BLOCK_TIME_SEC

    if not ul:
        health_note = "No UTXOs"
    elif mature_pct < 25.0 and immature_confs:
        health_note = "Mostly in 16h cooldown"
    elif dust_count >= 15 and dust_count >= len(ul) // 2:
        health_note = f"Many dust UTXOs ({dust_count} <10) — consider consolidating"
    elif len(ul) >= 1 and largest_pct >= 85.0 and tot_grc >= 5000.0:
        health_note = f"Concentrated ({largest_pct:.0f}% in 1 UTXO)"
    else:
        health_note = "Healthy distribution"

    health = {
        "mature_pct": mature_pct,
        "immature_pct": immature_pct,
        "avg_utxo_grc": avg_utxo,
        "dust_count": dust_count,
        "largest_grc": round(largest_grc, 4),
        "largest_pct": largest_pct,
        "next_mature_sec": next_mature_sec,
        "next_mature_str": gridcoin_rpc.fmt_duration(next_mature_sec) if next_mature_sec else "All mature",
        "health_note": health_note,
    }
    return {
        "summary": summary,
        "buckets": buckets,
        "health": health,
    }


# ---------------------------------------------------------------------------
# 4. On-Chain Historical Trends (`superblocks` + sampled `getblockbynumber`)
# ---------------------------------------------------------------------------

def _make_series(labels, full_dates, values):
    vals = [float(v) for v in values]
    if not vals:
        return {
            "count": 0,
            "labels": [],
            "full_dates": [],
            "values": [],
            "min": 0.0,
            "max": 0.0,
            "avg": 0.0,
            "latest": 0.0,
        }
    return {
        "count": len(vals),
        "labels": list(labels),
        "full_dates": list(full_dates),
        "values": vals,
        "min": min(vals),
        "max": max(vals),
        "avg": sum(vals) / len(vals),
        "latest": vals[-1],
    }


def build_chain_trends(superblocks_raw, block_samples, days=30, now_ts=None):
    """Build 4 on-chain trend series directly from daemon superblocks & sampled blocks.

    Zero local database required — works immediately on first launch.
    """
    now = int(now_ts if now_ts is not None else time.time())
    cutoff = (now - int(days) * 86400) if days else 0

    # `superblocks` RPC returns newest-first; sort ascending by block height
    sb_rows = []
    for item in (superblocks_raw or []):
        if not isinstance(item, dict):
            continue
        h = int(_safe_float(item.get("height"), 0))
        dstr = str(item.get("date") or "")
        ts = _parse_date_to_ts(dstr)
        if cutoff and ts > 0 and ts < cutoff:
            continue
        sb_rows.append((h, ts, dstr, item))
    sb_rows.sort(key=lambda r: r[0])

    # Fallback: if date parsing didn't match or cutoff filtered too aggressively, slice by lookback count
    if not sb_rows and isinstance(superblocks_raw, list) and superblocks_raw:
        limit = int(days) if days else len(superblocks_raw)
        tmp = []
        for item in superblocks_raw[:max(2, limit)]:
            if isinstance(item, dict):
                h = int(_safe_float(item.get("height"), 0))
                dstr = str(item.get("date") or "")
                tmp.append((h, _parse_date_to_ts(dstr), dstr, item))
        tmp.sort(key=lambda r: r[0])
        sb_rows = tmp

    sb_labels = []
    sb_full = []
    cpid_mags = []
    has_cpid_mag = False
    beacons = []
    net_mags = []
    for h, ts, dstr, item in sb_rows:
        lbl = _short_date_label(ts, dstr) if (ts or dstr) else f"#{h}"
        flbl = _full_date_label(ts, dstr) + (f" (blk {h:,})" if h else "")
        sb_labels.append(lbl)
        sb_full.append(flbl)
        if item.get("magnitude") is not None:
            has_cpid_mag = True
            cpid_mags.append(round(_safe_float(item.get("magnitude"), 0.0), 4))
        else:
            cpid_mags.append(0.0)
        beacons.append(int(_safe_float(item.get("active_beacons"), 0)))
        net_mags.append(round(_safe_float(item.get("total_magnitude"), 0.0), 2))

    # Block samples (from `getblockbynumber`) sorted ascending by height
    blk_rows = []
    for b in (block_samples or []):
        if not isinstance(b, dict):
            continue
        h = int(_safe_float(b.get("height"), 0))
        ts = int(_safe_float(b.get("time"), 0))
        if cutoff and ts > 0 and ts < cutoff - 86400:
            continue
        blk_rows.append((h, ts, b))
    blk_rows.sort(key=lambda r: r[0])

    b_labels = []
    b_full = []
    diffs = []
    mag_units = []
    for h, ts, b in blk_rows:
        b_labels.append(_short_date_label(ts) if ts else f"#{h}")
        b_full.append(_full_date_label(ts) + (f" (blk {h:,})" if h else ""))
        diffs.append(round(_safe_float(b.get("difficulty"), 0.0), 6))
        mag_units.append(round(_safe_float(b.get("magnitude_unit"), 0.0), 6))

    return {
        "cpid_magnitude": _make_series(sb_labels, sb_full, cpid_mags) if has_cpid_mag else _make_series([], [], []),
        "difficulty": _make_series(b_labels, b_full, diffs),
        "magnitude_unit": _make_series(b_labels, b_full, mag_units),
        "active_beacons": _make_series(sb_labels, sb_full, beacons),
        "total_magnitude": _make_series(sb_labels, sb_full, net_mags),
        "has_cpid_magnitude": has_cpid_mag,
    }


# ---------------------------------------------------------------------------
# 5. BOINC Project Breakdown (`explainmagnitude` * `Magnitude Unit`)
# ---------------------------------------------------------------------------

def build_project_breakdown(explain_mag, magnitude_unit=0.0):
    """Rank active BOINC projects by Magnitude, share %, and estimated GRC/day & GRC/month."""
    mu = max(0.0, _safe_float(magnitude_unit, 0.0))
    rows = []
    for item in (explain_mag if isinstance(explain_mag, list) else []):
        if not isinstance(item, dict):
            continue
        name = str(item.get("project") or "").strip()
        if not name or name.lower() == "total":
            continue
        mag = max(0.0, _safe_float(item.get("magnitude"), 0.0))
        rac = max(0.0, _safe_float(item.get("rac"), 0.0))
        if mag <= 0.0 and rac <= 0.0:
            continue
        rows.append({
            "project": name,
            "rac": round(rac, 2),
            "magnitude": round(mag, 4),
            "est_daily_grc": round(mag * mu, 4),
            "est_monthly_grc": round(mag * mu * 30.0, 2),
        })

    rows.sort(key=lambda r: (-r["magnitude"], -r["rac"], r["project"].lower()))
    total_mag = round(sum(r["magnitude"] for r in rows), 4)
    total_rac = round(sum(r["rac"] for r in rows), 2)
    for r in rows:
        r["share_pct"] = round((r["magnitude"] / total_mag) * 100.0, 1) if total_mag > 0 else 0.0

    return {
        "projects": rows,
        "total_magnitude": total_mag,
        "total_rac": total_rac,
        "magnitude_unit": round(mu, 6),
        "total_daily_grc": round(total_mag * mu, 4),
        "total_monthly_grc": round(total_mag * mu * 30.0, 2),
    }


# ---------------------------------------------------------------------------
# 6. Live Network Traffic Throughput (`getnettotals`, in-memory)
# ---------------------------------------------------------------------------

def record_traffic_sample(node_key, bytes_recv, bytes_sent, now_ts=None):
    """Record a `getnettotals` sample in memory and return the rolling sample list."""
    ts = float(now_ts if now_ts is not None else time.time())
    rx = max(0, int(bytes_recv or 0))
    tx = max(0, int(bytes_sent or 0))
    with _TRAFFIC_LOCK:
        hist = _TRAFFIC_HISTORY.setdefault(node_key, [])
        rx_kbs = 0.0
        tx_kbs = 0.0
        if hist:
            prev = hist[-1]
            dt = ts - prev["ts"]
            if dt >= 0.5:
                rx_kbs = max(0.0, (rx - prev["recv"]) / dt / 1024.0)
                tx_kbs = max(0.0, (tx - prev["sent"]) / dt / 1024.0)
            else:
                return list(hist)
        hist.append({
            "ts": ts,
            "time_lbl": datetime.datetime.fromtimestamp(ts).strftime("%H:%M:%S"),
            "recv": rx,
            "sent": tx,
            "rx_kbs": round(rx_kbs, 2),
            "tx_kbs": round(tx_kbs, 2),
        })
        if len(hist) > _MAX_TRAFFIC_SAMPLES:
            del hist[:-_MAX_TRAFFIC_SAMPLES]
        return list(hist)


# ---------------------------------------------------------------------------
# Combined On-Chain RPC Bundle Fetcher & TUI Unicode Chart Renderers
# ---------------------------------------------------------------------------

def _plan_sample_heights(best_height, days=30, sample_count=26):
    """Choose evenly spaced block heights across the requested timeframe."""
    bh = int(best_height or 0)
    if bh <= 10:
        return []
    eff_days = int(days) if days else 180
    span_blocks = min(bh - 1, max(BLOCKS_PER_DAY, eff_days * BLOCKS_PER_DAY))
    start_h = max(1, bh - span_blocks)
    n = max(4, min(int(sample_count), 32))
    step = max(1, (bh - start_h) // max(1, n - 1))
    heights = []
    h = start_h
    while h < bh and len(heights) < n - 1:
        heights.append(h)
        h += step
    if not heights or heights[-1] != bh:
        heights.append(bh)
    return heights


def fetch_analytics_bundle(node_cfg, days=30, tx_limit=2000, timeout=12.0):
    """Fetch complete on-chain analytics directly from `gridcoinresearchd` (no local DB)."""
    # Stage 1: Wallet, staking, mining, projects & magnitude report in a single batch
    calls1 = [
        ("listtransactions", ["*", int(tx_limit), 0, True]),
        ("listunspent", [0, 9999999]),
        ("getnettotals", []),
        ("getstakinginfo", []),
        ("getblockchaininfo", []),
        ("getmininginfo", []),
        ("explainmagnitude", []),
        ("magnitude", []),
    ]
    try:
        res1 = gridcoin_rpc.rpc_batch(node_cfg, calls1, timeout=timeout)
    except Exception as exc:
        return None, redact_secrets(str(exc))

    raw_txs, _ = res1.get(0, ([], None))
    raw_utxos, _ = res1.get(1, ([], None))
    net_tot, _ = res1.get(2, ({}, None))
    stk_info, _ = res1.get(3, ({}, None))
    chain_info, _ = res1.get(4, ({}, None))
    mining_info, _ = res1.get(5, ({}, None))
    explain_mag, _ = res1.get(6, ([], None))
    mag_report, _ = res1.get(7, (None, None))

    txs = gridcoin_rpc.normalize_transactions(raw_txs if isinstance(raw_txs, list) else [])
    utxos = coin_control.normalize_utxos(raw_utxos if isinstance(raw_utxos, list) else [])
    nt = net_tot if isinstance(net_tot, dict) else {}
    si = stk_info if isinstance(stk_info, dict) else {}
    ci = chain_info if isinstance(chain_info, dict) else {}
    mi = mining_info if isinstance(mining_info, dict) else {}
    em = explain_mag if isinstance(explain_mag, list) else []
    mr = mag_report if isinstance(mag_report, dict) else {}

    chain = str(ci.get("chain") or (node_cfg or {}).get("network") or "main").strip()
    is_testnet = chain.lower() in ("test", "testnet")
    best_height = int(_safe_float(ci.get("blocks"), 0))
    nkey = node_metrics_key(node_cfg, chain=chain)
    traffic = record_traffic_sample(nkey, nt.get("totalbytesrecv", 0), nt.get("totalbytessent", 0))

    cpid = str(mr.get("CPID") or mi.get("CPID") or "").strip()
    valid_cpid = cpid if _is_valid_cpid(cpid) else ""
    mag_unit = _safe_float(
        mr.get("Current Magnitude Unit")
        if mr.get("Current Magnitude Unit") is not None
        else mi.get("Magnitude Unit"),
        0.0,
    )

    # Stage 2: On-chain superblocks + confirmed stake block rewards + sampled heights
    sb_lookback = 120 if days is None else max(14, min(120, int(days) + 4))
    sb_params = [sb_lookback, False, valid_cpid] if valid_cpid else [sb_lookback, False]

    # Collect unique confirmed stake blockhashes (newest first, cap at 120 to stay snappy)
    stake_hashes = []
    seen_h = set()
    for tx in txs:
        if tx.get("type") != "Staked" or int(tx.get("confirmations") or 0) < 0:
            continue
        bh = str(tx.get("blockhash") or "").strip()
        if bh and bh not in seen_h:
            seen_h.add(bh)
            stake_hashes.append(bh)
            if len(stake_hashes) >= 120:
                break

    sample_heights = _plan_sample_heights(best_height, days=days, sample_count=26)

    calls2 = [("superblocks", sb_params)]
    missing_stake_hashes = []
    missing_heights = []
    block_rewards = {}
    block_samples_map = {}

    with _CHAIN_CACHE_LOCK:
        for bh in stake_hashes:
            cached = _STAKE_BLOCK_CACHE.get((nkey, bh))
            if cached is not None:
                block_rewards[bh] = cached
            else:
                missing_stake_hashes.append(bh)
        for h in sample_heights:
            cached = _HEIGHT_SAMPLE_CACHE.get((nkey, h))
            if cached is not None:
                block_samples_map[h] = cached
            else:
                missing_heights.append(h)

    stake_call_indices = {}
    for bh in missing_stake_hashes:
        stake_call_indices[len(calls2)] = bh
        calls2.append(("getblock", [bh, False]))

    height_call_indices = {}
    for h in missing_heights:
        height_call_indices[len(calls2)] = h
        calls2.append(("getblockbynumber", [int(h), False]))

    superblocks_raw = []
    try:
        res2 = _batched_rpc(node_cfg, calls2, chunk_size=36, timeout=timeout)
        sb_val, _ = res2.get(0, ([], None))
        if isinstance(sb_val, list):
            superblocks_raw = sb_val

        with _CHAIN_CACHE_LOCK:
            for idx, bh in stake_call_indices.items():
                blk, _ = res2.get(idx, (None, None))
                if isinstance(blk, dict):
                    claim = blk.get("claim") if isinstance(blk.get("claim"), dict) else {}
                    entry = {
                        "pos": max(0.0, _safe_float(claim.get("block_subsidy"), 0.0)),
                        "por": max(0.0, _safe_float(claim.get("research_subsidy"), 0.0)),
                        "mint": max(0.0, _safe_float(blk.get("mint"), 0.0)),
                        "mag": _safe_float(claim.get("magnitude"), 0.0),
                        "mag_unit": _safe_float(claim.get("magnitude_unit"), 0.0),
                        "diff": _safe_float(blk.get("difficulty"), 0.0),
                        "time": int(_safe_float(blk.get("time"), 0)),
                    }
                    block_rewards[bh] = entry
                    _STAKE_BLOCK_CACHE[(nkey, bh)] = entry
                    if len(_STAKE_BLOCK_CACHE) > _MAX_STAKE_CACHE:
                        # Evict oldest inserted key
                        _STAKE_BLOCK_CACHE.pop(next(iter(_STAKE_BLOCK_CACHE)))

            for idx, h in height_call_indices.items():
                blk, _ = res2.get(idx, (None, None))
                if isinstance(blk, dict):
                    claim = blk.get("claim") if isinstance(blk.get("claim"), dict) else {}
                    entry = {
                        "height": int(_safe_float(blk.get("height"), h)),
                        "time": int(_safe_float(blk.get("time"), 0)),
                        "difficulty": _safe_float(blk.get("difficulty"), 0.0),
                        "magnitude_unit": _safe_float(claim.get("magnitude_unit"), 0.0),
                    }
                    block_samples_map[h] = entry
                    _HEIGHT_SAMPLE_CACHE[(nkey, h)] = entry
                    if len(_HEIGHT_SAMPLE_CACHE) > _MAX_HEIGHT_CACHE:
                        _HEIGHT_SAMPLE_CACHE.pop(next(iter(_HEIGHT_SAMPLE_CACHE)))
    except Exception:
        # Stage 2 is strictly additive — never fail the whole dialog if a node lacks an RPC
        pass

    block_samples = [block_samples_map[h] for h in sample_heights if h in block_samples_map]

    # Magnitude / Research reward projections directly from `magnitude` RPC (or fallback to Mag * MagUnit)
    cur_mag = _safe_float(
        mr.get("Magnitude (Last Superblock)")
        if mr.get("Magnitude (Last Superblock)") is not None
        else mi.get("current_magnitude"),
        0.0,
    )
    exp_daily = _safe_float(
        mr.get("Expected Earnings (Daily)")
        if mr.get("Expected Earnings (Daily)") is not None
        else (cur_mag * mag_unit),
        0.0,
    )
    projections = {
        "cpid": valid_cpid or cpid,
        "is_cruncher": bool(valid_cpid),
        "current_magnitude": round(cur_mag, 2),
        "magnitude_unit": round(mag_unit, 6),
        "expected_daily_grc": round(exp_daily, 4),
        "expected_monthly_grc": round(exp_daily * 30.0, 2),
        "owed_grc": round(_safe_float(mr.get("Owed"), 0.0), 4),
        "accrual_days": round(_safe_float(mr.get("Accrual Days"), 0.0), 2),
        "lifetime_research_paid": round(_safe_float(mr.get("Lifetime Research Paid"), 0.0), 2),
        "lifetime_mag_avg": round(_safe_float(mr.get("Lifetime Magnitude Average"), 0.0), 2),
        "lifetime_payments": int(_safe_float(mr.get("Lifetime Payments"), 0)),
    }

    return {
        "chain": chain,
        "is_testnet": is_testnet,
        "unit": "tGRC" if is_testnet else "GRC",
        "best_height": best_height,
        "days_loaded": days,
        "txs": txs,
        "utxos": utxos,
        "staking_info": si,
        "expected_time": si.get("expectedtime"),
        "block_rewards": block_rewards,
        "superblocks": superblocks_raw,
        "block_samples": block_samples,
        "explain_magnitude": em,
        "projections": projections,
        "bytes_recv": int(nt.get("totalbytesrecv") or 0),
        "bytes_sent": int(nt.get("totalbytessent") or 0),
        "traffic": traffic,
    }, ""


def fetch_net_totals(node_cfg, timeout=4.0):
    """Fetch live daemon byte counters (`getnettotals`) for traffic chart sampling."""
    try:
        nt = gridcoin_rpc.rpc_call(node_cfg, "getnettotals", [], timeout=timeout)
        return nt if isinstance(nt, dict) else None
    except Exception:
        return None


_SPARK_BLOCKS = " ▁▂▃▄▅▆▇█"


def render_unicode_sparkline(values, width=48):
    """Render a numeric sequence into a crisp single-row Unicode sparkline."""
    if not values:
        return "(no data)"
    vals = [max(0.0, float(v or 0.0)) for v in values]
    if len(vals) > width:
        step = len(vals) / float(width)
        sampled = []
        for i in range(width):
            a = int(i * step)
            b = max(a + 1, int((i + 1) * step))
            sampled.append(sum(vals[a:b]) / max(1, b - a))
        vals = sampled
    hi = max(vals)
    if hi <= 0:
        return "▁" * len(vals)
    chars = []
    for v in vals:
        idx = int(round((v / hi) * (len(_SPARK_BLOCKS) - 1)))
        chars.append(_SPARK_BLOCKS[max(0, min(len(_SPARK_BLOCKS) - 1, idx))])
    return "".join(chars)


def render_unicode_bars(labels, values, max_width=72, unit="", max_rows=14):
    """Render labeled horizontal bar chart lines bounded strictly within `max_width`."""
    if not labels or not values:
        return ["  (no data in selected timeframe)"]
    pairs = list(zip(labels, values))
    if len(pairs) > max_rows:
        pairs = pairs[-max_rows:]
    hi = max((float(v or 0.0) for _, v in pairs), default=0.0)
    lbl_w = min(18, max(len(str(l)) for l, _ in pairs))
    val_strs = [f"{float(v or 0.0):,.2f}" + (f" {unit}" if unit else "") for _, v in pairs]
    val_w = max(len(s) for s in val_strs)
    bar_w = max(10, int(max_width) - lbl_w - val_w - 7)

    lines = []
    for (lbl, v), vs in zip(pairs, val_strs):
        fv = max(0.0, float(v or 0.0))
        fill = int(round((fv / hi) * bar_w)) if hi > 0 else 0
        bar = "█" * fill + "░" * (bar_w - fill)
        lines.append(f"  {str(lbl)[:lbl_w]:<{lbl_w}} │{bar}│ {vs:>{val_w}}")
    return lines
