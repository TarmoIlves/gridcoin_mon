"""Research operations (MRC, Side-Staking) and Node/Peer management RPC helpers.

Security invariants:
  - Strictly uses gridcoin_rpc.rpc_call (loopback or encrypted OpenSSH tunnel only).
  - All error strings are scrubbed with redact_secrets().
  - Destructive/stateful calls (createmrcrequest, stop, setban, disconnectnode) are
    intended to be invoked only after explicit user confirmation in GTK 4 / TUI.
"""

import re

from core import gridcoin_rpc, ssh_tunnel
from core.config_manager import redact_secrets


def _safe_err(exc):
    return redact_secrets(str(exc))


def _strip_addr_port(addr):
    """Extract IP/host from 'ip:port' or '[ipv6]:port' for `setban`."""
    s = str(addr or "").strip()
    if not s:
        return ""
    if s.startswith("["):
        m = re.match(r"^\[([^\]]+)\](?::\d+)?$", s)
        return m.group(1) if m else s.strip("[]")
    # IPv4:port or hostname:port (single colon, no slash for CIDR)
    if s.count(":") == 1 and "/" not in s:
        return s.split(":", 1)[0].strip()
    return s


# ---------------------------------------------------------------------------
# Manual Reward Claim (MRC)
# ---------------------------------------------------------------------------

def normalize_mrc_info(raw):
    """Normalize `getmrcinfo` output (handles dict or list shapes across Gridcoin 5.4/5.5)."""
    if raw is None:
        return {
            "available": False,
            "queue_count": 0,
            "pending_reward": 0.0,
            "min_fee": 0.0,
            "last_block_mrc_count": 0,
            "requests": [],
            "raw": None,
        }

    if isinstance(raw, list):
        reqs = [r for r in raw if isinstance(r, dict)]
        tot_rew = sum(float(r.get("research_reward") or r.get("reward") or 0.0) for r in reqs)
        tot_fee = sum(float(r.get("fee") or r.get("minimum_fee") or 0.0) for r in reqs)
        return {
            "available": True,
            "queue_count": len(reqs),
            "pending_reward": round(tot_rew, 8),
            "min_fee": round(tot_fee, 8),
            "last_block_mrc_count": 0,
            "requests": reqs,
            "raw": raw,
        }

    if isinstance(raw, dict):
        reqs = []
        for key in ("requests", "mrc_requests", "queue", "pending"):
            val = raw.get(key)
            if isinstance(val, list):
                reqs = [r for r in val if isinstance(r, dict)]
                break

        def _num(*keys):
            for k in keys:
                v = raw.get(k)
                if v is not None and v != "":
                    try:
                        return float(v)
                    except (TypeError, ValueError):
                        continue
            return 0.0

        q_cnt = int(
            raw.get("number_of_requests")
            or raw.get("queue_count")
            or raw.get("count")
            or len(reqs)
            or 0
        )
        return {
            "available": True,
            "queue_count": q_cnt,
            "pending_reward": _num("research_reward", "pending_reward", "accrual", "total_research_reward"),
            "min_fee": _num("minimum_fee", "min_fee", "calculated_minimum_fee", "fee"),
            "last_block_mrc_count": int(raw.get("last_block_mrc_count") or 0),
            "requests": reqs,
            "raw": raw,
        }

    return {
        "available": True,
        "queue_count": 0,
        "pending_reward": 0.0,
        "min_fee": 0.0,
        "last_block_mrc_count": 0,
        "requests": [],
        "raw": raw,
    }


def get_mrc_info(node_cfg, timeout=8.0):
    """Fetch `getmrcinfo` plus optional `createmrcrequest` dry-run estimate."""
    try:
        raw = gridcoin_rpc.rpc_call(node_cfg, "getmrcinfo", [], timeout=timeout)
        info = normalize_mrc_info(raw)
        return info, ""
    except Exception as exc:
        return normalize_mrc_info(None), _safe_err(exc)


