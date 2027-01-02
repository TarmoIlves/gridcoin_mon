"""Zero-dependency HTTP JSON-RPC client, block cache, and debug.log parser for gridcoinresearchd."""

import base64
import datetime
import http.client
import json
import os
import re
import sys
import threading
import time

from core import ssh_remote, ssh_tunnel
from core.config_manager import parse_gridcoin_conf_text, redact_secrets

LOG_FILTER_MODES = ("all", "warn_err", "error")
LOG_FILTER_LABELS = {
    "all": "All",
    "warn_err": "Warn + Error",
    "error": "Errors Only",
}

_AUTH_LOCK = threading.Lock()
_REMOTE_AUTH_CACHE = {}

_BLOCK_LOCK = threading.Lock()
_BLOCK_CACHE = {}
_MAX_CACHED_BLOCKS_PER_NODE = 200

_POLL_LOCK = threading.Lock()
_POLL_RESULTS_CACHE = {}

_LOG_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?)\s+(.*)$")
_ERR_RE = re.compile(r"\b(error|exception|fatal|failed|corruption|aborted|invalid block|dos|crash)\b", re.IGNORECASE)
_WARN_RE = re.compile(r"\b(warn|warning|misbehaving|orphan|timeout|stall|disconnect|banned|reorg|fallback)\b", re.IGNORECASE)
_OK_RE = re.compile(r"\b(staked|createnewblock|superblock|accepted|synced|connected|beacon|checkpoint)\b", re.IGNORECASE)


def clear_caches():
    """Purge cached remote credentials, block metadata, and poll results."""
    with _AUTH_LOCK:
        _REMOTE_AUTH_CACHE.clear()
    with _BLOCK_LOCK:
        _BLOCK_CACHE.clear()
    with _POLL_LOCK:
        _POLL_RESULTS_CACHE.clear()
    with _UNLOCK_HINT_LOCK:
        _UNLOCK_SCOPE_HINTS.clear()


_UNLOCK_HINT_LOCK = threading.Lock()
_UNLOCK_SCOPE_HINTS = {}  # _node_cache_key(node_cfg) -> "staking_only" | "full"


def remember_unlock_scope(node_cfg, scope):
    """Remember wallet unlock scope in memory for older daemons lacking `unlock_scope`."""
    key = _node_cache_key(node_cfg)
    with _UNLOCK_HINT_LOCK:
        if scope in ("staking_only", "full"):
            _UNLOCK_SCOPE_HINTS[key] = scope
        else:
            _UNLOCK_SCOPE_HINTS.pop(key, None)


def get_unlock_scope_hint(node_cfg):
    key = _node_cache_key(node_cfg)
    with _UNLOCK_HINT_LOCK:
        return _UNLOCK_SCOPE_HINTS.get(key)


def _node_cache_key(node_cfg):
    return (
        ssh_remote.strip_host_port(node_cfg.get("host") or "127.0.0.1").lower(),
        int(node_cfg.get("rpc_port") or 15715),
        str(node_cfg.get("network") or "mainnet").lower(),
        (node_cfg.get("data_dir") or "").strip(),
    )


def default_local_data_dir(network="mainnet", platform_name=None):
    plat = platform_name or sys.platform
    if plat == "win32":
        appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
        base = os.path.join(appdata, "GridcoinResearch")
    elif plat == "darwin":
        base = os.path.expanduser("~/Library/Application Support/GridcoinResearch")
    else:
        base = os.path.expanduser("~/.GridcoinResearch")
    if str(network or "").lower() == "testnet":
        return os.path.join(base, "testnet")
    return base


def resolve_local_data_dir(node_cfg):
    custom = (node_cfg.get("data_dir") or "").strip()
    if custom:
        return os.path.expanduser(custom)
    return default_local_data_dir(node_cfg.get("network", "mainnet"))


def resolve_local_data_dir_candidates(node_cfg):
    """Return ordered data dir candidates (handles shared datadir + testnet/ subdir)."""
    net = str(node_cfg.get("network") or "mainnet").strip().lower()
    want_test = net in ("test", "testnet")
    custom = (node_cfg.get("data_dir") or "").strip()
    if custom:
        c_exp = os.path.expanduser(custom)
        if want_test and os.path.basename(c_exp.rstrip("/\\")).lower() != "testnet":
            return [os.path.join(c_exp, "testnet"), c_exp]
        return [c_exp]
    root = default_local_data_dir("mainnet")
    if want_test:
        return [os.path.join(root, "testnet"), root]
    return [root]


def read_local_rpc_auth(node_cfg):
    """Read local .cookie or section-aware gridcoinresearch.conf (rpcuser/rpcpassword)."""
    net = str(node_cfg.get("network") or "mainnet").strip().lower()
    want_test = net in ("test", "testnet")
    dirs = resolve_local_data_dir_candidates(node_cfg)
    for d in dirs:
        cookie_path = os.path.join(d, ".cookie")
        if os.path.isfile(cookie_path):
            try:
                with open(cookie_path, "r", encoding="utf-8", errors="ignore") as f:
                    raw = f.read().strip()
                if ":" in raw:
                    u, p = raw.split(":", 1)
                    return u.strip(), p.strip(), ".cookie"
            except OSError:
                pass

    candidates = [os.path.join(d, "gridcoinresearch.conf") for d in dirs]
    if want_test:
        parent_conf = os.path.join(default_local_data_dir("mainnet"), "gridcoinresearch.conf")
        if parent_conf not in candidates:
            candidates.append(parent_conf)
        custom = (node_cfg.get("data_dir") or "").strip()
        if custom:
            c_parent = os.path.join(os.path.dirname(os.path.expanduser(custom).rstrip("/\\")), "gridcoinresearch.conf")
            if c_parent not in candidates:
                candidates.append(c_parent)

    for conf_path in candidates:
        if not os.path.isfile(conf_path):
            continue
        try:
            with open(conf_path, "r", encoding="utf-8", errors="ignore") as f:
                kv = parse_gridcoin_conf_text(f.read(), network=net)
        except OSError:
            continue
        user = kv.get("rpcuser", "")
        passwd = kv.get("rpcpassword", "")
        if user and passwd:
            return user, passwd, "gridcoinresearch.conf"

    raise ConnectionError(
        f"No .cookie or rpcpassword found in {dirs[0]} — ensure gridcoinresearchd is running"
    )


def resolve_rpc_auth(node_cfg, force_refresh=False, timeout=8.0):
    """Resolve (rpc_user, rpc_password, auth_source) without ever persisting remote cookies."""
    from core import demo_data
    if demo_data.is_demo_mode():
        return "demo", "demo", "Demo Simulation"
    cfg_user = (node_cfg.get("rpc_user") or "").strip()
    cfg_pass = str(node_cfg.get("rpc_password") or "")
    if cfg_user and cfg_pass:
        return cfg_user, cfg_pass, "config"

    if ssh_remote.is_local_host(node_cfg.get("host")):
        return read_local_rpc_auth(node_cfg)

    key = _node_cache_key(node_cfg)
    if not force_refresh:
        with _AUTH_LOCK:
            cached = _REMOTE_AUTH_CACHE.get(key)
        if cached:
            return cached

    auth = ssh_remote.fetch_remote_rpc_auth(node_cfg, timeout=timeout)
    with _AUTH_LOCK:
        _REMOTE_AUTH_CACHE[key] = auth
    return auth


class RpcAuthError(ConnectionError):
    """Raised when gridcoinresearchd rejects HTTP Basic auth (401)."""


class RpcMethodError(RuntimeError):
    """Raised when gridcoinresearchd returns a JSON-RPC error object."""

    def __init__(self, code, message):
        super().__init__(f"RPC error {code}: {message}")
        self.code = code
        self.rpc_message = message


