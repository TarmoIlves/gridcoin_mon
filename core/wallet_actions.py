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
        gridcoin_rpc.remember_unlock_scope(node_cfg, "staking_only" if staking_only else "full")
        mode_lbl = "Staking Only" if staking_only else "Full (Unlocked)"
        dur_lbl = "indefinitely" if secs >= MAX_UNLOCK_SECONDS else f"for {gridcoin_rpc.fmt_duration(secs)}"
        return True, f"Wallet unlocked ({mode_lbl}) {dur_lbl}."
    except Exception as exc:
        return False, _safe_err(exc, [passphrase])


def lock_wallet(node_cfg, timeout=8.0):
    """Immediately lock an encrypted Gridcoin wallet."""
    try:
        gridcoin_rpc.rpc_call(node_cfg, "walletlock", [], timeout=timeout)
        gridcoin_rpc.remember_unlock_scope(node_cfg, None)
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


def _format_beacon_entry_rows(entry):
    """Extract human-friendly ordered (label, value, kind) rows from one beacon dict."""
    if not isinstance(entry, dict):
        return [("Value", str(entry), "")]
    field_map = [
        ("cpid", "CPID", "accent"),
        ("status", "Status", "ok"),
        ("address", "Address", ""),
        ("timestamp", "Timestamp", ""),
        ("age", "Beacon Age", ""),
        ("expires", "Expires", ""),
        ("expiration", "Expiration", ""),
        ("renewable", "Renewable", ""),
        ("expired", "Expired", ""),
        ("magnitude", "Magnitude", "accent"),
        ("verification_code", "Verification Code", ""),
        ("public_key", "Public Key", "muted"),
        ("prev_beacon_hash", "Previous Hash", "muted"),
    ]
    rows = []
    seen = set()
    for key, label, kind in field_map:
        if key in entry and entry[key] not in (None, ""):
            val = entry[key]
            seen.add(key)
            if isinstance(val, bool):
                val_s = "Yes" if val else "No"
                if key == "expired" and val:
                    kind = "err"
                elif key == "renewable" and val:
                    kind = "warn"
            else:
                val_s = str(val)
            rows.append((label, val_s, kind))
    for k, v in entry.items():
        if k in seen or v in (None, "", [], {}):
            continue
        lbl = str(k).replace("_", " ").strip().title()
        rows.append((lbl, str(v), "muted"))
    return rows


def format_beacon_details(data):
    """Convert raw `beaconstatus` RPC dict into structured (headline, kind, sections)."""
    if not isinstance(data, dict) or not data:
        return "No beacon data returned by daemon.", "muted", []

    active = data.get("active")
    pending = data.get("pending")
    sections = []

    if isinstance(active, list) and active:
        for i, item in enumerate(active, 1):
            title = "ACTIVE BEACON" if len(active) == 1 else f"ACTIVE BEACON #{i}"
            sections.append((title, _format_beacon_entry_rows(item)))
    elif isinstance(active, dict) and active:
        sections.append(("ACTIVE BEACON", _format_beacon_entry_rows(active)))

    if isinstance(pending, list) and pending:
        for i, item in enumerate(pending, 1):
            title = "PENDING BEACON" if len(pending) == 1 else f"PENDING BEACON #{i}"
            sections.append((title, _format_beacon_entry_rows(item)))
    elif isinstance(pending, dict) and pending:
        sections.append(("PENDING BEACON", _format_beacon_entry_rows(pending)))

    # Handle top-level fields if daemon returned flat keys or extra metadata
    extra_top = {k: v for k, v in data.items() if k not in ("active", "pending") and v not in (None, "", [], {})}
    if extra_top:
        sections.append(("BEACON SUMMARY" if not sections else "ADDITIONAL DETAILS", _format_beacon_entry_rows(extra_top)))

    active_cnt = len(active) if isinstance(active, list) else (1 if isinstance(active, dict) and active else 0)
    pending_cnt = len(pending) if isinstance(pending, list) else (1 if isinstance(pending, dict) and pending else 0)

    if active_cnt > 0:
        headline = f"Active Researcher Beacon ({active_cnt} active" + (f", {pending_cnt} pending)" if pending_cnt else ")")
        kind = "ok"
    elif pending_cnt > 0:
        headline = f"Pending Beacon Advertisement ({pending_cnt} pending confirmation)"
        kind = "warn"
    elif sections:
        headline = "Beacon Status Details"
        kind = "muted"
    else:
        headline = "No active or pending beacon (Investor mode or beacon not yet advertised)."
        kind = "muted"

    return headline, kind, sections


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


def change_passphrase(node_cfg, old_passphrase, new_passphrase, timeout=12.0):
    """Change wallet encryption passphrase via `walletpassphrasechange` (strictly memory-only)."""
    if not old_passphrase:
        return False, "Current passphrase cannot be empty."
    if not new_passphrase:
        return False, "New passphrase cannot be empty."
    if old_passphrase == new_passphrase:
        return False, "New passphrase must differ from current passphrase."
    try:
        gridcoin_rpc.rpc_call(
            node_cfg,
            "walletpassphrasechange",
            [old_passphrase, new_passphrase],
            timeout=timeout,
        )
        return True, "Wallet passphrase changed successfully. Create a fresh backup soon."
    except Exception as exc:
        return False, _safe_err(exc, [old_passphrase, new_passphrase])


def encrypt_wallet(node_cfg, passphrase, timeout=20.0):
    """Encrypt an unencrypted wallet via `encryptwallet` (daemon will stop cleanly afterwards)."""
    if not passphrase:
        return False, "Passphrase cannot be empty."
    if len(passphrase) < 8:
        return False, "Choose a strong passphrase (at least 8 characters)."
    try:
        res = gridcoin_rpc.rpc_call(node_cfg, "encryptwallet", [passphrase], timeout=timeout)
        msg = str(res).strip() if res else "Wallet encrypted; gridcoinresearchd is shutting down."
        return True, msg
    except Exception as exc:
        return False, _safe_err(exc, [passphrase])


def sign_message(node_cfg, address, message, timeout=10.0):
    """Sign a plaintext message with a wallet-owned Gridcoin address (`signmessage`)."""
    addr = (address or "").strip()
    if not addr:
        return False, "Signing address cannot be empty."
    if not (message or ""):
        return False, "Message cannot be empty."
    ok_v, err_v, _info = validate_address(node_cfg, addr, timeout=6.0)
    if not ok_v:
        return False, err_v or "Invalid Gridcoin address."
    try:
        sig = gridcoin_rpc.rpc_call(node_cfg, "signmessage", [addr, str(message)], timeout=timeout)
        return True, str(sig or "").strip()
    except Exception as exc:
        return False, _safe_err(exc)


def verify_message(node_cfg, address, signature, message, timeout=10.0):
    """Verify a signed message (`verifymessage`); returns (ok_rpc, is_valid_or_err)."""
    addr = (address or "").strip()
    sig = (signature or "").strip()
    if not addr:
        return False, "Signer address cannot be empty."
    if not sig:
        return False, "Signature cannot be empty."
    if not (message or ""):
        return False, "Message cannot be empty."
    try:
        valid = gridcoin_rpc.rpc_call(node_cfg, "verifymessage", [addr, sig, str(message)], timeout=timeout)
        return True, bool(valid)
    except Exception as exc:
        return False, _safe_err(exc)