def create_mrc_request(node_cfg, fee=None, dry_run=False, timeout=12.0):
    """Submit (or dry-run) a Manual Reward Claim via `createmrcrequest`."""
    params = []
    if dry_run:
        params.append(True)
    if fee is not None and str(fee).strip() != "":
        try:
            fval = float(fee)
        except (TypeError, ValueError):
            return False, "MRC fee must be a valid number."
        if fval < 0:
            return False, "MRC fee cannot be negative."
        if not dry_run:
            # Gridcoin signature: createmrcrequest [dry_run] [fee]
            params = [False, round(fval, 8)]
        else:
            params.append(round(fval, 8))
    try:
        res = gridcoin_rpc.rpc_call(node_cfg, "createmrcrequest", params, timeout=timeout)
        return True, res
    except Exception as exc:
        return False, _safe_err(exc)


# ---------------------------------------------------------------------------
# Side-Staking (`listsidestakes` with `getstakinginfo` fallback)
# ---------------------------------------------------------------------------

def normalize_sidestakes(raw):
    """Normalize `listsidestakes` (list or dict) into a uniform list of dicts."""
    out = []

    def _add_entry(item, default_kind="Local"):
        if not isinstance(item, dict):
            return
        addr = str(item.get("address") or item.get("Address") or "").strip()
        if not addr:
            return
        alloc_raw = (
            item.get("allocation")
            if item.get("allocation") is not None
            else item.get("allocation_pct")
            if item.get("allocation_pct") is not None
            else item.get("percentage")
            if item.get("percentage") is not None
            else 0.0
        )
        try:
            alloc = float(alloc_raw)
        except (TypeError, ValueError):
            alloc = 0.0
        # Gridcoin stores allocations either as 0..100 or 0..1 fraction depending on RPC
        if 0.0 < alloc <= 1.0 and item.get("allocation") is not None and "pct" not in str(item):
            # Only upscale if explicitly fractional like 0.05; 1.0 could be 1% so only < 1.0
            if alloc < 1.0:
                alloc = round(alloc * 100.0, 4)
        mandatory = bool(item.get("mandatory")) or (
            str(item.get("type") or default_kind).strip().lower() == "mandatory"
        )
        status = str(item.get("status") or ("Active" if item.get("active", True) else "Inactive"))
        out.append({
            "address": addr,
            "allocation_pct": round(alloc, 4),
            "description": str(item.get("description") or item.get("label") or "").strip(),
            "status": status,
            "mandatory": mandatory,
            "kind": "Mandatory" if mandatory else "Local",
            "raw": item,
        })

    if isinstance(raw, list):
        for entry in raw:
            _add_entry(entry)
    elif isinstance(raw, dict):
        if "address" in raw or "Address" in raw:
            _add_entry(raw)
        else:
            for section_key, val in raw.items():
                kind = "Mandatory" if "mandat" in str(section_key).lower() else "Local"
                if isinstance(val, list):
                    for entry in val:
                        _add_entry(entry, default_kind=kind)
                elif isinstance(val, dict):
                    _add_entry(val, default_kind=kind)

    out.sort(key=lambda s: (0 if s["mandatory"] else 1, -s["allocation_pct"], s["address"]))
    return out


def get_sidestakes(node_cfg, timeout=8.0):
    """Fetch active local & mandatory sidestakes (`listsidestakes`, fallback `getstakinginfo`)."""
    try:
        raw = gridcoin_rpc.rpc_call(node_cfg, "listsidestakes", ["all"], timeout=timeout)
        return normalize_sidestakes(raw), ""
    except Exception:
        pass
    try:
        raw = gridcoin_rpc.rpc_call(node_cfg, "listsidestakes", [], timeout=timeout)
        return normalize_sidestakes(raw), ""
    except Exception as exc_list:
        try:
            si = gridcoin_rpc.rpc_call(node_cfg, "getstakinginfo", [], timeout=timeout)
            if isinstance(si, dict):
                ss = si.get("sidestaking") or si.get("sidestakes") or []
                if ss:
                    return normalize_sidestakes(ss), ""
                return [], ""
        except Exception:
            pass
        return [], _safe_err(exc_list)


# ---------------------------------------------------------------------------
# Peer Management (`addnode`, `disconnectnode`, `setban`, `listbanned`)
# ---------------------------------------------------------------------------

