"""Secure configuration persistence (0700 dir / atomic 0600 JSON) & secret redaction."""

import json
import os
import re
import sys
import tempfile

DEFAULT_WINDOW_WIDTH = 1520
DEFAULT_WINDOW_HEIGHT = 870

DEFAULT_MAINNET_RPC_PORT = 15715
DEFAULT_TESTNET_RPC_PORT = 25715


def _resolve_config_dir(platform_name=None, env=None, frozen=None, executable=None):
    """Resolve configuration directory across Linux, macOS, and Windows (incl. portable mode)."""
    plat = platform_name or sys.platform
    env_map = os.environ if env is None else env
    is_frozen = getattr(sys, "frozen", False) if frozen is None else bool(frozen)
    exe_path = sys.executable if executable is None else executable

    if plat == "win32":
        if is_frozen and exe_path:
            exe_dir = os.path.dirname(os.path.abspath(exe_path))
            if os.path.exists(os.path.join(exe_dir, "portable.txt")):
                return exe_dir
        appdata = env_map.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(appdata, "gridcoin-mon")

    xdg_cfg = env_map.get("XDG_CONFIG_HOME")
    if xdg_cfg:
        return os.path.join(xdg_cfg, "gridcoin-mon")
    return os.path.expanduser("~/.config/gridcoin-mon")


def is_portable_mode(platform_name=None, frozen=None, executable=None):
    plat = platform_name or sys.platform
    is_frozen = getattr(sys, "frozen", False) if frozen is None else bool(frozen)
    exe_path = sys.executable if executable is None else executable
    if plat == "win32" and is_frozen and exe_path:
        exe_dir = os.path.dirname(os.path.abspath(exe_path))
        return os.path.exists(os.path.join(exe_dir, "portable.txt"))
    return False


CONFIG_DIR = _resolve_config_dir()
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")

_SECRET_PATTERNS = [
    (re.compile(r'("__cookie__":)([^\s"\',;]+)', re.IGNORECASE), r"\1***REDACTED***"),
    (re.compile(r'(__cookie__:)([^\s"\',;]+)', re.IGNORECASE), r"\1***REDACTED***"),
    (re.compile(r'("(?:rpc_password|password|passwd|passphrase|secret|cookie)"\s*:\s*")([^"]*)(")', re.IGNORECASE), r"\1***REDACTED***\3"),
    (re.compile(r'(rpcpassword\s*=\s*)([^\s\r\n]+)', re.IGNORECASE), r"\1***REDACTED***"),
    (re.compile(r'(Authorization:\s*Basic\s+)([A-Za-z0-9+/=]+)', re.IGNORECASE), r"\1***REDACTED***"),
    (re.compile(r'(walletpassphrase\s+)(\S+)', re.IGNORECASE), r"\1***REDACTED***"),
    (re.compile(r'(walletpassphrasechange\s+)(\S+)(\s+)(\S+)', re.IGNORECASE), r"\1***REDACTED***\3***REDACTED***"),
    (re.compile(r'(encryptwallet\s+)(\S+)', re.IGNORECASE), r"\1***REDACTED***"),
]


def redact_secrets(text, extra_secrets=None):
    """Redact RPC credentials, cookie tokens, wallet passphrases, and SSH secrets from text."""
    if not text:
        return ""
    out = str(text)
    for sec in (extra_secrets or ()):
        if sec and isinstance(sec, str) and len(sec) >= 3:
            out = out.replace(sec, "***REDACTED***")
    for pat, repl in _SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return out


def ensure_private_dir(path, secure=True):
    """Create directory if needed and tighten permissions to 0700 on POSIX."""
    os.makedirs(path, exist_ok=True)
    if secure and sys.platform != "win32":
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass
    return path


def atomic_write_json(path, data, secure=True):
    """Atomically write JSON with fsync + 0600 permissions on POSIX."""
    parent = os.path.dirname(os.path.abspath(path))
    ensure_private_dir(parent, secure=secure)
    fd, tmp_path = tempfile.mkstemp(prefix=".gridcoin_mon_", suffix=".tmp", dir=parent)
    try:
        if secure and sys.platform != "win32":
            try:
                os.fchmod(fd, 0o600)
            except OSError:
                pass
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        if secure and sys.platform != "win32":
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def default_node(name="Localhost", host="127.0.0.1"):
    return {
        "name": name,
        "host": host,
        "rpc_port": DEFAULT_MAINNET_RPC_PORT,
        "network": "mainnet",
        "data_dir": "",
        "ssh_user": "",
        "ssh_port": 22,
        "ssh_jump": "",
        "rpc_user": "",
        "rpc_password": "",
    }


