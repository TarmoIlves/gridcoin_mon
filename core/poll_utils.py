"""Governance Polls Depth helpers: countdowns, AVW quorum progress & "Already Voted?" tracking."""

import threading
import time

_VOTED_LOCK = threading.Lock()
_VOTED_CACHE = {}  # {(node_key, poll_id): {"choices": [...], "ts": float}}

# Gridcoin Poll v2/v3 AVW (Active Vote Weight) quorum thresholds by poll type
_QUORUM_THRESHOLDS = {
    "survey": 0.0,
    "casual": 0.0,
    "opinion": 0.0,
    "protocol": 40.0,
    "project": 20.0,
    "whitelist": 20.0,
    "development": 20.0,
    "marketing": 20.0,
    "outreach": 20.0,
    "community": 20.0,
    "governance": 20.0,
}


def _node_key(node_cfg):
    cfg = node_cfg if isinstance(node_cfg, dict) else {}
    return (
        str(cfg.get("host") or "127.0.0.1"),
        int(cfg.get("rpc_port") or 15715),
        str(cfg.get("network") or "mainnet"),
    )


def format_poll_countdown(expiration_ts, now_ts=None, expired=False):
    """Return `(short_label, detail_label, severity)` for poll closing countdown."""
    ts = float(expiration_ts or 0.0)
    now = float(now_ts if now_ts is not None else time.time())
    if ts <= 0.0:
        return ("Ended" if expired else "-"), ("Poll ended" if expired else "Expiration unknown"), "muted"

    rem = ts - now
    if expired or rem <= 0.0:
        ago = abs(rem)
        days = int(ago // 86400)
        hours = int((ago % 86400) // 3600)
        if days >= 1:
            return f"Ended {days}d ago", f"Closed {days}d {hours}h ago", "muted"
        if hours >= 1:
            return f"Ended {hours}h ago", f"Closed {hours}h ago", "muted"
        return "Ended", "Closed recently", "muted"

    days = int(rem // 86400)
    hours = int((rem % 86400) // 3600)
    mins = int((rem % 3600) // 60)
    if days >= 2:
        return f"{days}d {hours}h left", f"Closes in {days}d {hours}h", "accent"
    if days == 1:
        return f"1d {hours}h left", f"Closes in 1d {hours}h", "warn"
    if hours >= 1:
        return f"{hours}h {mins}m left", f"Closes in {hours}h {mins}m", "warn"
    return f"{max(1, mins)}m left", f"Closing in {max(1, mins)}m!", "err"


def get_required_avw_pct(poll_type):
    """Return the Gridcoin AVW % quorum threshold for a given poll_type."""
    pt = str(poll_type or "").strip().lower()
    if not pt:
        return 20.0
    for key, pct in _QUORUM_THRESHOLDS.items():
        if key in pt:
            return pct
    return 20.0


def assess_poll_quorum(poll_type, avw_pct, validated=None, expired=False):
    """Evaluate poll AVW quorum & validation progress into a normalized dict."""
    req = get_required_avw_pct(poll_type)
    cur = float(avw_pct) if isinstance(avw_pct, (int, float)) else None

    if req <= 0.0:
        return {
            "required_avw_pct": 0.0,
            "current_avw_pct": round(cur, 2) if cur is not None else None,
            "progress_fraction": 1.0 if cur is not None else 0.0,
            "quorum_met": True,
            "status_label": f"Survey ({cur:.1f}% AVW — no quorum required)" if cur is not None else "Survey (no quorum required)",
            "severity": "muted",
        }

    if cur is None:
        if validated is True:
            return {
                "required_avw_pct": req,
                "current_avw_pct": None,
                "progress_fraction": 1.0,
                "quorum_met": True,
                "status_label": f"Quorum Validated (req ≥{req:.0f}% AVW)",
                "severity": "ok",
            }
        if validated is False:
            return {
                "required_avw_pct": req,
                "current_avw_pct": None,
                "progress_fraction": 0.0,
                "quorum_met": False,
                "status_label": f"Quorum Not Met (req ≥{req:.0f}% AVW)",
                "severity": "err" if expired else "warn",
            }
        return {
            "required_avw_pct": req,
            "current_avw_pct": None,
            "progress_fraction": 0.0,
            "quorum_met": None,
            "status_label": f"Quorum threshold: ≥{req:.0f}% AVW (open results to check)",
            "severity": "muted",
        }

    frac = max(0.0, min(1.0, cur / req))
    met = (validated is True) if isinstance(validated, bool) else (cur >= req)
    if met:
        lbl = f"Quorum Met ({cur:.1f}% / {req:.0f}% AVW)"
        sev = "ok"
    elif expired:
        lbl = f"Quorum Not Reached ({cur:.1f}% / {req:.0f}% AVW)"
        sev = "err"
    else:
        lbl = f"Quorum Progress: {cur:.1f}% / {req:.0f}% AVW ({frac * 100.0:.0f}%)"
        sev = "warn"

    return {
        "required_avw_pct": req,
        "current_avw_pct": round(cur, 2),
        "progress_fraction": round(frac, 4),
        "quorum_met": met,
        "status_label": lbl,
        "severity": sev,
    }


def mark_poll_voted(node_cfg, poll_id, choice_ids=None):
    """Record a successfully submitted vote in memory so the UI displays `✓ Voted` immediately."""
    pid = str(poll_id or "").strip()
    if not pid:
        return
    with _VOTED_LOCK:
        _VOTED_CACHE[(_node_key(node_cfg), pid)] = {
            "choices": list(choice_ids or []),
            "ts": time.time(),
        }


def clear_voted_cache():
    with _VOTED_LOCK:
        _VOTED_CACHE.clear()


def detect_poll_voted(node_cfg, poll_id, results=None, wallet_txs=None):
    """Determine whether the local wallet has already voted on `poll_id`."""
    pid = str(poll_id or "").strip()
    if not pid:
        return {"voted": False, "choices": [], "label": ""}

    with _VOTED_LOCK:
        hit = _VOTED_CACHE.get((_node_key(node_cfg), pid))
        if hit:
            return {"voted": True, "choices": list(hit.get("choices") or []), "label": "✓ Voted"}

    if isinstance(results, dict):
        if results.get("voted") or results.get("user_voted") or results.get("your_vote") is not None:
            ch = results.get("your_vote")
            ch_list = ch if isinstance(ch, list) else ([ch] if ch is not None else [])
            return {"voted": True, "choices": ch_list, "label": "✓ Voted"}

    pid_low = pid.lower()
    for tx in (wallet_txs or []):
        if not isinstance(tx, dict):
            continue
        blob = f"{tx.get('comment') or ''} {tx.get('to') or ''} {tx.get('message') or ''}".lower()
        if pid_low in blob:
            return {"voted": True, "choices": [], "label": "✓ Voted"}
        contracts = tx.get("contracts") if isinstance(tx.get("contracts"), list) else []
        for c in contracts:
            if not isinstance(c, dict):
                continue
            if "vote" in str(c.get("type") or "").lower():
                body = c.get("body") if isinstance(c.get("body"), dict) else c
                if pid_low in str(body.get("poll_txid") or body.get("poll") or "").lower():
                    return {"voted": True, "choices": [], "label": "✓ Voted"}

    return {"voted": False, "choices": [], "label": ""}
