"""Wallet transaction earnings analytics (Today / 7d / 30d) and CSV/JSON export.

Zero third-party dependencies (Python stdlib only). Shared by GTK 4 and TUI.
"""

import csv
import datetime
import io
import json
import os
import tempfile
import time


_SEC_DAY = 86400
_WINDOWS = (
    ("today", _SEC_DAY),
    ("days_7", 7 * _SEC_DAY),
    ("days_30", 30 * _SEC_DAY),
    ("all", None),
)


def _empty_bucket():
    return {
        "tx_count": 0,
        "stake_count": 0,
        "stake_grc": 0.0,
        "por_grc": 0.0,
        "immature_grc": 0.0,
        "received_grc": 0.0,
        "sent_grc": 0.0,
        "net_grc": 0.0,
    }


def _extract_explicit_por(tx):
    """Extract explicit research reward if present on the raw RPC transaction."""
    raw = tx.get("raw") if isinstance(tx.get("raw"), dict) else {}
    for key in ("research_subsidy", "research_reward", "por_reward"):
        val = raw.get(key)
        if val is not None and val != "":
            try:
                fval = float(val)
                if fval > 0:
                    return fval
            except (TypeError, ValueError):
                pass
    comment = str(raw.get("comment") or tx.get("label") or "").lower()
    if "mrc" in comment and float(tx.get("amount") or 0.0) > 0:
        return float(tx.get("amount") or 0.0)
    return 0.0


def summarize_transactions(txs, now_ts=None):
    """Compute Today (24h), 7-day, 30-day, and loaded-total earnings summaries."""
    now = float(now_ts if now_ts is not None else time.time())
    buckets = {name: _empty_bucket() for name, _span in _WINDOWS}

    for tx in (txs or []):
        if not isinstance(tx, dict):
            continue
        ts = int(tx.get("time") or 0)
        age = max(0.0, now - ts) if ts > 0 else float("inf")
        kind = str(tx.get("type") or "")
        cat = str(tx.get("category") or "").lower()
        try:
            amt = float(tx.get("amount") or 0.0)
        except (TypeError, ValueError):
            amt = 0.0
        conf = int(tx.get("confirmations") or 0)
        por_val = _extract_explicit_por(tx)

        for name, span in _WINDOWS:
            if span is not None and age > span:
                continue
            b = buckets[name]
            b["tx_count"] += 1
            if kind == "Orphan" or cat == "orphan" or conf < 0:
                continue
            if kind == "Immature" or "immature" in cat:
                if amt > 0:
                    b["immature_grc"] += amt
                continue
            if kind == "Staked" or cat == "generate" or "stake" in cat:
                b["stake_count"] += 1
                if amt > 0:
                    b["stake_grc"] += amt
                if por_val > 0:
                    b["por_grc"] += por_val
                b["net_grc"] += amt
            elif kind == "Received" or cat == "receive":
                if amt > 0:
                    b["received_grc"] += amt
                    if por_val > 0:
                        b["por_grc"] += por_val
                b["net_grc"] += amt
            elif kind == "Sent" or cat == "send":
                b["sent_grc"] += abs(amt)
                b["net_grc"] += amt
            else:
                b["net_grc"] += amt

    for b in buckets.values():
        for k in ("stake_grc", "por_grc", "immature_grc", "received_grc", "sent_grc", "net_grc"):
            b[k] = round(b[k], 8)
    return buckets


def format_earnings_bar(summary, unit="GRC", compact=False):
    """Return a concise single-line Today / 7d / 30d earnings summary string."""
    s = summary if isinstance(summary, dict) else {}
    t1 = s.get("today") or _empty_bucket()
    t7 = s.get("days_7") or _empty_bucket()
    t30 = s.get("days_30") or _empty_bucket()

    if compact:
        return (
            f"24h: {t1['stake_count']}stk +{t1['stake_grc']:,.1f} {unit} | "
            f"7d: {t7['stake_count']}stk +{t7['stake_grc']:,.1f} | "
            f"30d: {t30['stake_count']}stk +{t30['stake_grc']:,.1f}"
        )

    parts = [
        f"Today: {t1['stake_count']} stake(s) (+{t1['stake_grc']:,.2f} {unit})",
        f"7d: {t7['stake_count']} stake(s) (+{t7['stake_grc']:,.2f} {unit})",
        f"30d: {t30['stake_count']} stake(s) (+{t30['stake_grc']:,.2f} {unit})",
    ]
    if t30.get("por_grc", 0.0) > 0:
        parts.append(f"Research/MRC 30d: +{t30['por_grc']:,.2f} {unit}")
    elif t30.get("received_grc", 0.0) > 0:
        parts.append(f"Recv 30d: +{t30['received_grc']:,.2f} {unit}")
    return "  •  ".join(parts)


def _fmt_iso(ts):
    if not ts:
        return ""
    try:
        return datetime.datetime.fromtimestamp(int(ts), tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OSError, OverflowError, ValueError):
        return ""


def _atomic_write_text(path, content):
    target = os.path.abspath(os.path.expanduser(str(path)))
    parent = os.path.dirname(target) or "."
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".gridcoin_export_", dir=parent)
    try:
        if os.name == "posix":
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(content)
        os.replace(tmp_path, target)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return target


def export_transactions_csv(txs, path):
    """Export normalized transactions list to a UTF-8 CSV file (atomic write, 0600 on POSIX)."""
    buf = io.StringIO()
    fields = [
        "timestamp_utc",
        "unix_time",
        "type",
        "category",
        "amount",
        "fee",
        "confirmations",
        "address",
        "label",
        "txid",
        "blockhash",
    ]
    writer = csv.DictWriter(buf, fieldnames=fields)
    writer.writeheader()
    for tx in (txs or []):
        if not isinstance(tx, dict):
            continue
        ts = int(tx.get("time") or 0)
        writer.writerow({
            "timestamp_utc": _fmt_iso(ts),
            "unix_time": ts,
            "type": tx.get("type") or "",
            "category": tx.get("category") or "",
            "amount": f"{float(tx.get('amount') or 0.0):.8f}",
            "fee": f"{float(tx.get('fee') or 0.0):.8f}",
            "confirmations": int(tx.get("confirmations") or 0),
            "address": tx.get("address") or "",
            "label": tx.get("label") or "",
            "txid": tx.get("txid") or "",
            "blockhash": tx.get("blockhash") or "",
        })
    return _atomic_write_text(path, buf.getvalue())


def export_transactions_json(txs, path, summary=None, node_name="", chain="main"):
    """Export normalized transactions and earnings summary to a JSON file (atomic write)."""
    clean_txs = []
    for tx in (txs or []):
        if not isinstance(tx, dict):
            continue
        ts = int(tx.get("time") or 0)
        clean_txs.append({
            "timestamp_utc": _fmt_iso(ts),
            "unix_time": ts,
            "type": tx.get("type") or "",
            "category": tx.get("category") or "",
            "amount": float(tx.get("amount") or 0.0),
            "fee": float(tx.get("fee") or 0.0),
            "confirmations": int(tx.get("confirmations") or 0),
            "address": tx.get("address") or "",
            "label": tx.get("label") or "",
            "txid": tx.get("txid") or "",
            "blockhash": tx.get("blockhash") or "",
        })
    payload = {
        "exported_at_utc": _fmt_iso(int(time.time())),
        "node": node_name or "",
        "chain": chain or "main",
        "count": len(clean_txs),
        "earnings_summary": summary if isinstance(summary, dict) else summarize_transactions(txs),
        "transactions": clean_txs,
    }
    return _atomic_write_text(path, json.dumps(payload, indent=2) + "\n")
