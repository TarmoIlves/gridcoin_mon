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
from core.config_manager import redact_secrets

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

_LOG_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?)\s+(.*)$")
_ERR_RE = re.compile(r"\b(error|exception|fatal|failed|corruption|aborted|invalid block|dos|crash)\b", re.IGNORECASE)
_WARN_RE = re.compile(r"\b(warn|warning|misbehaving|orphan|timeout|stall|disconnect|banned|reorg|fallback)\b", re.IGNORECASE)
_OK_RE = re.compile(r"\b(staked|createnewblock|superblock|accepted|synced|connected|beacon|checkpoint)\b", re.IGNORECASE)


def clear_caches():
    """Purge cached remote credentials and block metadata (called on exit/settings save)."""
    with _AUTH_LOCK:
        _REMOTE_AUTH_CACHE.clear()
    with _BLOCK_LOCK:
        _BLOCK_CACHE.clear()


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


def read_local_rpc_auth(node_cfg):
    """Read local .cookie or gridcoinresearch.conf (rpcuser/rpcpassword)."""
    base = resolve_local_data_dir(node_cfg)
    cookie_path = os.path.join(base, ".cookie")
    if os.path.isfile(cookie_path):
        try:
            with open(cookie_path, "r", encoding="utf-8", errors="ignore") as f:
                raw = f.read().strip()
            if ":" in raw:
                u, p = raw.split(":", 1)
                return u.strip(), p.strip(), ".cookie"
        except OSError:
            pass

    candidates = [os.path.join(base, "gridcoinresearch.conf")]
    if str(node_cfg.get("network") or "").lower() == "testnet":
        parent_conf = os.path.join(default_local_data_dir("mainnet"), "gridcoinresearch.conf")
        if parent_conf not in candidates:
            candidates.append(parent_conf)

    for conf_path in candidates:
        if not os.path.isfile(conf_path):
            continue
        user = passwd = ""
        try:
            with open(conf_path, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    s = line.strip()
                    if not s or s.startswith("#") or "=" not in s:
                        continue
                    k, v = s.split("=", 1)
                    kl = k.strip().lower()
                    if kl == "rpcuser":
                        user = v.strip()
                    elif kl == "rpcpassword":
                        passwd = v.strip()
        except OSError:
            continue
        if user and passwd:
            return user, passwd, "gridcoinresearch.conf"

    raise ConnectionError(
        f"No .cookie or rpcpassword found in {base} — ensure gridcoinresearchd is running"
    )


def resolve_rpc_auth(node_cfg, force_refresh=False, timeout=8.0):
    """Resolve (rpc_user, rpc_password, auth_source) without ever persisting remote cookies."""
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
    base = resolve_local_data_dir(node_cfg)
    log_path = os.path.join(base, "debug.log")
    if not os.path.isfile(log_path):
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
        btype = "PoS+POR"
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


def _build_summary(chain_info, wallet_info, staking_info, net_info, mining_info, beacon_info):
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
    # 0 = locked, >0 = unlocked until timestamp (with staking_only in getstakinginfo/walletinfo).
    unlocked_until = wi.get("unlocked_until")
    unlocked_until_ts = 0
    if unlocked_until is None:
        lock_state = "unencrypted"
        lock_label = "Unencrypted"
    elif int(unlocked_until or 0) == 0:
        lock_state = "locked"
        lock_label = "Locked"
    else:
        unlocked_until_ts = int(unlocked_until or 0)
        staking_only = bool(wi.get("staking_only") or si.get("staking_only"))
        if staking_only:
            lock_state = "staking"
            lock_label = "Staking Only"
        else:
            lock_state = "unlocked"
            lock_label = "Unlocked"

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

    # Research / POR fields (Gridcoin 5.4 / 5.5 getstakinginfo & getmininginfo)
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
    if bi:
        active_b = bi.get("active")
        pending_b = bi.get("pending")
        if isinstance(active_b, list) and active_b:
            beacon_status = "Active"
            first = active_b[0] if isinstance(active_b[0], dict) else {}
            if first.get("age"):
                beacon_age_days = first.get("age")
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

    return {
        "chain": str(ci.get("chain") or "main"),
        "blocks": blocks,
        "headers": headers,
        "sync_pct": sync_pct,
        "syncing": ibd,
        "bestblockhash": str(ci.get("bestblockhash") or ""),
        "connections": int(ni.get("connections") or 0),
        "subversion": str(ni.get("subversion") or "").strip("/"),
        "version": ni.get("version", ""),
        "balance": balance,
        "stake": stake,
        "unconfirmed": unconfirmed,
        "immature": immature,
        "total": total,
        "pending_reward": pending_reward,
        "txcount": int(wi.get("txcount") or 0),
        "lock_state": lock_state,
        "lock_label": lock_label,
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
        "warnings": str(ci.get("warnings") or ni.get("warnings") or "").strip(),
    }


def poll_node_snapshot(
    node_cfg,
    block_count=25,
    tx_count=40,
    log_buffer_lines=150,
    fetch_log=True,
    active_tab="blocks",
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
    if active_tab == "transactions":
        core_calls.append(("listtransactions", ["*", int(tx_count or 40), 0, True]))
    elif active_tab == "peers":
        core_calls.append(("getpeerinfo", []))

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
            "log_entries": log_entries,
            "log_error": log_error,
            "timestamp": time.time(),
        }

    wallet_info, _ = res.get(1, ({}, None))
    staking_info, _ = res.get(2, ({}, None))
    net_info, _ = res.get(3, ({}, None))
    mining_info, _ = res.get(4, ({}, None))
    beacon_info, _ = res.get(5, ({}, None))

    summary = _build_summary(chain_info, wallet_info, staking_info, net_info, mining_info, beacon_info)

    blocks = []
    txs = []
    peers = []
    if active_tab == "blocks":
        blocks = get_recent_blocks(node_cfg, summary["blocks"], count=block_count, timeout=timeout)
    elif active_tab == "transactions":
        raw_txs, _ = res.get(6, ([], None))
        txs = normalize_transactions(raw_txs)
    elif active_tab == "peers":
        raw_peers, _ = res.get(6, ([], None))
        peers = normalize_peers(raw_peers)

    return {
        "online": True,
        "summary": summary,
        "blocks": blocks,
        "transactions": txs,
        "peers": peers,
        "log_entries": log_entries,
        "log_error": log_error,
        "timestamp": time.time(),
    }
