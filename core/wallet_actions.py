"""Wallet control RPC actions (Lock/Unlock, Receive, Send GRC, Beacon, Backup).

Security invariants:
  - Wallet passphrases are NEVER persisted to disk, logged, or cached across calls.
  - All error strings are scrubbed with redact_secrets(..., [passphrase]).
  - Send GRC validates destination and positive amount before invoking RPC.
"""

from core import gridcoin_rpc
from core.config_manager import redact_secrets

MAX_UNLOCK_SECONDS = 99_999_999

UNLOCK_DURATION_PRESETS = [
    ("5 minutes (300s)", 300),
    ("15 minutes (900s)", 900),
    ("1 hour (3,600s)", 3600),
    ("24 hours (86,400s)", 86400),
    ("30 days", 30 * 86400),
    ("Indefinite (Max)", MAX_UNLOCK_SECONDS),
]


def _safe_err(exc, secrets=None):
    return redact_secrets(str(exc), extra_secrets=secrets)


def unlock_wallet(node_cfg, passphrase, timeout_sec=MAX_UNLOCK_SECONDS, staking_only=True, timeout=10.0):
    """Unlock an encrypted Gridcoin wallet via JSON-RPC over loopback or SSH tunnel."""
    if not passphrase:
        return False, "Passphrase cannot be empty."
    try:
        secs = int(timeout_sec)
    except (TypeError, ValueError):
        return False, "Unlock duration must be a positive integer (seconds)."
    if secs <= 0:
        return False, "Unlock duration must be greater than 0 seconds."
    secs = min(secs, MAX_UNLOCK_SECONDS)

    try:
        gridcoin_rpc.rpc_call(
            node_cfg,
            "walletpassphrase",
            [passphrase, secs, bool(staking_only)],
            timeout=timeout,
        )
        mode_lbl = "Staking Only" if staking_only else "Full (Unlocked)"
        dur_lbl = "indefinitely" if secs >= MAX_UNLOCK_SECONDS else f"for {gridcoin_rpc.fmt_duration(secs)}"
        return True, f"Wallet unlocked ({mode_lbl}) {dur_lbl}."
    except Exception as exc:
        return False, _safe_err(exc, [passphrase])


def lock_wallet(node_cfg, timeout=8.0):
    """Immediately lock an encrypted Gridcoin wallet."""
    try:
        gridcoin_rpc.rpc_call(node_cfg, "walletlock", [], timeout=timeout)
        return True, "Wallet locked."
    except Exception as exc:
        return False, _safe_err(exc)


def list_receive_addresses(node_cfg, timeout=8.0):
    """Return list of receive addresses with labels and total received GRC."""
    try:
        raw = gridcoin_rpc.rpc_call(node_cfg, "listreceivedbyaddress", [0, True], timeout=timeout)
    except Exception as exc:
        return [], _safe_err(exc)
    out = []
    for item in (raw or []):
        if not isinstance(item, dict):
            continue
        addr = str(item.get("address") or "").strip()
        if not addr:
            continue
        out.append({
            "address": addr,
            "label": str(item.get("label") or item.get("account") or "").strip(),
            "amount": float(item.get("amount") or 0.0),
            "confirmations": int(item.get("confirmations") or 0),
        })
    return out, ""


def generate_new_address(node_cfg, label="", timeout=8.0):
    """Generate a new Gridcoin receiving address (with optional label)."""
    lbl = (label or "").strip()
    params = [lbl] if lbl else []
    try:
        addr = gridcoin_rpc.rpc_call(node_cfg, "getnewaddress", params, timeout=timeout)
        return True, str(addr or "").strip()
    except Exception as exc:
        return False, _safe_err(exc)


def validate_address(node_cfg, address, timeout=6.0):
    """Validate a Gridcoin address via the daemon's `validateaddress` RPC."""
    addr = (address or "").strip()
    if not addr:
        return False, "Recipient address cannot be empty.", {}
    try:
        res = gridcoin_rpc.rpc_call(node_cfg, "validateaddress", [addr], timeout=timeout)
    except Exception as exc:
        return False, _safe_err(exc), {}
    if isinstance(res, dict) and res.get("isvalid"):
        return True, "", res
    return False, "Invalid Gridcoin address.", res if isinstance(res, dict) else {}


def send_grc(node_cfg, address, amount, comment="", comment_to="", timeout=12.0):
    """Send GRC to a validated destination address; returns (ok, txid_or_error)."""
    addr = (address or "").strip()
    if not addr:
        return False, "Recipient address cannot be empty."
    try:
        amt = float(amount)
    except (TypeError, ValueError):
        return False, "Amount must be a valid number."
    if amt <= 0:
        return False, "Amount must be greater than 0 GRC."

    # Normalize to 8 decimal places (satoshi precision)
    amt = round(amt, 8)
    params = [addr, amt]
    c1 = (comment or "").strip()
    c2 = (comment_to or "").strip()
    if c1 or c2:
        params.append(c1)
    if c2:
        params.append(c2)

    try:
        txid = gridcoin_rpc.rpc_call(node_cfg, "sendtoaddress", params, timeout=timeout)
        return True, str(txid or "").strip()
    except Exception as exc:
        return False, _safe_err(exc)


def get_beacon_status(node_cfg, timeout=8.0):
    """Return raw `beaconstatus` dict or (None, error_str)."""
    try:
        res = gridcoin_rpc.rpc_call(node_cfg, "beaconstatus", [], timeout=timeout)
        return (res if isinstance(res, dict) else {"result": res}), ""
    except Exception as exc:
        return None, _safe_err(exc)


def advertise_beacon(node_cfg, force=False, timeout=12.0):
    """Advertise or renew the researcher beacon (`advertisebeacon`)."""
    params = [True] if force else []
    try:
        res = gridcoin_rpc.rpc_call(node_cfg, "advertisebeacon", params, timeout=timeout)
        return True, res
    except Exception as exc:
        return False, _safe_err(exc)


def backup_wallet(node_cfg, timeout=15.0):
    """Trigger Gridcoin daemon `backupwallet` (saves wallet.dat, conf & settings in walletbackups/)."""
    try:
        res = gridcoin_rpc.rpc_call(node_cfg, "backupwallet", [], timeout=timeout)
        return True, res
    except Exception as exc:
        return False, _safe_err(exc)
