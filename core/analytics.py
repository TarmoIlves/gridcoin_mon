"""Statistics & Analytics engine + optional local `metrics_history.jsonl` ring log.

Zero third-party dependencies (Python stdlib only). Shared by GTK 4 Cairo charts
and Terminal TUI Unicode charts.
"""

import datetime
import json
import os
import statistics
import tempfile
import threading
import time

from core import coin_control, config_manager, gridcoin_rpc
from core.config_manager import redact_secrets

METRICS_FILE = os.path.join(config_manager.CONFIG_DIR, "metrics_history.jsonl")
METRICS_SAMPLE_INTERVAL_SEC = 900  # 15 minutes between persisted samples per node
METRICS_MAX_ENTRIES = 2500

_METRICS_LOCK = threading.Lock()
_LAST_SAMPLE_TS = {}  # node_key -> unix ts

_TRAFFIC_LOCK = threading.Lock()
_TRAFFIC_HISTORY = {}  # node_key -> list of {ts, recv, sent, rx_kbs, tx_kbs}
_MAX_TRAFFIC_SAMPLES = 40

TIMEFRAME_DAYS = {
    "7d": 7,
    "30d": 30,
    "90d": 90,
    "all": None,
}


def node_metrics_key(node_cfg, chain="main"):
    host = str((node_cfg or {}).get("host") or "127.0.0.1").strip().lower()
    port = int((node_cfg or {}).get("rpc_port") or 15715)
    ch = str(chain or (node_cfg or {}).get("network") or "main").strip().lower()
    return f"{host}:{port}:{ch}"


# ---------------------------------------------------------------------------
# 1. Earnings & Cumulative GRC Series (from listtransactions)
# ---------------------------------------------------------------------------

def build_earnings_series(txs, days=30, now_ts=None):
    """Aggregate confirmed staking & POR/MRC earnings into daily (or weekly) buckets."""
    now = int(now_ts if now_ts is not None else time.time())
    cutoff = (now - int(days) * 86400) if days else 0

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
        try:
            amt = float(tx.get("amount") or 0.0)
        except (TypeError, ValueError):
            amt = 0.0
        if amt <= 0:
            continue
        is_stake = kind == "Staked" or cat == "generate" or "stake" in cat
        raw = tx.get("raw") if isinstance(tx.get("raw"), dict) else {}
        is_mrc = "mrc" in str(raw.get("comment") or tx.get("label") or "").lower()
        if not (is_stake or is_mrc):
            continue
        por_explicit = 0.0
        for rk in ("research_subsidy", "research_reward", "por_reward"):
            if raw.get(rk) is not None:
                try:
                    por_explicit = max(0.0, float(raw[rk]))
                except (TypeError, ValueError):
                    pass
                break
        if is_mrc and por_explicit <= 0.0:
            por_explicit = amt
        filtered.append((ts, amt, por_explicit, is_stake))

    if not filtered:
        return {
            "granularity": "day",
            "labels": [],
            "stake_vals": [],
            "por_vals": [],
            "total_vals": [],
            "cumulative_vals": [],
            "stake_counts": [],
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
        # Cap daily span cleanly if timestamps are very old
        if (end_dt - start_dt).days > 120:
            start_dt = end_dt - datetime.timedelta(days=90)
        cur = start_dt
        while cur <= end_dt:
            bucket_keys.append(cur.strftime("%Y-%m-%d"))
            cur += datetime.timedelta(days=1)

    agg = {k: {"stake": 0.0, "por": 0.0, "total": 0.0, "cnt": 0} for k in bucket_keys}
    for ts, amt, por_val, is_stake in filtered:
        d = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).date()
        if use_weekly:
            d = d - datetime.timedelta(days=d.weekday())
        k = d.strftime("%Y-%m-%d")
        if k not in agg:
            continue
        agg[k]["total"] += amt
        if por_val > 0:
            agg[k]["por"] += min(amt, por_val)
            agg[k]["stake"] += max(0.0, amt - min(amt, por_val))
        else:
            agg[k]["stake"] += amt
        if is_stake:
            agg[k]["cnt"] += 1

    labels = [k[5:] for k in bucket_keys]  # MM-DD
    stake_vals = [round(agg[k]["stake"], 4) for k in bucket_keys]
    por_vals = [round(agg[k]["por"], 4) for k in bucket_keys]
    total_vals = [round(agg[k]["total"], 4) for k in bucket_keys]
    stake_counts = [agg[k]["cnt"] for k in bucket_keys]

    cum = []
    running = 0.0
    for v in total_vals:
        running = round(running + v, 4)
        cum.append(running)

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
        "total_grc": total_grc,
        "total_stakes": total_stakes,
        "avg_per_day": avg_day,
    }