def add_peer_node(node_cfg, addr, command="onetry", timeout=8.0):
    """Invoke `addnode <addr> <add|remove|onetry>`."""
    target = str(addr or "").strip()
    if not target:
        return False, "Peer address (host or host:port) cannot be empty."
    cmd = str(command or "onetry").strip().lower()
    if cmd not in ("add", "remove", "onetry"):
        return False, f"Invalid addnode command: {cmd} (expected add, remove, or onetry)."
    try:
        gridcoin_rpc.rpc_call(node_cfg, "addnode", [target, cmd], timeout=timeout)
        verb = {"onetry": "Connection attempt sent to", "add": "Added persistent peer", "remove": "Removed peer"}[cmd]
        return True, f"{verb} {target}."
    except Exception as exc:
        return False, _safe_err(exc)


def disconnect_peer(node_cfg, addr_or_id, timeout=8.0):
    """Disconnect a connected peer via `disconnectnode` (by address string or peer ID)."""
    if addr_or_id is None or str(addr_or_id).strip() == "":
        return False, "Peer address or ID is required."
    if isinstance(addr_or_id, int):
        params = ["", addr_or_id]
        label = f"peer #{addr_or_id}"
    else:
        s = str(addr_or_id).strip()
        params = [s]
        label = s
    try:
        gridcoin_rpc.rpc_call(node_cfg, "disconnectnode", params, timeout=timeout)
        return True, f"Disconnected {label}."
    except Exception as exc:
        return False, _safe_err(exc)


def ban_peer(node_cfg, addr_or_subnet, duration_sec=86400, timeout=8.0):
    """Ban an IP or subnet via `setban <subnet> add <bantime>` (strips :port automatically)."""
    target = _strip_addr_port(addr_or_subnet)
    if not target:
        return False, "IP address or subnet cannot be empty."
    try:
        secs = max(60, int(duration_sec))
    except (TypeError, ValueError):
        return False, "Ban duration must be an integer (seconds)."
    try:
        gridcoin_rpc.rpc_call(node_cfg, "setban", [target, "add", secs], timeout=timeout)
        return True, f"Banned {target} for {gridcoin_rpc.fmt_duration(secs)}."
    except Exception as exc:
        return False, _safe_err(exc)


def unban_peer(node_cfg, subnet, timeout=8.0):
    """Remove an IP or subnet from the ban list via `setban <subnet> remove`."""
    target = _strip_addr_port(subnet)
    if not target:
        return False, "Subnet cannot be empty."
    try:
        gridcoin_rpc.rpc_call(node_cfg, "setban", [target, "remove"], timeout=timeout)
        return True, f"Unbanned {target}."
    except Exception as exc:
        return False, _safe_err(exc)


def list_banned_peers(node_cfg, timeout=8.0):
    """Return normalized `listbanned` list and optional error string."""
    try:
        raw = gridcoin_rpc.rpc_call(node_cfg, "listbanned", [], timeout=timeout)
    except Exception as exc:
        return [], _safe_err(exc)
    out = []
    for item in (raw if isinstance(raw, list) else []):
        if not isinstance(item, dict):
            continue
        addr = str(item.get("address") or "").strip()
        if not addr:
            continue
        out.append({
            "address": addr,
            "banned_until": int(item.get("banned_until") or 0),
            "ban_created": int(item.get("ban_created") or 0),
            "ban_reason": str(item.get("ban_reason") or "manually added"),
            "raw": item,
        })
    return out, ""


# ---------------------------------------------------------------------------
# Graceful Daemon Shutdown (`stop`)
# ---------------------------------------------------------------------------

def stop_daemon(node_cfg, timeout=10.0):
    """Send graceful `stop` RPC to `gridcoinresearchd` and tear down its cached tunnel."""
    try:
        res = gridcoin_rpc.rpc_call(node_cfg, "stop", [], timeout=timeout)
    except Exception as exc:
        return False, _safe_err(exc)
    # Close tunnel cleanly since remote daemon is shutting down
    try:
        ssh_tunnel.close_all_tunnels()
    except Exception:
        pass
    msg = str(res).strip() if res else "Gridcoin server stopping."
    return True, msg