def _http_json_rpc(host, port, user, passwd, payload_obj, timeout=6.0):
    """Send a single or batch JSON-RPC POST request strictly to loopback 127.0.0.1."""
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Direct non-loopback HTTP RPC is disallowed; use SSH tunnel")

    body = json.dumps(payload_obj).encode("utf-8")
    token = base64.b64encode(f"{user}:{passwd}".encode("utf-8")).decode("ascii")
    headers = {
        "Authorization": f"Basic {token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Connection": "close",
    }

    conn = http.client.HTTPConnection(host, int(port), timeout=float(timeout))
    try:
        conn.request("POST", "/", body=body, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        status = resp.status
    except (OSError, http.client.HTTPException) as exc:
        raise ConnectionError(f"RPC connection error: {redact_secrets(str(exc), [passwd])}")
    finally:
        try:
            conn.close()
        except Exception:
            pass

    if status == 401:
        raise RpcAuthError("RPC authentication failed (HTTP 401)")
    if status >= 400 and not raw.strip().startswith(("{", "[")):
        raise ConnectionError(f"RPC HTTP {status}: {redact_secrets(raw[:200], [passwd])}")

    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ConnectionError(f"Invalid JSON-RPC response: {exc}")


def rpc_call(node_cfg, method, params=None, timeout=6.0):
    """Call a single JSON-RPC method with automatic tunnel setup and 401 cookie refresh."""
    from core import demo_data
    if demo_data.is_demo_mode():
        return demo_data.demo_rpc_call(node_cfg, method, params)
    host, port = ssh_tunnel.resolve_rpc_endpoint(node_cfg, timeout=timeout)
    payload = {"jsonrpc": "1.0", "id": "gridcoin_mon", "method": method, "params": list(params or [])}

    for attempt in range(2):
        user, passwd, _src = resolve_rpc_auth(node_cfg, force_refresh=(attempt > 0), timeout=timeout)
        try:
            resp = _http_json_rpc(host, port, user, passwd, payload, timeout=timeout)
        except RpcAuthError:
            if attempt == 0 and not (node_cfg.get("rpc_user") and node_cfg.get("rpc_password")):
                continue
            raise
        if isinstance(resp, dict) and resp.get("error"):
            err = resp["error"]
            raise RpcMethodError(err.get("code", -1), str(err.get("message") or err))
        return resp.get("result") if isinstance(resp, dict) else resp


def rpc_batch(node_cfg, calls, timeout=6.0):
    """Execute multiple (method, params) calls in one JSON-RPC batch POST.

    Returns dict mapping index -> (result, error_str_or_none).
    Falls back cleanly if a daemon build does not support batching.
    """
    if not calls:
        return {}
    from core import demo_data
    if demo_data.is_demo_mode():
        return demo_data.demo_rpc_batch(node_cfg, calls)
    host, port = ssh_tunnel.resolve_rpc_endpoint(node_cfg, timeout=timeout)
    payload = [
        {"jsonrpc": "1.0", "id": idx, "method": m, "params": list(p or [])}
        for idx, (m, p) in enumerate(calls)
    ]

    resp = None
    batch_conn_err = None
    for attempt in range(2):
        user, passwd, _src = resolve_rpc_auth(node_cfg, force_refresh=(attempt > 0), timeout=timeout)
        try:
            resp = _http_json_rpc(host, port, user, passwd, payload, timeout=timeout)
            break
        except RpcAuthError:
            if attempt == 0 and not (node_cfg.get("rpc_user") and node_cfg.get("rpc_password")):
                continue
            raise
        except ConnectionError as exc:
            batch_conn_err = exc
            break

    out = {}
    if isinstance(resp, list):
        for item in resp:
            if not isinstance(item, dict):
                continue
            idx = item.get("id")
            if item.get("error"):
                err = item["error"]
                out[idx] = (None, str(err.get("message") if isinstance(err, dict) else err))
            else:
                out[idx] = (item.get("result"), None)
        return out

    if batch_conn_err is not None and "timed out" in str(batch_conn_err).lower():
        raise batch_conn_err

    # Fallback: single RPC calls (handles daemons that reject batch arrays)
    first_err = None
    for idx, (m, p) in enumerate(calls):
        try:
            out[idx] = (rpc_call(node_cfg, m, p, timeout=timeout), None)
        except Exception as exc:
            if idx == 0:
                first_err = exc
                break
            out[idx] = (None, str(exc))

    if first_err is not None:
        err_obj = first_err if isinstance(first_err, Exception) else batch_conn_err
        msg = str(err_obj)
        if not ssh_remote.is_local_host(node_cfg.get("host")) and (
            "104" in msg or "reset" in msg.lower() or "closed" in msg.lower()
        ):
            diag = ssh_remote.diagnose_remote_rpc(node_cfg, timeout=timeout)
            if diag:
                msg = f"{msg} — {diag}"
        raise ConnectionError(msg)
    return out


def classify_log_severity(line):
    """Classify a Gridcoin debug.log line into ('error' | 'warn' | 'ok' | 'info')."""
    if _ERR_RE.search(line):
        return "error"
    if _WARN_RE.search(line):
        return "warn"
    if _OK_RE.search(line):
        return "ok"
    return "info"


def parse_debug_log_lines(raw_lines, extra_secrets=None):
    """Parse raw debug.log lines into structured dicts matching EventLogPanel conventions."""
    parsed = []
    for raw in (raw_lines or []):
        safe = redact_secrets(raw, extra_secrets=extra_secrets).rstrip("\r\n")
        if not safe.strip():
            continue
        m = _LOG_TS_RE.match(safe)
        if m:
            ts_str = m.group(1).replace("T", " ").rstrip("Z")
            body = m.group(2).strip()
        else:
            ts_str = ""
            body = safe.strip()
        sev = classify_log_severity(body)
        parsed.append({
            "time": ts_str,
            "body": body,
            "severity": sev,
            "raw": safe,
        })
    return parsed


def filter_log_entries(entries, filter_mode="all", query=""):
    q = (query or "").strip().lower()
    out = []
    for e in (entries or []):
        sev = e.get("severity", "info")
        if filter_mode == "error" and sev != "error":
            continue
        if filter_mode == "warn_err" and sev not in ("warn", "error"):
            continue
        if q:
            hay = f"{e.get('time', '')} {e.get('body', '')}".lower()
            if q not in hay:
                continue
        out.append(e)
    return out


def format_log_text(entries):
    lines = []
    for e in (entries or []):
        tag = {"error": "[ERR]", "warn": "[WRN]", "ok": "[OK ]"}.get(e.get("severity"), "[INF]")
        ts = e.get("time") or ""
        body = e.get("body") or ""
        lines.append(f"{ts} {tag} {body}".strip())
    return "\n".join(lines)


def read_local_debug_log(node_cfg, max_lines=150):
    dirs = resolve_local_data_dir_candidates(node_cfg)
    log_path = next((os.path.join(d, "debug.log") for d in dirs if os.path.isfile(os.path.join(d, "debug.log"))), "")
    if not log_path:
        return []
    try:
        size = os.path.getsize(log_path)
        read_bytes = min(size, max(65536, int(max_lines) * 320))
        with open(log_path, "rb") as f:
            if size > read_bytes:
                f.seek(size - read_bytes)
            chunk = f.read().decode("utf-8", errors="replace")
        raw = chunk.splitlines()
        if size > read_bytes and raw:
            raw = raw[1:]
        return raw[-int(max_lines):]
    except OSError:
        return []


def get_debug_log(node_cfg, max_lines=150, timeout=8.0):
    """Fetch and parse the latest debug.log lines from local disk or remote SSH host."""
    from core import demo_data
    if demo_data.is_demo_mode():
        return demo_data.demo_log_entries(node_cfg)[-max(1, int(max_lines)):]
    if ssh_remote.is_local_host(node_cfg.get("host")):
        raw = read_local_debug_log(node_cfg, max_lines=max_lines)
    else:
        raw = ssh_remote.fetch_remote_debug_log(node_cfg, max_lines=max_lines, timeout=timeout)
    secrets = [node_cfg.get("rpc_password") or ""]
    return parse_debug_log_lines(raw, extra_secrets=secrets)


def fmt_duration(seconds):
    """Format seconds into compact human-readable duration (e.g. '4d 6h', '12m 30s')."""
    try:
        sec = int(round(float(seconds)))
    except (TypeError, ValueError):
        return "N/A"
    if sec < 0:
        return "N/A"
    if sec < 60:
        return f"{sec}s"
    mins, s = divmod(sec, 60)
    if mins < 60:
        return f"{mins}m {s:02d}s"
    hrs, m = divmod(mins, 60)
    if hrs < 24:
        return f"{hrs}h {m:02d}m"
    days, h = divmod(hrs, 24)
    if days < 365:
        return f"{days}d {h}h"
    yrs, d = divmod(days, 365)
    return f"{yrs}y {d}d"


def fmt_age(unix_ts, now=None):
    try:
        ts = float(unix_ts)
    except (TypeError, ValueError):
        return "-"
    if ts <= 0:
        return "-"
    ref = time.time() if now is None else float(now)
    diff = max(0, int(ref - ts))
    if diff < 60:
        return f"{diff}s ago"
    if diff < 3600:
        return f"{diff // 60}m ago"
    if diff < 86400:
        return f"{diff // 3600}h {(diff % 3600) // 60}m"
    return f"{diff // 86400}d {(diff % 86400) // 3600}h"


def fmt_timestamp(unix_ts):
    try:
        ts = float(unix_ts)
        if ts <= 0:
            return "-"
        return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return "-"


def fmt_grc(amount, decimals=2):
    try:
        val = float(amount)
    except (TypeError, ValueError):
        return "0.00"
    return f"{val:,.{decimals}f}"


def fmt_bytes(n_bytes):
    try:
        b = float(n_bytes)
    except (TypeError, ValueError):
        return "0 B"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(b) < 1024.0:
            return f"{b:.1f} {unit}" if unit != "B" else f"{int(b)} B"
        b /= 1024.0
    return f"{b:.1f} PB"


def _extract_block_entry(raw_blk):
    """Normalize a Gridcoin `getblock` JSON dict into a flat display/inspector dict."""
    if not isinstance(raw_blk, dict):
        return {}
    height = int(raw_blk.get("height") or 0)
    flags = str(raw_blk.get("flags") or "")
    claim = raw_blk.get("claim") if isinstance(raw_blk.get("claim"), dict) else {}
    q_hash = str(claim.get("quorum_hash") or "").strip("0")
    is_sb = bool(
        raw_blk.get("IsSuperBlock")
        or raw_blk.get("is_superblock")
        or ("superblock" in flags.lower())
        or raw_blk.get("superblock")
        or bool(q_hash)
    )
    cpid = str(
        claim.get("mining_id")
        or raw_blk.get("CPID")
        or raw_blk.get("cpid")
        or ""
    ).strip()
    if cpid.upper() in ("INVESTOR", "NONE", ""):
        cpid_disp = "Investor" if cpid.upper() == "INVESTOR" else "-"
    else:
        cpid_disp = cpid

    mag = claim.get("magnitude")
    if mag is None:
        mag = raw_blk.get("Magnitude")
    if mag is None:
        mag = raw_blk.get("magnitude")
    try:
        mag_val = float(mag) if mag is not None else 0.0
    except (TypeError, ValueError):
        mag_val = 0.0

    research_sub = claim.get("research_subsidy")
    if research_sub is None:
        research_sub = raw_blk.get("ResearchSubsidy")
    if research_sub is None:
        research_sub = raw_blk.get("research_subsidy", 0.0)
    try:
        research_val = float(research_sub or 0.0)
    except (TypeError, ValueError):
        research_val = 0.0

    if is_sb:
        btype = "Superblock"
    elif research_val > 0 or (cpid_disp not in ("-", "Investor")):
        btype = "PoS+Res"
    elif "proof-of-stake" in flags.lower() or "stake" in flags.lower() or not flags:
        btype = "PoS"
    else:
        btype = flags[:12]

    txs = raw_blk.get("tx")
    tx_count = len(txs) if isinstance(txs, list) else int(raw_blk.get("nTx") or 0)

    try:
        mint_val = float(raw_blk.get("mint") or 0.0)
    except (TypeError, ValueError):
        mint_val = 0.0
    try:
        diff_val = float(raw_blk.get("difficulty") or 0.0)
    except (TypeError, ValueError):
        diff_val = 0.0

    bhash = str(raw_blk.get("hash") or "")
    org = str(
        claim.get("organization")
        or raw_blk.get("organization")
        or raw_blk.get("org")
        or ""
    ).strip()
    client_ver = str(claim.get("client_version") or "").strip()
    return {
        "height": height,
        "time": int(raw_blk.get("time") or 0),
        "type": btype,
        "is_superblock": is_sb,
        "tx_count": tx_count,
        "difficulty": diff_val,
        "mint": mint_val,
        "research_subsidy": research_val,
        "cpid": cpid_disp,
        "magnitude": mag_val,
        "organization": org,
        "client_version": client_ver,
        "size": int(raw_blk.get("size") or 0),
        "version": raw_blk.get("version", ""),
        "confirmations": int(raw_blk.get("confirmations") or 0),
        "hash": bhash,
        "hash_short": (bhash[:10] + "…" + bhash[-6:]) if len(bhash) > 18 else bhash,
        "prev_hash": str(raw_blk.get("previousblockhash") or ""),
        "flags": flags,
        "raw": raw_blk,
    }


def get_recent_blocks(node_cfg, tip_height, count=25, timeout=6.0):
    """Fetch the most recent `count` blocks, caching immutable blocks in memory."""
    tip = int(tip_height or 0)
    if tip <= 0:
        return []
    n = max(1, min(100, int(count or 25)))
    start_h = max(0, tip - n + 1)
    heights = list(range(tip, start_h - 1, -1))
    nkey = _node_cache_key(node_cfg)

    with _BLOCK_LOCK:
        node_cache = _BLOCK_CACHE.setdefault(nkey, {})
        # Always re-fetch top 2 blocks in case of quick reorg / confirmation update
        missing = [h for h in heights if (h not in node_cache) or (tip - h < 2)]

    if missing:
        hash_res = rpc_batch(node_cfg, [("getblockhash", [h]) for h in missing], timeout=timeout)
        hashes_to_fetch = []
        for idx, h in enumerate(missing):
            bhash, err = hash_res.get(idx, (None, "missing"))
            if bhash and not err:
                hashes_to_fetch.append((h, bhash))

        if hashes_to_fetch:
            blk_res = rpc_batch(node_cfg, [("getblock", [bh]) for _h, bh in hashes_to_fetch], timeout=timeout)
            with _BLOCK_LOCK:
                node_cache = _BLOCK_CACHE.setdefault(nkey, {})
                for idx, (h, _bh) in enumerate(hashes_to_fetch):
                    raw_blk, err = blk_res.get(idx, (None, "missing"))
                    if isinstance(raw_blk, dict) and not err:
                        node_cache[h] = _extract_block_entry(raw_blk)
                if len(node_cache) > _MAX_CACHED_BLOCKS_PER_NODE:
                    keep_min = tip - _MAX_CACHED_BLOCKS_PER_NODE
                    for old_h in list(node_cache.keys()):
                        if old_h < keep_min:
                            node_cache.pop(old_h, None)

    with _BLOCK_LOCK:
        node_cache = _BLOCK_CACHE.get(nkey, {})
        return [dict(node_cache[h]) for h in heights if h in node_cache]


def normalize_transactions(raw_txs):
    """Normalize `listtransactions` output (newest first)."""
    out = []
    for tx in reversed(raw_txs or []):
        if not isinstance(tx, dict):
            continue
        cat = str(tx.get("category") or "").lower()
        gen = bool(tx.get("generated"))
        if cat == "generate" or (gen and cat in ("stake", "receive", "")):
            kind = "Staked"
        elif "stake" in cat:
            kind = "Staked"
        elif "immature" in cat:
            kind = "Immature"
        elif cat == "receive":
            kind = "Received"
        elif cat == "send":
            kind = "Sent"
        elif cat == "orphan":
            kind = "Orphan"
        else:
            kind = cat.title() or "Tx"

        try:
            amt = float(tx.get("amount") or 0.0)
        except (TypeError, ValueError):
            amt = 0.0
        txid = str(tx.get("txid") or "")
        out.append({
            "time": int(tx.get("time") or tx.get("timereceived") or 0),
            "type": kind,
            "category": cat,
            "amount": amt,
            "fee": float(tx.get("fee") or 0.0),
            "confirmations": int(tx.get("confirmations") or 0),
            "address": str(tx.get("address") or ""),
            "label": str(tx.get("label") or tx.get("account") or ""),
            "txid": txid,
            "txid_short": (txid[:10] + "…" + txid[-6:]) if len(txid) > 18 else txid,
            "blockhash": str(tx.get("blockhash") or ""),
            "raw": tx,
        })
    return out


def normalize_peers(raw_peers):
    """Normalize `getpeerinfo` output."""
    out = []
    for p in (raw_peers or []):
        if not isinstance(p, dict):
            continue
        ping_s = p.get("pingtime")
        ping_ms = round(float(ping_s) * 1000.0, 1) if isinstance(ping_s, (int, float)) else None
        subver = str(p.get("subver") or "").strip("/")
        out.append({
            "id": int(p.get("id") or 0),
            "addr": str(p.get("addr") or ""),
            "direction": "In" if p.get("inbound") else "Out",
            "inbound": bool(p.get("inbound")),
            "subver": subver or str(p.get("version") or ""),
            "ping_ms": ping_ms,
            "synced_blocks": int(p.get("synced_blocks") or p.get("startingheight") or 0),
            "starting_height": int(p.get("startingheight") or 0),
            "bytes_sent": int(p.get("bytessent") or 0),
            "bytes_recv": int(p.get("bytesrecv") or 0),
            "conntime": int(p.get("conntime") or 0),
            "banscore": int(p.get("banscore") or 0),
            "raw": p,
        })
    return out


def _norm_proj_key(name):
    return re.sub(r"[^a-z0-9]+", "", str(name or "").strip().lower())


def normalize_research_data(superblock_age, explain_mag, projects_map):
    """Merge superblockage, explainmagnitude, and listprojects into a unified Research view dict."""
    sb = superblock_age if isinstance(superblock_age, dict) else {}
    sb_age = sb.get("Superblock Age")
    sb_info = {
        "age_sec": int(sb_age) if isinstance(sb_age, (int, float)) else None,
        "age_str": fmt_duration(sb_age) if isinstance(sb_age, (int, float)) else "N/A",
        "timestamp": str(sb.get("Superblock Timestamp") or "-"),
        "height": int(sb.get("Superblock Block Number") or 0),
        "pending_height": int(sb.get("Pending Superblock Height") or 0),
    }

    mag_by_norm = {}
    total_rac = 0.0
    total_mag = 0.0
    for item in (explain_mag if isinstance(explain_mag, list) else []):
        if not isinstance(item, dict):
            continue
        pname = str(item.get("project") or "").strip()
        if not pname:
            continue
        rac = float(item.get("rac") or 0.0)
        mag = float(item.get("magnitude") or 0.0)
        if pname.lower() == "total":
            total_rac = rac
            total_mag = mag
            continue
        nkey = _norm_proj_key(pname)
        if nkey:
            mag_by_norm[nkey] = {"name": pname, "rac": rac, "magnitude": mag}

    if total_mag <= 0.0 and mag_by_norm:
        total_mag = sum(v["magnitude"] for v in mag_by_norm.values())
    if total_rac <= 0.0 and mag_by_norm:
        total_rac = sum(v["rac"] for v in mag_by_norm.values())

    projects = []
    matched_mag_keys = set()
    seen_display_keys = {}
    if isinstance(projects_map, dict):
        for key, info in projects_map.items():
            if not isinstance(info, dict):
                continue
            status = str(info.get("status") or "Active")
            st_low = status.lower()
            # Filter out historical Deleted / Removed whitelist entries
            if any(tok in st_low for tok in ("deleted", "removed")):
                continue

            disp_name = str(info.get("display_name") or key).strip()
            k_norm = _norm_proj_key(key)
            d_norm = _norm_proj_key(disp_name)
            m = mag_by_norm.get(k_norm) or mag_by_norm.get(d_norm) or {}
            if k_norm in mag_by_norm:
                matched_mag_keys.add(k_norm)
            if d_norm in mag_by_norm:
                matched_mag_keys.add(d_norm)

            rac = float(m.get("rac") or 0.0)
            mag = float(m.get("magnitude") or 0.0)
            share = (mag / total_mag * 100.0) if total_mag > 0 else 0.0
            entry = {
                "name": str(key),
                "display_name": disp_name,
                "status": status,
                "rac": rac,
                "magnitude": mag,
                "share_pct": share,
                "url": str(info.get("display_url") or info.get("url") or ""),
                "raw": {**info, "your_rac": rac, "your_magnitude": mag},
            }

            # Deduplicate if an older alias shares the same normalized display name
            dedup_key = d_norm or k_norm
            prev_idx = seen_display_keys.get(dedup_key)
            if prev_idx is not None:
                prev = projects[prev_idx]
                prev_active = "grey" not in prev["status"].lower()
                cur_active = "grey" not in st_low
                if (cur_active and not prev_active) or (entry["magnitude"] > prev["magnitude"]):
                    projects[prev_idx] = entry
            else:
                seen_display_keys[dedup_key] = len(projects)
                projects.append(entry)

    # Include any projects from explainmagnitude not present in listprojects
    for nkey, m in mag_by_norm.items():
        if nkey in matched_mag_keys:
            continue
        mag = m["magnitude"]
        share = (mag / total_mag * 100.0) if total_mag > 0 else 0.0
        projects.append({
            "name": m["name"],
            "display_name": m["name"],
            "status": "Active",
            "rac": m["rac"],
            "magnitude": mag,
            "share_pct": share,
            "url": "",
            "raw": m,
        })

    projects.sort(key=lambda p: (-p["magnitude"], -p["rac"], p["display_name"].lower()))
    active_cnt = sum(1 for p in projects if "grey" not in p["status"].lower())
    earning_cnt = sum(1 for p in projects if p["magnitude"] > 0)
    return {
        "superblock": sb_info,
        "total_rac": total_rac,
        "total_magnitude": total_mag,
        "active_project_count": active_cnt,
        "earning_project_count": earning_cnt,
        "projects": projects,
    }


def _parse_hr_date(date_str):
    """Parse Gridcoin TimestampToHRDate ('MM-DD-YYYY HH:MM:SS' or ISO) into unix ts for sorting."""
    s = str(date_str or "").strip()
    if not s or s == "-":
        return 0.0
    for fmt in ("%m-%d-%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%m-%d-%Y"):
        try:
            return datetime.datetime.strptime(s, fmt).timestamp()
        except ValueError:
            continue
    return 0.0


def normalize_polls(raw_polls):
    """Normalize `listpolls` output (newest expiration first) with countdown & quorum metadata."""
    from core import poll_utils

    out = []
    now_ts = time.time()
    for p in (raw_polls if isinstance(raw_polls, list) else []):
        if not isinstance(p, dict):
            continue
        pid = str(p.get("id") or "").strip()
        resp_type = str(p.get("response_type") or "Single Choice")
        choices = []
        for ch in (p.get("choices") or []):
            if isinstance(ch, dict):
                choices.append({"id": int(ch.get("id") or 0), "label": str(ch.get("label") or "")})
        exp_str = str(p.get("expiration") or "-")
        exp_ts = _parse_hr_date(exp_str)
        is_exp = bool(p.get("expired")) or (exp_ts > 0 and exp_ts < now_ts)
        cd_short, cd_detail, cd_sev = poll_utils.format_poll_countdown(exp_ts, now_ts=now_ts, expired=is_exp)
        ptype = str(p.get("poll_type") or "")
        out.append({
            "id": pid,
            "id_short": (pid[:10] + "…" + pid[-6:]) if len(pid) > 18 else pid,
            "title": str(p.get("title") or "(untitled poll)"),
            "question": str(p.get("question") or ""),
            "url": str(p.get("url") or ""),
            "poll_type": ptype,
            "weight_type": str(p.get("weight_type") or ""),
            "response_type": resp_type,
            "is_multi": "multiple" in resp_type.lower(),
            "duration_days": int(p.get("duration_days") or 0),
            "expiration": exp_str,
            "expiration_ts": exp_ts,
            "countdown_short": cd_short,
            "countdown_detail": cd_detail,
            "countdown_severity": cd_sev,
            "timestamp": str(p.get("timestamp") or "-"),
            "votes": int(p.get("votes") or 0),
            "choices": choices,
            "expired": is_exp,
            "top_choice": "",
            "validated": None,
            "vote_percent_avw": None,
            "quorum": poll_utils.assess_poll_quorum(ptype, None, validated=None, expired=is_exp),
            "voted": False,
            "voted_choices": [],
            "result_summary": "",
            "raw": p,
        })
    out.sort(key=lambda item: item.get("expiration_ts", 0.0), reverse=True)
    return out


def apply_poll_result_to_entry(poll_entry, res, node_cfg=None):
    """Enrich a normalized poll entry with winner, AVW % quorum, countdown & voted status."""
    from core import poll_utils

    if not isinstance(res, dict):
        return poll_entry
    expired = bool(res.get("poll_expired"))
    top = str(res.get("top_choice") or "").strip()
    validated = res.get("poll_results_validated")
    avw = res.get("vote_percent_avw")
    votes = res.get("votes")
    if isinstance(votes, int):
        poll_entry["votes"] = votes
    poll_entry["expired"] = expired
    poll_entry["top_choice"] = top
    poll_entry["validated"] = validated
    poll_entry["vote_percent_avw"] = float(avw) if isinstance(avw, (int, float)) else None

    cd_short, cd_detail, cd_sev = poll_utils.format_poll_countdown(
        poll_entry.get("expiration_ts", 0.0), expired=expired
    )
    poll_entry["countdown_short"] = cd_short
    poll_entry["countdown_detail"] = cd_detail
    poll_entry["countdown_severity"] = cd_sev
    poll_entry["quorum"] = poll_utils.assess_poll_quorum(
        poll_entry.get("poll_type", ""), poll_entry["vote_percent_avw"], validated=validated, expired=expired
    )
    v_info = poll_utils.detect_poll_voted(node_cfg, poll_entry.get("id"), results=res)
    if v_info["voted"]:
        poll_entry["voted"] = True
        poll_entry["voted_choices"] = v_info["choices"]

    avw_tag = f" ({float(avw):.0f}%)" if isinstance(avw, (int, float)) else ""
    if expired:
        if validated is False:
            poll_entry["result_summary"] = f"No quorum ({top})" if top else "No quorum"
        elif top:
            poll_entry["result_summary"] = f"✓ {top}{avw_tag}"
        else:
            poll_entry["result_summary"] = "No votes"
    else:
        poll_entry["result_summary"] = f"▸ {top}{avw_tag}" if top else "Active"
    return poll_entry


def enrich_polls_with_results(node_cfg, polls, max_fetch=15, chunk_size=5, time_budget=2.5, timeout=4.0):
    """Incrementally batch-fetch `getpollresults` without ever stalling or failing poll listing."""
    if not polls:
        return polls
    nkey = _node_cache_key(node_cfg)
    to_fetch = []
    with _POLL_LOCK:
        cache = _POLL_RESULTS_CACHE.setdefault(nkey, {})
        for p in polls:
            pid = p.get("id")
            if not pid:
                continue
            cached = cache.get(pid)
            if cached and cached.get("poll_expired"):
                apply_poll_result_to_entry(p, cached, node_cfg=node_cfg)
            elif len(to_fetch) < max_fetch:
                to_fetch.append(p)

    deadline = time.monotonic() + float(time_budget)
    for start in range(0, len(to_fetch), max(1, int(chunk_size))):
        if time.monotonic() >= deadline:
            break
        chunk = to_fetch[start:start + chunk_size]
        calls = [("getpollresults", [p["id"]]) for p in chunk]
        rem_t = max(1.5, min(float(timeout), deadline - time.monotonic() + 1.0))
        try:
            batch_res = rpc_batch(node_cfg, calls, timeout=rem_t)
        except Exception:
            break
        with _POLL_LOCK:
            cache = _POLL_RESULTS_CACHE.setdefault(nkey, {})
            for idx, p in enumerate(chunk):
                res, err = batch_res.get(idx, (None, "missing"))
                if isinstance(res, dict) and not err:
                    apply_poll_result_to_entry(p, res, node_cfg=node_cfg)
                    if res.get("poll_expired"):
                        cache[p["id"]] = res

    from core import poll_utils

    now_ts = time.time()
    for p in polls:
        v_info = poll_utils.detect_poll_voted(node_cfg, p.get("id"))
        if v_info["voted"]:
            p["voted"] = True
            p["voted_choices"] = v_info["choices"]
        if not p.get("result_summary"):
            exp_ts = p.get("expiration_ts", 0.0)
            if exp_ts > 0 and exp_ts < now_ts:
                p["expired"] = True
                p["result_summary"] = "Finished (click Results)"

    active_p = [p for p in polls if not p.get("expired")]
    finished_p = [p for p in polls if p.get("expired")]
    active_p.sort(key=lambda item: item.get("expiration_ts", 0.0), reverse=True)
    finished_p.sort(key=lambda item: item.get("expiration_ts", 0.0), reverse=True)
    return active_p + finished_p


def get_poll_results(node_cfg, poll_id, timeout=8.0):
    """Fetch detailed results for a single poll (`getpollresults`)."""
    pid = (poll_id or "").strip()
    if not pid:
        return None, "Missing poll ID."
    try:
        res = rpc_call(node_cfg, "getpollresults", [pid], timeout=timeout)
        return (res if isinstance(res, dict) else {"result": res}), ""
    except Exception as exc:
        return None, redact_secrets(str(exc))


POLL_TYPES = (
    "survey",
    "development",
    "marketing",
    "outreach",
    "community",
    "management",
    "project",
    "governance",
)
POLL_WEIGHT_TYPES = (
    (1, "Balance"),
    (2, "Magnitude + Balance"),
)
POLL_RESPONSE_TYPES = (
    (1, "Yes / No / Abstain"),
    (2, "Single Choice"),
    (3, "Multiple Choice"),
)


def create_poll(
    node_cfg,
    poll_type,
    title,
    duration_days,
    question,
    answers="",
    weight_type=2,
    response_type=1,
    url="",
    required_fields="",
    fee_outpoint="",
    timeout=15.0,
):
    """Create and broadcast a Gridcoin network poll via `addpoll` (Poll v2/v3 RPC spec).

    Exact Gridcoin `src/rpc/voting.cpp` positional arguments:
      addpoll <type> <title> <days> <question> <answers> <weighttype> <responsetype> <url>
              [required_fields] [fee_outpoint]
    Note: Requires >= 100,000 GRC balance, costs 50 GRC, and requires a fully unlocked wallet.
    """
    ptype = str(poll_type or "").strip().lower()
    if ptype not in POLL_TYPES:
        return False, f"Invalid poll type '{ptype}'. Valid: {', '.join(POLL_TYPES)}"
    t_str = str(title or "").strip()
    if not t_str:
        return False, "Poll title cannot be empty."
    q_str = str(question or "").strip()
    if not q_str:
        return False, "Poll question cannot be empty."
    u_str = str(url or "").strip()
    if not u_str:
        return False, "Discussion URL cannot be empty."
    try:
        days = int(duration_days)
    except (TypeError, ValueError):
        return False, "Duration (days) must be an integer."
    if days < 7 or days > 180:
        return False, "Duration must be between 7 and 180 days."
    try:
        wtype = int(weight_type)
        rtype = int(response_type)
    except (TypeError, ValueError):
        return False, "Weight type and response type must be integers."
    if wtype not in (1, 2):
        return False, "Weight type must be 1 (Balance) or 2 (Magnitude + Balance)."
    if rtype not in (1, 2, 3):
        return False, "Response type must be 1 (Yes/No/Abstain), 2 (Single Choice), or 3 (Multiple Choice)."

    ans_str = "" if rtype == 1 else str(answers or "").strip()
    if rtype != 1:
        parts = [p for p in ans_str.split(";") if p.strip()]
        if len(parts) < 2:
            return False, "Provide at least 2 semicolon-separated choices (e.g. Option A;Option B)."

    req_str = str(required_fields or "").strip()
    fee_op = str(fee_outpoint or "").strip()
    params = [ptype, t_str, days, q_str, ans_str, wtype, rtype, u_str]
    if fee_op:
        params.append(req_str)
        params.append(fee_op)
    elif req_str:
        params.append(req_str)

    try:
        res = rpc_call(node_cfg, "addpoll", params, timeout=timeout)
        return True, res
    except Exception as exc:
        return False, redact_secrets(str(exc))


def vote_poll(node_cfg, poll_id, choice_ids, timeout=12.0):
    """Cast a vote on an active poll via `votebyid(poll_id, choice_id...)`."""
    pid = (poll_id or "").strip()
    if not pid:
        return False, "Missing poll ID."
    ids = []
    for cid in (choice_ids or []):
        try:
            ids.append(int(cid))
        except (TypeError, ValueError):
            return False, f"Invalid choice ID: {cid}"
    if not ids:
        return False, "Select at least one choice to vote."
    try:
        res = rpc_call(node_cfg, "votebyid", [pid] + ids, timeout=timeout)
        from core import poll_utils

        poll_utils.mark_poll_voted(node_cfg, pid, ids)
        return True, res
    except Exception as exc:
        return False, redact_secrets(str(exc))


def _build_summary(chain_info, wallet_info, staking_info, net_info, mining_info, beacon_info, unlock_scope_hint=None):
    """Combine Gridcoin RPC dicts into a clean, resilient summary structure."""
    ci = chain_info if isinstance(chain_info, dict) else {}
    wi = wallet_info if isinstance(wallet_info, dict) else {}
    si = staking_info if isinstance(staking_info, dict) else {}
    ni = net_info if isinstance(net_info, dict) else {}
    mi = mining_info if isinstance(mining_info, dict) else {}
    bi = beacon_info if isinstance(beacon_info, dict) else {}

    blocks = int(ci.get("blocks") or 0)
    headers = int(ci.get("headers") or blocks)
    ver_prog = float(ci.get("verificationprogress") or (1.0 if blocks > 0 else 0.0))
    sync_pct = max(0.0, min(100.0, ver_prog * 100.0))
    ibd = bool(ci.get("initialblockdownload")) or (headers > 0 and (headers - blocks) > 5)

    balance = float(wi.get("balance") or 0.0)
    stake = float(wi.get("stake") or si.get("stake") or 0.0)
    unconfirmed = float(wi.get("unconfirmed_balance") or 0.0)
    immature = float(wi.get("immature_balance") or 0.0)
    total = balance + stake + unconfirmed + immature

    # Wallet lock state: Gridcoin omits `unlocked_until` when wallet is unencrypted;
    # 0 = locked, >0 = unlocked until timestamp. Newer Gridcoin (>=5.5/dev) reports
    # exact `unlock_scope` ("locked" | "staking_only" | "full") in getwalletinfo.
    unlocked_until = wi.get("unlocked_until")
    unlocked_until_ts = 0
    lock_scope_known = True
    if unlocked_until is None:
        lock_state = "unencrypted"
        lock_label = "Unencrypted"
    elif int(unlocked_until or 0) == 0:
        lock_state = "locked"
        lock_label = "Locked"
    else:
        unlocked_until_ts = int(unlocked_until or 0)
        raw_scope = str(wi.get("unlock_scope") or "").strip().lower()
        if raw_scope == "staking_only":
            lock_state = "staking"
            lock_label = "Staking Only"
        elif raw_scope == "full":
            lock_state = "unlocked"
            lock_label = "Unlocked (Full)"
        elif raw_scope == "locked":
            lock_state = "locked"
            lock_label = "Locked"
        elif wi.get("staking_only") is not None or si.get("staking_only") is not None:
            if bool(wi.get("staking_only") or si.get("staking_only")):
                lock_state = "staking"
                lock_label = "Staking Only"
            else:
                lock_state = "unlocked"
                lock_label = "Unlocked (Full)"
        elif unlock_scope_hint == "staking_only":
            lock_state = "staking"
            lock_label = "Staking Only"
        elif unlock_scope_hint == "full":
            lock_state = "unlocked"
            lock_label = "Unlocked (Full)"
        else:
            # Older daemon without `unlock_scope` unlocked externally: do not falsely claim Full Unlock
            lock_state = "unlocked"
            lock_label = "Unlocked"
            lock_scope_known = False

    staking_active = bool(si.get("staking"))
    staking_enabled = bool(si.get("enabled", True))
    staking_reason = ""
    if not staking_active:
        staking_reason = str(
            si.get("mining-error")
            or si.get("reason-not-staking")
            or si.get("errors")
            or ("Wallet locked" if lock_state == "locked" else "Not staking")
        ).strip()

    diff_raw = si.get("difficulty")
    if isinstance(diff_raw, dict):
        difficulty = float(
            diff_raw.get("current")
            or diff_raw.get("proof-of-stake")
            or diff_raw.get("target")
            or 0.0
        )
    elif diff_raw is not None:
        difficulty = float(diff_raw or 0.0)
    else:
        c_diff = ci.get("difficulty")
        difficulty = float(
            (c_diff.get("current") or c_diff.get("proof-of-stake") or 0.0)
            if isinstance(c_diff, dict) else (c_diff or 0.0)
        )

    sw = si.get("stakeweight")
    if isinstance(sw, dict):
        if sw.get("valuesum") is not None and si.get("netstakingGRCvalue") is not None:
            weight = float(sw.get("valuesum") or 0.0)
            net_weight = float(si.get("netstakingGRCvalue") or 0.0)
        else:
            weight = float(sw.get("combined") or sw.get("valuesum") or sw.get("legacy") or 0.0)
            net_weight = float(si.get("netstakeweight") or 0.0)
    else:
        weight = float(si.get("weight") or 0.0)
        net_weight = float(si.get("netstakeweight") or 0.0)
    expected_time = si.get("expectedtime")

    # Research fields (Gridcoin 5.4 / 5.5 getstakinginfo & getmininginfo)
    def _pick_float(*vals):
        for v in vals:
            if v is not None and v != "":
                try:
                    return float(v)
                except (TypeError, ValueError):
                    continue
        return 0.0

    cpid = str(
        si.get("CPID") or si.get("cpid")
        or mi.get("CPID") or mi.get("cpid")
        or bi.get("cpid")
        or "INVESTOR"
    ).strip()
    magnitude = _pick_float(
        si.get("current_magnitude"),
        mi.get("current_magnitude"),
        si.get("magnitude"),
        si.get("Magnitude"),
        mi.get("magnitude"),
        mi.get("Magnitude"),
        bi.get("magnitude"),
    )
    pending_reward = _pick_float(
        si.get("BoincRewardPending"),
        mi.get("BoincRewardPending"),
        si.get("pending_reward"),
        mi.get("pending_reward"),
        mi.get("PendingReward"),
        si.get("research_subsidy"),
    )

    researcher_status = str(si.get("researcher_status") or mi.get("researcher_status") or "").strip()
    beacon_status = "None"
    beacon_age_days = None
    beacon_days_left = None
    if bi:
        active_b = bi.get("active")
        pending_b = bi.get("pending")
        if isinstance(active_b, list) and active_b:
            beacon_status = "Active"
            first = active_b[0] if isinstance(active_b[0], dict) else {}
            if first.get("age") is not None:
                try:
                    age_v = float(first.get("age"))
                    age_d = (age_v / 86400.0) if age_v > 365.0 else age_v
                    beacon_age_days = round(age_d, 1)
                    beacon_days_left = round(180.0 - age_d, 1)
                except (TypeError, ValueError):
                    beacon_age_days = first.get("age")
            elif first.get("timestamp") is not None:
                try:
                    ts_b = float(first["timestamp"])
                    if ts_b > 0:
                        beacon_days_left = round(180.0 - max(0.0, (time.time() - ts_b) / 86400.0), 1)
                except (TypeError, ValueError):
                    pass
        elif isinstance(active_b, dict) and active_b:
            beacon_status = "Active"
        elif pending_b:
            beacon_status = "Pending"
        elif bi.get("status"):
            beacon_status = str(bi.get("status"))
        elif researcher_status:
            beacon_status = researcher_status
        elif cpid.upper() == "INVESTOR":
            beacon_status = "Investor"
    elif researcher_status:
        beacon_status = researcher_status
    elif cpid.upper() == "INVESTOR":
        beacon_status = "Investor"

    chain_name = str(ci.get("chain") or "main").strip()
    is_testnet = chain_name.lower() in ("test", "testnet")
    raw_client = str(ni.get("subversion") or ni.get("version") or "").strip().strip("/")
    return {
        "chain": chain_name,
        "is_testnet": is_testnet,
        "blocks": blocks,
        "headers": headers,
        "sync_pct": sync_pct,
        "syncing": ibd,
        "bestblockhash": str(ci.get("bestblockhash") or ""),
        "connections": int(ni.get("connections") or 0),
        "subversion": raw_client,
        "version": ni.get("version", ""),
        "protocolversion": int(ni.get("protocolversion") or 0),
        "timeoffset": int(ni.get("timeoffset") or 0),
        "walletversion": int(wi.get("walletversion") or 0),
        "keypoolsize": int(wi.get("keypoolsize") or 0),
        "paytxfee": float(wi.get("paytxfee") or ni.get("paytxfee") or 0.0),
        "balance": balance,
        "stake": stake,
        "unconfirmed": unconfirmed,
        "immature": immature,
        "total": total,
        "pending_reward": pending_reward,
        "txcount": int(wi.get("txcount") or 0),
        "lock_state": lock_state,
        "lock_label": lock_label,
        "lock_scope_known": lock_scope_known,
        "unlocked_until": unlocked_until_ts,
        "staking": staking_active,
        "staking_enabled": staking_enabled,
        "staking_reason": staking_reason,
        "difficulty": difficulty,
        "weight": weight,
        "net_weight": net_weight,
        "expected_time": expected_time,
        "cpid": cpid,
        "magnitude": magnitude,
        "beacon_status": beacon_status,
        "beacon_age": beacon_age_days,
        "beacon_days_left": beacon_days_left,
        "uptime": None,
        "uptime_str": "",
        "auth_source": "",
        "warnings": str(ci.get("warnings") or ni.get("errors") or ni.get("warnings") or "").strip(),
    }


def get_daemon_info(node_cfg, timeout=6.0):
    """Fetch comprehensive backend daemon diagnostics (Daemon Info inspector)."""
    calls = [
        ("getnetworkinfo", []),
        ("getblockchaininfo", []),
        ("getwalletinfo", []),
        ("superblockage", []),
        ("getnettotals", []),
        ("getpeerinfo", []),
        ("getclockstats", []),
    ]
    res = rpc_batch(node_cfg, calls, timeout=timeout)
    ni, _ = res.get(0, ({}, None))
    ci, _ = res.get(1, ({}, None))
    wi, _ = res.get(2, ({}, None))
    sb, _ = res.get(3, ({}, None))
    nt, _ = res.get(4, ({}, None))
    peers, _ = res.get(5, ([], None))
    clk, clk_err = res.get(6, (None, "unsupported"))

    ni = ni if isinstance(ni, dict) else {}
    ci = ci if isinstance(ci, dict) else {}
    wi = wi if isinstance(wi, dict) else {}
    sb = sb if isinstance(sb, dict) else {}
    nt = nt if isinstance(nt, dict) else {}
    peers = peers if isinstance(peers, list) else []
    clock_stats = None
    if isinstance(clk, dict) and not clk_err and ("time_quorum" in clk or "peer_median" in clk):
        clock_stats = {
            "time_quorum": bool(clk.get("time_quorum")),
            "peer_median": int(clk.get("peer_median") or 0),
            "offset": int(clk.get("offset") or 0),
            "blocks_seen": int(clk.get("blocks_seen") or 0),
            "lead_over_16": int(clk.get("lead_over_16") or 0),
            "lead_over_32": int(clk.get("lead_over_32") or 0),
            "lead_over_48": int(clk.get("lead_over_48") or 0),
            "lead_over_128": int(clk.get("lead_over_128") or 0),
        }

    inbound = sum(1 for p in peers if isinstance(p, dict) and p.get("inbound"))
    outbound = sum(1 for p in peers if isinstance(p, dict) and not p.get("inbound"))

    auth_src = ""
    try:
        _u, _p, auth_src = resolve_rpc_auth(node_cfg, timeout=timeout)
    except Exception:
        pass

    host = (node_cfg.get("host") or "127.0.0.1").strip()
    port = int(node_cfg.get("rpc_port") or 15715)
    if ssh_remote.is_local_host(host):
        transport = f"Local Loopback HTTP RPC (127.0.0.1:{port})"
    elif node_cfg.get("ssh_jump"):
        transport = f"Encrypted SSH Tunnel via Jump ({node_cfg.get('ssh_jump')}) -> {host}:{port}"
    else:
        transport = f"Encrypted OpenSSH Tunnel -> {host}:{port}"

    chain_name = str(ci.get("chain") or node_cfg.get("network") or "main").strip()
    is_testnet = chain_name.lower() in ("test", "testnet")
    sb_age = sb.get("Superblock Age")
    raw_client = str(ni.get("subversion") or ni.get("version") or "").strip().strip("/")
    timeoffset = int(ni.get("timeoffset") or 0)

    return {
        "node_name": node_cfg.get("name") or host,
        "subversion": raw_client,
        "version": ni.get("version", ""),
        "protocolversion": int(ni.get("protocolversion") or 0),
        "timeoffset": timeoffset,
        "external_ip": str(ni.get("ip") or ""),
        "chain": chain_name,
        "is_testnet": is_testnet,
        "blocks": int(ci.get("blocks") or 0),
        "headers": int(ci.get("headers") or ci.get("blocks") or 0),
        "sync_pct": round(float(ci.get("verificationprogress") or 1.0) * 100.0, 2),
        "initialblockdownload": bool(ci.get("initialblockdownload", False)),
        "superblock_height": int(sb.get("Superblock Block Number") or 0),
        "superblock_age_str": fmt_duration(sb_age) if isinstance(sb_age, (int, float)) else "N/A",
        "transport": transport,
        "auth_source": auth_src or "unknown",
        "connections": int(ni.get("connections") or len(peers)),
        "inbound_peers": inbound,
        "outbound_peers": outbound,
        "localservices": str(ni.get("localservices") or ""),
        "relayfee": float(ni.get("relayfee") or 0.0),
        "bytes_recv": int(nt.get("totalbytesrecv") or 0),
        "bytes_sent": int(nt.get("totalbytessent") or 0),
        "walletversion": int(wi.get("walletversion") or 0),
        "txcount": int(wi.get("txcount") or 0),
        "keypoolsize": int(wi.get("keypoolsize") or 0),
        "paytxfee": float(wi.get("paytxfee") or ni.get("paytxfee") or 0.0),
        "unlocked_until": wi.get("unlocked_until"),
        "clock_stats": clock_stats,
        "warnings": str(ci.get("warnings") or ni.get("errors") or ni.get("warnings") or "").strip(),
    }


def poll_node_snapshot(
    node_cfg,
    block_count=25,
    tx_count=40,
    log_buffer_lines=150,
    fetch_log=True,
    active_tab="blocks",
    polls_show_finished=False,
    timeout=6.0,
):
    """Fetch a complete live snapshot of a Gridcoin daemon (via loopback or encrypted SSH tunnel)."""
    core_calls = [
        ("getblockchaininfo", []),
        ("getwalletinfo", []),
        ("getstakinginfo", []),
        ("getnetworkinfo", []),
        ("getmininginfo", []),
        ("beaconstatus", []),
    ]
    tab_base = len(core_calls)
    if active_tab == "transactions":
        fetch_tx_n = max(200, int(tx_count or 40))
        core_calls.append(("listtransactions", ["*", fetch_tx_n, 0, True]))
    elif active_tab == "peers":
        core_calls.append(("getpeerinfo", []))
    elif active_tab == "research":
        core_calls.append(("superblockage", []))
        core_calls.append(("explainmagnitude", []))
        core_calls.append(("listprojects", [True]))
        core_calls.append(("listsidestakes", ["all"]))
    elif active_tab == "polls":
        core_calls.append(("listpolls", [bool(polls_show_finished)]))

    rpc_err = ""
    auth_req = False
    res = {}
    try:
        res = rpc_batch(node_cfg, core_calls, timeout=timeout)
    except PermissionError as exc:
        raise exc
    except Exception as exc:
        rpc_err = str(exc)

    log_entries = []
    log_error = ""
    if fetch_log:
        try:
            log_entries = get_debug_log(node_cfg, max_lines=log_buffer_lines, timeout=timeout)
        except PermissionError:
            if not rpc_err:
                raise
        except Exception as exc:
            log_error = str(exc)

    if rpc_err:
        return {
            "online": False,
            "error": rpc_err,
            "auth_required": auth_req,
            "summary": {},
            "blocks": [],
            "transactions": [],
            "peers": [],
            "research": {},
            "polls": [],
            "log_entries": log_entries,
            "log_error": log_error,
            "timestamp": time.time(),
        }

    chain_info, chain_err = res.get(0, (None, "No response"))
    if chain_info is None:
        return {
            "online": False,
            "error": chain_err or "Unable to reach gridcoinresearchd RPC",
            "auth_required": False,
            "summary": {},
            "blocks": [],
            "transactions": [],
            "peers": [],
            "research": {},
            "polls": [],
            "log_entries": log_entries,
            "log_error": log_error,
            "timestamp": time.time(),
        }

    wallet_info, _ = res.get(1, ({}, None))
    staking_info, _ = res.get(2, ({}, None))
    net_info, _ = res.get(3, ({}, None))
    mining_info, _ = res.get(4, ({}, None))
    beacon_info, _ = res.get(5, ({}, None))

    scope_hint = get_unlock_scope_hint(node_cfg)
    summary = _build_summary(
        chain_info, wallet_info, staking_info, net_info, mining_info, beacon_info, unlock_scope_hint=scope_hint
    )
    if summary.get("lock_state") in ("locked", "unencrypted"):
        remember_unlock_scope(node_cfg, None)
    try:
        _u, _p, auth_src = resolve_rpc_auth(node_cfg, timeout=timeout)
        summary["auth_source"] = auth_src
    except Exception:
        pass

    blocks = []
    txs = []
    earnings = {}
    peers = []
    research = {}
    polls = []
    if active_tab == "blocks":
        blocks = get_recent_blocks(node_cfg, summary["blocks"], count=block_count, timeout=timeout)
    elif active_tab == "transactions":
        from core import earnings as earnings_mod
        raw_txs, _ = res.get(tab_base, ([], None))
        all_txs = normalize_transactions(raw_txs)
        earnings = earnings_mod.summarize_transactions(all_txs)
        txs = all_txs[:max(40, int(tx_count or 40))]
    elif active_tab == "peers":
        raw_peers, _ = res.get(tab_base, ([], None))
        peers = normalize_peers(raw_peers)
    elif active_tab == "research":
        from core import node_ops
        sb_age, _ = res.get(tab_base, ({}, None))
        exp_mag, _ = res.get(tab_base + 1, ([], None))
        proj_map, _ = res.get(tab_base + 2, ({}, None))
        raw_ss, ss_err = res.get(tab_base + 3, (None, "unavailable"))
        research = normalize_research_data(sb_age, exp_mag, proj_map)
        research["mrc"] = node_ops.normalize_mrc_info(None)
        research["sidestakes"] = [] if ss_err else node_ops.normalize_sidestakes(raw_ss)
    elif active_tab == "polls":
        raw_polls, _ = res.get(tab_base, ([], None))
        polls = enrich_polls_with_results(node_cfg, normalize_polls(raw_polls), timeout=timeout)

    return {
        "online": True,
        "summary": summary,
        "blocks": blocks,
        "transactions": txs,
        "all_transactions": all_txs if active_tab == "transactions" else [],
        "earnings": earnings,
        "peers": peers,
        "research": research,
        "polls": polls,
        "log_entries": log_entries,
        "log_error": log_error,
        "timestamp": time.time(),
    }