# ---------------------------------------------------------------------------
# 2. Staking Frequency Analytics
# ---------------------------------------------------------------------------

def build_stake_frequency(txs, days=30, expected_time_sec=None, now_ts=None):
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

    series = build_earnings_series(txs, days=days, now_ts=now)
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
        "expected_time_str": gridcoin_rpc.fmt_duration(exp_sec) if exp_sec else "N/A",
    }


# ---------------------------------------------------------------------------
# 3. UTXO Size Distribution Histogram (Mature vs Immature)
# ---------------------------------------------------------------------------

def build_utxo_histogram(utxos):
    """Build 5-bucket mature vs immature UTXO histogram."""
    summary = coin_control.summarize_utxos(utxos)
    buckets = []
    for b in summary["buckets"]:
        lo = b["min"]
        hi = b["max"]
        mat_c = 0
        mat_g = 0.0
        imm_c = 0
        imm_g = 0.0
        for u in (utxos or []):
            amt = float(u.get("amount") or 0.0)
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
    return {
        "summary": summary,
        "buckets": buckets,
    }


# ---------------------------------------------------------------------------
# 4. Live Network Traffic Throughput (`getnettotals`)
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
# 5. Optional Local `metrics_history.jsonl` Ring Log (0600 POSIX)
# ---------------------------------------------------------------------------

def record_metrics_sample(
    node_cfg,
    summary,
    path=None,
    min_interval_sec=METRICS_SAMPLE_INTERVAL_SEC,
    max_entries=METRICS_MAX_ENTRIES,
    now_ts=None,
):
    """Append a rate-limited snapshot of node metrics (Magnitude, Pending, Difficulty, NetWeight)."""
    if not isinstance(summary, dict) or not summary:
        return False
    chain = str(summary.get("chain") or (node_cfg or {}).get("network") or "main").strip()
    nkey = node_metrics_key(node_cfg, chain=chain)
    now = int(now_ts if now_ts is not None else time.time())
    target = path or METRICS_FILE

    with _METRICS_LOCK:
        last_ts = _LAST_SAMPLE_TS.get(nkey, 0)
        if min_interval_sec > 0 and (now - last_ts) < int(min_interval_sec):
            return False
        _LAST_SAMPLE_TS[nkey] = now

        rec = {
            "ts": now,
            "node_key": nkey,
            "chain": chain,
            "blocks": int(summary.get("blocks") or 0),
            "magnitude": round(float(summary.get("magnitude") or 0.0), 4),
            "pending_reward": round(float(summary.get("pending_reward") or 0.0), 4),
            "difficulty": round(float(summary.get("difficulty") or 0.0), 6),
            "net_weight": round(float(summary.get("net_weight") or 0.0), 2),
            "total": round(float(summary.get("total") or 0.0), 4),
        }

        existing = []
        if os.path.exists(target):
            try:
                with open(target, "r", encoding="utf-8") as fh:
                    for ln in fh:
                        s = ln.strip()
                        if s:
                            existing.append(s)
            except OSError:
                existing = []

        existing.append(json.dumps(rec, separators=(",", ":")))
        if len(existing) > int(max_entries):
            existing = existing[-int(max_entries):]

        parent = os.path.dirname(os.path.abspath(target))
        config_manager.ensure_private_dir(parent, secure=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".gridcoin_metrics_", dir=parent)
        try:
            if os.name == "posix":
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write("\n".join(existing) + "\n")
            os.replace(tmp_path, target)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            return False
    return True


