"""Concurrent multi-node Fleet poller for Gridcoin Monitor (100% Python stdlib).

Polls all configured nodes (mainnet + testnet, local + SSH-tunneled) in parallel
with strict per-node timeout isolation so an unreachable remote node never stalls
the fleet overview. Keeps Mainnet (GRC) and Testnet (tGRC) aggregates strictly
separate so balances are never mixed.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
import time

from core import alerts, gridcoin_rpc
from core.config_manager import redact_secrets

FLEET_SORT_MODES = (
    ("config", "Order"),
    ("name", "Node"),
    ("network", "Net"),
    ("status", "Status"),
    ("blocks", "Blocks"),
    ("peers", "Peers"),
    ("balance", "Balance"),
    ("magnitude", "Mag"),
)


def _poll_single_node(index, node_cfg, cfg, timeout=6.0):
    """Lightweight 1-batch summary poll for a single fleet node."""
    name = str(node_cfg.get("name") or node_cfg.get("host") or f"Node {index + 1}").strip()
    host = str(node_cfg.get("host") or "127.0.0.1").strip()
    port = int(node_cfg.get("rpc_port") or 15715)
    net_cfg = str(node_cfg.get("network") or "mainnet").strip().lower()
    is_test_cfg = net_cfg in ("test", "testnet")

    calls = [
        ("getblockchaininfo", []),
        ("getwalletinfo", []),
        ("getstakinginfo", []),
        ("getnetworkinfo", []),
        ("getmininginfo", []),
        ("beaconstatus", []),
    ]
    t0 = time.monotonic()
    try:
        res = gridcoin_rpc.rpc_batch(node_cfg, calls, timeout=timeout)
    except PermissionError as exc:
        return _offline_entry(index, node_cfg, name, host, port, is_test_cfg, str(exc), auth_required=True)
    except Exception as exc:
        return _offline_entry(index, node_cfg, name, host, port, is_test_cfg, redact_secrets(str(exc)), auth_required=False)

    ci, ci_err = res.get(0, (None, "No response"))
    if not isinstance(ci, dict):
        return _offline_entry(
            index, node_cfg, name, host, port, is_test_cfg, ci_err or "RPC unreachable", auth_required=False
        )

    wi, _ = res.get(1, ({}, None))
    si, _ = res.get(2, ({}, None))
    ni, _ = res.get(3, ({}, None))
    mi, _ = res.get(4, ({}, None))
    bi, _ = res.get(5, ({}, None))

    hint = gridcoin_rpc.get_unlock_scope_hint(node_cfg)
    summary = gridcoin_rpc._build_summary(ci, wi, si, ni, mi, bi, unlock_scope_hint=hint)
    if summary.get("lock_state") in ("locked", "unencrypted"):
        gridcoin_rpc.remember_unlock_scope(node_cfg, None)

    is_test = bool(summary.get("is_testnet")) or is_test_cfg
    unit = "tGRC" if is_test else "GRC"
    net_lbl = "testnet" if is_test else "mainnet"

    # Evaluate stateless active safety alerts for this node (single-shot tracker)
    tracker = alerts.AlertTracker()
    active_alerts, _ = tracker.evaluate(node_cfg, cfg or {}, online=True, summary=summary)
    badge = alerts.alerts_summary_badge(active_alerts)

    if summary.get("staking") and not summary.get("syncing"):
        status_key = "staking"
        status_lbl = "Staking"
    elif summary.get("syncing"):
        status_key = "syncing"
        status_lbl = f"Sync {summary.get('sync_pct', 0.0):.1f}%"
    else:
        status_key = "idle"
        status_lbl = "Idle"

    return {
        "index": int(index),
        "node": dict(node_cfg),
        "name": name,
        "host": host,
        "rpc_port": port,
        "network": net_lbl,
        "is_testnet": is_test,
        "unit": unit,
        "online": True,
        "auth_required": False,
        "error": "",
        "latency_ms": round((time.monotonic() - t0) * 1000.0, 1),
        "status_key": status_key,
        "status_label": status_lbl,
        "blocks": int(summary.get("blocks") or 0),
        "sync_pct": float(summary.get("sync_pct") or 0.0),
        "syncing": bool(summary.get("syncing")),
        "connections": int(summary.get("connections") or 0),
        "total": float(summary.get("total") or 0.0),
        "balance": float(summary.get("balance") or 0.0),
        "stake": float(summary.get("stake") or 0.0),
        "pending_reward": float(summary.get("pending_reward") or 0.0),
        "magnitude": float(summary.get("magnitude") or 0.0),
        "staking": bool(summary.get("staking")),
        "lock_state": str(summary.get("lock_state") or "locked"),
        "lock_label": str(summary.get("lock_label") or "Locked"),
        "lock_scope_known": bool(summary.get("lock_scope_known", True)),
        "beacon_status": str(summary.get("beacon_status") or "None"),
        "subversion": str(summary.get("subversion") or ""),
        "alerts": active_alerts,
        "alert_badge": badge,
        "has_critical": any(a.get("severity") == "critical" for a in active_alerts),
        "has_warn": any(a.get("severity") == "warn" for a in active_alerts),
    }


def _offline_entry(index, node_cfg, name, host, port, is_test, err_msg, auth_required=False):
    al = [{
        "id": "node_offline",
        "severity": "critical",
        "title": "Node Offline",
        "message": err_msg or "Offline",
        "action": "",
    }]
    return {
        "index": int(index),
        "node": dict(node_cfg),
        "name": name,
        "host": host,
        "rpc_port": port,
        "network": "testnet" if is_test else "mainnet",
        "is_testnet": is_test,
        "unit": "tGRC" if is_test else "GRC",
        "online": False,
        "auth_required": bool(auth_required),
        "error": str(err_msg or "Offline"),
        "latency_ms": None,
        "status_key": "offline",
        "status_label": "SSH Auth" if auth_required else "Offline",
        "blocks": 0,
        "sync_pct": 0.0,
        "syncing": False,
        "connections": 0,
        "total": 0.0,
        "balance": 0.0,
        "stake": 0.0,
        "pending_reward": 0.0,
        "magnitude": 0.0,
        "staking": False,
        "lock_state": "offline",
        "lock_label": "-",
        "lock_scope_known": True,
        "beacon_status": "-",
        "subversion": "",
        "alerts": al,
        "alert_badge": "1!",
        "has_critical": True,
        "has_warn": False,
    }


def aggregate_fleet(entries):
    """Compute fleet aggregate stats keeping Mainnet (GRC) and Testnet (tGRC) strictly separate."""
    rows = list(entries or [])
    online_rows = [r for r in rows if r.get("online")]
    main_rows = [r for r in online_rows if not r.get("is_testnet")]
    test_rows = [r for r in online_rows if r.get("is_testnet")]
    return {
        "total_nodes": len(rows),
        "online_nodes": len(online_rows),
        "offline_nodes": len(rows) - len(online_rows),
        "staking_nodes": sum(1 for r in online_rows if r.get("staking")),
        "alert_nodes": sum(1 for r in rows if r.get("has_critical") or r.get("has_warn")),
        "critical_nodes": sum(1 for r in rows if r.get("has_critical")),
        "mainnet_count": len(main_rows),
        "mainnet_grc": round(sum(float(r.get("total") or 0.0) for r in main_rows), 4),
        "mainnet_pending": round(sum(float(r.get("pending_reward") or 0.0) for r in main_rows), 4),
        "mainnet_mag": round(sum(float(r.get("magnitude") or 0.0) for r in main_rows), 2),
        "testnet_count": len(test_rows),
        "testnet_grc": round(sum(float(r.get("total") or 0.0) for r in test_rows), 4),
        "testnet_pending": round(sum(float(r.get("pending_reward") or 0.0) for r in test_rows), 4),
        "testnet_mag": round(sum(float(r.get("magnitude") or 0.0) for r in test_rows), 2),
    }


def sort_fleet_entries(entries, sort_key="config", reverse=False):
    """Sort fleet rows deterministically by selected column."""
    rows = list(entries or [])
    st_rank = {"staking": 0, "syncing": 1, "idle": 2, "offline": 3}

    def _key(r):
        if sort_key == "name":
            return (str(r.get("name") or "").lower(), r.get("index", 0))
        if sort_key == "network":
            return (1 if r.get("is_testnet") else 0, str(r.get("name") or "").lower())
        if sort_key == "status":
            return (st_rank.get(r.get("status_key"), 9), str(r.get("name") or "").lower())
        if sort_key == "blocks":
            return (int(r.get("blocks") or 0), str(r.get("name") or "").lower())
        if sort_key == "peers":
            return (int(r.get("connections") or 0), str(r.get("name") or "").lower())
        if sort_key == "balance":
            return (float(r.get("total") or 0.0), str(r.get("name") or "").lower())
        if sort_key == "magnitude":
            return (float(r.get("magnitude") or 0.0), str(r.get("name") or "").lower())
        return (int(r.get("index") or 0),)

    rows.sort(key=_key, reverse=bool(reverse))
    return rows


def poll_fleet(cfg, timeout=6.0):
    """Poll all configured nodes concurrently and return `{entries, aggregate, timestamp}`."""
    nodes = list((cfg or {}).get("nodes") or [])
    if not nodes:
        return {"entries": [], "aggregate": aggregate_fleet([]), "timestamp": time.time()}

    workers = max(1, min(8, len(nodes)))
    results = [None] * len(nodes)
    per_node_timeout = max(2.0, min(float(timeout or 6.0), 12.0))

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="gridcoin-fleet") as pool:
        fut_map = {
            pool.submit(_poll_single_node, idx, dict(node), cfg, per_node_timeout): idx
            for idx, node in enumerate(nodes)
        }
        for fut in as_completed(fut_map):
            idx = fut_map[fut]
            node = nodes[idx]
            try:
                results[idx] = fut.result(timeout=per_node_timeout + 1.0)
            except Exception as exc:
                name = str(node.get("name") or node.get("host") or f"Node {idx + 1}")
                host = str(node.get("host") or "127.0.0.1")
                port = int(node.get("rpc_port") or 15715)
                is_t = str(node.get("network") or "mainnet").lower() in ("test", "testnet")
                results[idx] = _offline_entry(idx, node, name, host, port, is_t, redact_secrets(str(exc)))

    entries = [r for r in results if r is not None]
    return {
        "entries": entries,
        "aggregate": aggregate_fleet(entries),
        "timestamp": time.time(),
    }
