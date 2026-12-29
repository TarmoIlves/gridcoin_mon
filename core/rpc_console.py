"""Safe interactive JSON-RPC console engine for gridcoinresearchd (zero pip deps).

Parses CLI-style commands (`method arg1 arg2`), auto-coerces JSON/bool/int/float
arguments, executes via authenticated loopback/SSH-tunneled JSON-RPC, and strictly
redacts secrets (including wallet passphrases and retired alert commands per PR #3693).
"""

import json
import shlex

from core import gridcoin_rpc
from core.config_manager import redact_secrets

# Commands whose arguments may contain passphrases, private keys, or alert signing keys
# (includes retired sendalert / sendalert2 per Gridcoin-Research PR #3693).
SENSITIVE_RPC_METHODS = frozenset({
    "walletpassphrase",
    "walletpassphrasechange",
    "encryptwallet",
    "importprivkey",
    "dumpprivkey",
    "importwallet",
    "importmulti",
    "signrawtransaction",
    "signrawtransactionwithkey",
    "sendalert",
    "sendalert2",
})

QUICK_COMMANDS = (
    "help",
    "getinfo",
    "getstakinginfo",
    "getblockchaininfo",
    "superblockage",
    "beaconstatus",
    "getpeerinfo",
)


def _coerce_arg(token):
    """Coerce a CLI token into bool, None, int, float, JSON container, or str."""
    low = token.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low == "null":
        return None
    if (token.startswith("{") and token.endswith("}")) or (token.startswith("[") and token.endswith("]")):
        try:
            return json.loads(token)
        except json.JSONDecodeError:
            return token
    # Keep hex hashes or leading-zero strings as str
    if token.isdigit() or (token.startswith("-") and token[1:].isdigit()):
        if len(token) > 1 and token.lstrip("-").startswith("0"):
            return token
        try:
            return int(token)
        except ValueError:
            return token
    try:
        if "." in token or "e" in low:
            val = float(token)
            if val == val:  # exclude NaN
                return val
    except ValueError:
        pass
    return token


def parse_rpc_command(raw_line):
    """Parse a console line into (method, params, raw_secret_tokens).

    Raises ValueError on empty input or unbalanced quotes.
    """
    text = (raw_line or "").strip()
    if not text:
        raise ValueError("Empty command")
    try:
        tokens = shlex.split(text)
    except ValueError as exc:
        raise ValueError(f"Invalid command quoting: {exc}")
    if not tokens:
        raise ValueError("Empty command")

    method = tokens[0].strip()
    raw_args = tokens[1:]
    params = [_coerce_arg(tok) for tok in raw_args]
    is_sensitive = method.lower() in SENSITIVE_RPC_METHODS
    secret_tokens = list(raw_args) if is_sensitive else []
    return method, params, secret_tokens


def format_command_for_history(raw_line):
    """Return a history-safe string with arguments redacted for sensitive RPC methods."""
    text = (raw_line or "").strip()
    if not text:
        return ""
    try:
        tokens = shlex.split(text)
    except ValueError:
        parts = text.split(None, 1)
        if parts and parts[0].lower() in SENSITIVE_RPC_METHODS:
            return f"{parts[0]} ***REDACTED***"
        return redact_secrets(text)
    if not tokens:
        return ""
    method = tokens[0]
    if method.lower() in SENSITIVE_RPC_METHODS and len(tokens) > 1:
        return f"{method} ***REDACTED***"
    return redact_secrets(text)


def format_rpc_result(result):
    """Format a JSON-RPC result cleanly for console display."""
    if result is None:
        return "null"
    if isinstance(result, str):
        return result
    try:
        return json.dumps(result, indent=2, sort_keys=False)
    except (TypeError, ValueError):
        return str(result)


def execute_rpc_command(node_cfg, raw_line, timeout=10.0):
    """Parse and execute a console command safely against node_cfg.

    Returns dict: {ok, method, display_cmd, output, redacted}.
    """
    display_cmd = format_command_for_history(raw_line)
    try:
        method, params, secrets = parse_rpc_command(raw_line)
    except ValueError as exc:
        return {
            "ok": False,
            "method": "",
            "display_cmd": display_cmd,
            "output": str(exc),
            "redacted": False,
        }

    redacted = method.lower() in SENSITIVE_RPC_METHODS
    try:
        res = gridcoin_rpc.rpc_call(node_cfg, method, params, timeout=timeout)
        out = format_rpc_result(res)
        if redacted:
            out = redact_secrets(out, extra_secrets=secrets)
            if method.lower() == "dumpprivkey" and out and out != "null":
                out = "***REDACTED (private key output hidden in console for safety)***"
        else:
            out = redact_secrets(out)
        return {
            "ok": True,
            "method": method,
            "display_cmd": display_cmd,
            "output": out,
            "redacted": redacted,
        }
    except Exception as exc:
        err_txt = redact_secrets(str(exc), extra_secrets=secrets)
        return {
            "ok": False,
            "method": method,
            "display_cmd": display_cmd,
            "output": err_txt,
            "redacted": redacted,
        }