DEFAULT_CONFIG = {
    "nodes": [default_node()],
    "refresh_interval": 10,
    "rpc_timeout": 6.0,
    "block_count": 25,
    "tx_count": 40,
    "log_lines": 8,
    "log_buffer_lines": 150,
    "ui_font_scale": 100,
    "log_font_size": 12,
    "remember_window_size": False,
    "minimize_to_tray": False,
    "window_width": DEFAULT_WINDOW_WIDTH,
    "window_height": DEFAULT_WINDOW_HEIGHT,
    "window_maximized": False,
    "check_daemon_updates": True,
    "dismissed_daemon_version": "",
    "alerts_desktop_notifications": True,
    "alert_fully_unlocked": True,
    "alert_beacon_expiring": True,
    "alert_new_stake": True,
    "alert_pending_research": True,
    "alert_pending_threshold": 500.0,
    "alert_zero_peers": True,
    "alert_node_offline": True,
    "alert_sync_stalled": True,
    "address_book": [],
    "theme": {
        "preset": "Gridcoin",
        "bg_hex": "#160d29",
        "accent_hex": "#b08cff",
    },
}


def normalize_node(raw):
    """Normalize a node config dict with safe defaults."""
    base = default_node()
    if isinstance(raw, dict):
        base["name"] = str(raw.get("name") or "").strip() or "Node"
        base["host"] = str(raw.get("host") or "127.0.0.1").strip() or "127.0.0.1"
        net = str(raw.get("network") or "mainnet").strip().lower()
        base["network"] = "testnet" if net == "testnet" else "mainnet"
        default_port = DEFAULT_TESTNET_RPC_PORT if base["network"] == "testnet" else DEFAULT_MAINNET_RPC_PORT
        try:
            port = int(raw.get("rpc_port") or default_port)
            base["rpc_port"] = port if 1 <= port <= 65535 else default_port
        except (TypeError, ValueError):
            base["rpc_port"] = default_port
        base["data_dir"] = str(raw.get("data_dir") or "").strip()
        base["ssh_user"] = str(raw.get("ssh_user") or "").strip()
        try:
            sp = int(raw.get("ssh_port") or 22)
            base["ssh_port"] = sp if 1 <= sp <= 65535 else 22
        except (TypeError, ValueError):
            base["ssh_port"] = 22
        base["ssh_jump"] = str(raw.get("ssh_jump") or "").strip()
        base["rpc_user"] = str(raw.get("rpc_user") or "").strip()
        base["rpc_password"] = str(raw.get("rpc_password") or "")
    return base


def parse_gridcoin_conf_text(text, network="mainnet"):
    """Parse gridcoinresearch.conf with INI section awareness ([main] vs [test]/[testnet]).

    Top-level (global) options apply to both networks, while section-specific keys
    override only their matching network so shared mainnet/testnet configs never collide.
    Returns dict mapping lowercase key -> last matching value (and '_lists' for multi-value keys).
    """
    want_test = str(network or "mainnet").strip().lower() in ("test", "testnet")
    global_kv = {}
    section_kv = {}
    global_lists = {}
    section_lists = {}
    cur_section = ""

    for raw_line in (text or "").splitlines():
        s = raw_line.strip()
        if not s or s.startswith("#") or s.startswith(";"):
            continue
        if s.startswith("[") and s.endswith("]"):
            cur_section = s[1:-1].strip().lower()
            continue
        if "=" not in s:
            continue
        k, v = s.split("=", 1)
        kl = k.strip().lower()
        val = v.strip()
        if not kl:
            continue
        if not cur_section:
            global_kv[kl] = val
            global_lists.setdefault(kl, []).append(val)
        elif want_test and cur_section in ("test", "testnet"):
            section_kv[kl] = val
            section_lists.setdefault(kl, []).append(val)
        elif (not want_test) and cur_section in ("main", "mainnet"):
            section_kv[kl] = val
            section_lists.setdefault(kl, []).append(val)

    merged = dict(global_kv)
    merged.update(section_kv)
    lists = {k: list(v) for k, v in global_lists.items()}
    for k, v in section_lists.items():
        lists[k] = list(v)
    merged["_lists"] = lists
    return merged


def load_config(path=None):
    if path is None:
        from core import demo_data
        if demo_data.is_demo_mode():
            return demo_data.get_demo_config()
    target = path or CONFIG_FILE
    merged = json.loads(json.dumps(DEFAULT_CONFIG))
    if not os.path.exists(target):
        return merged
    try:
        with open(target, "r", encoding="utf-8") as f:
            user_cfg = json.load(f)
    except (OSError, json.JSONDecodeError):
        return merged
    if not isinstance(user_cfg, dict):
        return merged

    for k, v in user_cfg.items():
        if k in ("theme", "nodes"):
            continue
        merged[k] = v

    if isinstance(user_cfg.get("theme"), dict):
        merged["theme"].update(user_cfg["theme"])

    raw_nodes = user_cfg.get("nodes")
    if isinstance(raw_nodes, list) and raw_nodes:
        merged["nodes"] = [normalize_node(n) for n in raw_nodes if isinstance(n, dict)]
    if not merged["nodes"]:
        merged["nodes"] = [default_node()]
    return merged


def save_config(cfg, path=None):
    if path is None:
        from core import demo_data
        if demo_data.is_demo_mode():
            return
    target = path or CONFIG_FILE
    data = json.loads(json.dumps(cfg))
    data["nodes"] = [normalize_node(n) for n in (data.get("nodes") or [])] or [default_node()]
    secure = not is_portable_mode()
    atomic_write_json(target, data, secure=secure)