def load_metrics_series(node_cfg, chain="main", days=30, path=None, now_ts=None):
    """Load persisted `metrics_history.jsonl` series for a specific node & timeframe."""
    nkey = node_metrics_key(node_cfg, chain=chain)
    target = path or METRICS_FILE
    now = int(now_ts if now_ts is not None else time.time())
    cutoff = (now - int(days) * 86400) if days else 0

    rows = []
    if os.path.exists(target):
        try:
            with open(target, "r", encoding="utf-8") as fh:
                for ln in fh:
                    s = ln.strip()
                    if not s:
                        continue
                    try:
                        obj = json.loads(s)
                    except json.JSONDecodeError:
                        continue
                    if obj.get("node_key") != nkey:
                        continue
                    ts = int(obj.get("ts") or 0)
                    if cutoff and ts < cutoff:
                        continue
                    rows.append(obj)
        except OSError:
            pass

    rows.sort(key=lambda r: int(r.get("ts") or 0))
    return {
        "count": len(rows),
        "labels": [datetime.datetime.fromtimestamp(int(r["ts"]), tz=datetime.timezone.utc).strftime("%m-%d %H:%M") for r in rows],
        "magnitude": [float(r.get("magnitude") or 0.0) for r in rows],
        "pending_reward": [float(r.get("pending_reward") or 0.0) for r in rows],
        "difficulty": [float(r.get("difficulty") or 0.0) for r in rows],
        "net_weight": [float(r.get("net_weight") or 0.0) for r in rows],
    }


# ---------------------------------------------------------------------------
# Combined RPC Bundle Fetcher & TUI Unicode Chart Renderers
# ---------------------------------------------------------------------------

def fetch_analytics_bundle(node_cfg, tx_limit=1000, timeout=10.0):
    """Fetch transactions, UTXOs, nettotals, and stakinginfo in one RPC batch."""
    calls = [
        ("listtransactions", ["*", int(tx_limit), 0, True]),
        ("listunspent", [0, 9999999]),
        ("getnettotals", []),
        ("getstakinginfo", []),
        ("getblockchaininfo", []),
    ]
    try:
        res = gridcoin_rpc.rpc_batch(node_cfg, calls, timeout=timeout)
    except Exception as exc:
        return None, redact_secrets(str(exc))

    raw_txs, _ = res.get(0, ([], None))
    raw_utxos, _ = res.get(1, ([], None))
    net_tot, _ = res.get(2, ({}, None))
    stk_info, _ = res.get(3, ({}, None))
    chain_info, _ = res.get(4, ({}, None))

    txs = gridcoin_rpc.normalize_transactions(raw_txs if isinstance(raw_txs, list) else [])
    utxos = coin_control.normalize_utxos(raw_utxos if isinstance(raw_utxos, list) else [])
    nt = net_tot if isinstance(net_tot, dict) else {}
    si = stk_info if isinstance(stk_info, dict) else {}
    ci = chain_info if isinstance(chain_info, dict) else {}

    chain = str(ci.get("chain") or (node_cfg or {}).get("network") or "main").strip()
    is_testnet = chain.lower() in ("test", "testnet")
    nkey = node_metrics_key(node_cfg, chain=chain)
    traffic = record_traffic_sample(nkey, nt.get("totalbytesrecv", 0), nt.get("totalbytessent", 0))

    return {
        "chain": chain,
        "is_testnet": is_testnet,
        "unit": "tGRC" if is_testnet else "GRC",
        "txs": txs,
        "utxos": utxos,
        "expected_time": si.get("expectedtime"),
        "bytes_recv": int(nt.get("totalbytesrecv") or 0),
        "bytes_sent": int(nt.get("totalbytessent") or 0),
        "traffic": traffic,
    }, ""


_SPARK_BLOCKS = " ▁▂▃▄▅▆▇█"


def render_unicode_sparkline(values, width=48):
    """Render a numeric sequence into a crisp single-row Unicode sparkline."""
    if not values:
        return "(no data)"
    vals = [max(0.0, float(v or 0.0)) for v in values]
    if len(vals) > width:
        # Downsample evenly into `width` slots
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
    lbl_w = min(14, max(len(str(l)) for l, _ in pairs))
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
