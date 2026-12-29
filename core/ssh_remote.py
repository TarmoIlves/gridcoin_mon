"""Hardened OpenSSH validation, ControlMaster socket management, and remote cookie/log readers.

Security invariants:
  - Rejects leading '-' option injection and control/whitespace chars in host/user/jump.
  - Always passes '--' before SSH target arguments.
  - Pipes remote Python helpers via stdin (`ssh ... python3 -`), never via shell-quoted `-c`.
  - Keeps SSH passphrases and remote .cookie tokens strictly in memory, purged on exit.
"""

import atexit
import getpass
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import threading

from core.config_manager import ensure_private_dir, redact_secrets

_LOCK = threading.Lock()
_SESSION_SECRETS = {}
_ACTIVE_TARGETS = set()
_ASKPASS_PATH = None

_HOST_RE = re.compile(r"^[A-Za-z0-9._:\[\]-]+$")
_USER_RE = re.compile(r"^[A-Za-z0-9._@-]+$")
_JUMP_RE = re.compile(r"^[A-Za-z0-9._@:\[\],-]+$")


def strip_host_port(raw_host):
    h = (raw_host or "").strip()
    if not h:
        return ""
    if h.startswith("["):
        end_br = h.find("]")
        if end_br != -1:
            return h[1:end_br].strip()
    if h.count(":") == 1:
        host_part, port_part = h.rsplit(":", 1)
        if host_part and port_part.isdigit():
            return host_part.strip()
    return h


def is_local_host(raw_host):
    h = strip_host_port(raw_host).lower()
    return h in ("", "localhost", "127.0.0.1", "::1")


def validate_ssh_host(raw_host, label="SSH host"):
    h = strip_host_port(raw_host)
    if not h:
        raise ValueError(f"{label} is empty")
    if h.startswith("-"):
        raise ValueError(f"Invalid {label} (cannot start with '-')")
    if any(ch.isspace() or ord(ch) < 32 for ch in h) or not _HOST_RE.match(h):
        raise ValueError(f"Invalid characters in {label}")
    return h


def validate_ssh_user(raw_user, label="SSH user"):
    u = (raw_user or "").strip()
    if not u:
        raise ValueError(f"{label} is empty")
    if u.startswith("-"):
        raise ValueError(f"Invalid {label} (cannot start with '-')")
    if any(ch.isspace() or ord(ch) < 32 for ch in u) or not _USER_RE.match(u):
        raise ValueError(f"Invalid characters in {label}")
    return u


def validate_ssh_port(raw_port, label="SSH port"):
    try:
        p = int(raw_port)
    except (TypeError, ValueError):
        raise ValueError(f"Invalid {label}")
    if not (1 <= p <= 65535):
        raise ValueError(f"{label} must be between 1 and 65535")
    return p


def validate_ssh_jump(raw_jump):
    j = (raw_jump or "").strip()
    if not j:
        return None
    if j.startswith("-"):
        raise ValueError("Invalid SSH jump host (cannot start with '-')")
    if any(ch.isspace() or ord(ch) < 32 for ch in j) or not _JUMP_RE.match(j):
        raise ValueError("Invalid characters in SSH jump host")
    for hop in j.split(","):
        hop = hop.strip()
        if not hop or hop.startswith("-"):
            raise ValueError("Invalid hop in SSH jump host")
    return j


def get_control_socket_dir():
    """Return a private 0700 directory for POSIX OpenSSH ControlMaster sockets."""
    if sys.platform == "win32":
        return None
    uid = os.getuid() if hasattr(os, "getuid") else 0
    xdg_rt = (os.environ.get("XDG_RUNTIME_DIR") or "").strip()
    if xdg_rt and os.path.isdir(xdg_rt):
        cand = os.path.join(xdg_rt, "gridcoin-mon")
        # Keep Unix domain socket sun_path comfortably under 104 bytes
        if len(cand) <= 55:
            try:
                ensure_private_dir(cand, secure=True)
                return cand
            except OSError:
                pass
    fallback = f"/tmp/gridcoin_mon_{uid}"
    ensure_private_dir(fallback, secure=True)
    return fallback


def get_control_path():
    sock_dir = get_control_socket_dir()
    if not sock_dir:
        return None
    return os.path.join(sock_dir, "mux_%C")


def set_session_secret(host, ssh_user, ssh_port, secret):
    clean_host = strip_host_port(host).lower()
    user = (ssh_user or "").strip() or getpass.getuser()
    port = int(ssh_port or 22)
    with _LOCK:
        if secret:
            _SESSION_SECRETS[(clean_host, user, port)] = secret
        else:
            _SESSION_SECRETS.pop((clean_host, user, port), None)


def get_session_secret(host, ssh_user, ssh_port):
    clean_host = strip_host_port(host).lower()
    user = (ssh_user or "").strip() or getpass.getuser()
    port = int(ssh_port or 22)
    with _LOCK:
        return _SESSION_SECRETS.get((clean_host, user, port), "")


def clear_session_secret(host, ssh_user, ssh_port):
    set_session_secret(host, ssh_user, ssh_port, "")


def _ensure_askpass():
    global _ASKPASS_PATH
    with _LOCK:
        if _ASKPASS_PATH and os.path.exists(_ASKPASS_PATH):
            return _ASKPASS_PATH
        if sys.platform == "win32":
            fd, cmd_path = tempfile.mkstemp(prefix="gridcoin_mon_askpass_", suffix=".cmd")
            with os.fdopen(fd, "w", encoding="ascii", newline="\r\n") as f:
                f.write("@echo off\r\n")
                f.write("setlocal EnableDelayedExpansion\r\n")
                f.write('if not defined GRIDCOIN_MON_SSH_SECRET exit /b 1\r\n')
                f.write("echo(!GRIDCOIN_MON_SSH_SECRET!\r\n")
            _ASKPASS_PATH = cmd_path
            return _ASKPASS_PATH
        script = os.path.abspath(os.path.join(os.path.dirname(__file__), "ssh_askpass.py"))
        try:
            os.chmod(script, 0o755)
        except OSError:
            pass
        _ASKPASS_PATH = script
        return _ASKPASS_PATH


def _build_ssh_exec_cmd(host, ssh_user=None, ssh_port=22, ssh_jump=None, timeout=6.0):
    clean_host = validate_ssh_host(host)
    user = validate_ssh_user((ssh_user or "").strip() or getpass.getuser())
    port = validate_ssh_port(ssh_port or 22)
    jump = validate_ssh_jump(ssh_jump)

    cmd = [
        "ssh",
        "-T",
        "-o", f"ConnectTimeout={max(3, int(timeout))}",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "NumberOfPasswordPrompts=1",
    ]
    ctrl_path = get_control_path()
    if ctrl_path and sys.platform != "win32":
        cmd.extend([
            "-o", "ControlMaster=auto",
            "-o", f"ControlPath={ctrl_path}",
            "-o", "ControlPersist=300",
        ])
    if jump:
        cmd.extend(["-J", jump])
    cmd.extend(["-p", str(port), "--", f"{user}@{clean_host}", "python3", "-"])
    return cmd, (clean_host, user, port, jump)


def run_remote_python(host, script_src, ssh_user=None, ssh_port=22, ssh_jump=None, timeout=8.0):
    """Execute a small Python script on a remote host via stdin (`ssh ... python3 -`).

    Returns stdout string on success; raises PermissionError on auth failure or ConnectionError on other errors.
    """
    cmd, target_key = _build_ssh_exec_cmd(host, ssh_user=ssh_user, ssh_port=ssh_port, ssh_jump=ssh_jump, timeout=timeout)
    clean_host, user, port, _jump = target_key
    secret = get_session_secret(clean_host, user, port)

    env = os.environ.copy()
    env["SSH_ASKPASS"] = _ensure_askpass()
    env["SSH_ASKPASS_REQUIRE"] = "force"
    env["GRIDCOIN_MON_SSH_SECRET"] = secret
    env.setdefault("DISPLAY", ":0")

    kwargs = {
        "input": script_src,
        "capture_output": True,
        "text": True,
        "timeout": max(4.0, float(timeout)),
        "env": env,
    }
    if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

    with _LOCK:
        _ACTIVE_TARGETS.add((clean_host, user, port))

    try:
        res = subprocess.run(cmd, **kwargs)
    except subprocess.TimeoutExpired:
        raise ConnectionError(f"SSH command timed out connecting to {clean_host}")
    except FileNotFoundError:
        raise ConnectionError("OpenSSH client ('ssh') not found in PATH")
    except OSError as exc:
        raise ConnectionError(f"SSH error: {redact_secrets(str(exc), [secret])}")

    if res.returncode != 0:
        err = redact_secrets((res.stderr or res.stdout or "").strip(), [secret])
        low = err.lower()
        if any(tok in low for tok in ("permission denied", "passphrase", "password", "authentication failed", "host key verification failed")):
            if "host key verification failed" not in low:
                clear_session_secret(clean_host, user, port)
                raise PermissionError(f"SSH authentication required for {user}@{clean_host}")
        last = err.splitlines()[-1] if err else f"SSH exited with code {res.returncode}"
        raise ConnectionError(f"SSH remote error: {last}")
    return res.stdout


_REMOTE_COOKIE_SCRIPT = """import json, os, sys
cfg = json.loads({payload!r})
network = (cfg.get("network") or "mainnet").strip().lower()
want_test = network in ("test", "testnet")
custom_dir = (cfg.get("data_dir") or "").strip()

def _parse_conf(txt):
    g, sec = {{}}, {{}}
    cur = ""
    for line in txt.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith(";"):
            continue
        if s.startswith("[") and s.endswith("]"):
            cur = s[1:-1].strip().lower()
            continue
        if "=" not in s:
            continue
        k, v = s.split("=", 1)
        kl = k.strip().lower()
        if not cur:
            g[kl] = v.strip()
        elif want_test and cur in ("test", "testnet"):
            sec[kl] = v.strip()
        elif (not want_test) and cur in ("main", "mainnet"):
            sec[kl] = v.strip()
    out = dict(g)
    out.update(sec)
    return out

if custom_dir:
    c_exp = os.path.expanduser(custom_dir)
    if want_test and os.path.basename(c_exp.rstrip("/")).lower() != "testnet":
        cookie_dirs = [os.path.join(c_exp, "testnet"), c_exp]
        conf_candidates = [os.path.join(c_exp, "testnet", "gridcoinresearch.conf"), os.path.join(c_exp, "gridcoinresearch.conf")]
    else:
        cookie_dirs = [c_exp]
        conf_candidates = [os.path.join(c_exp, "gridcoinresearch.conf")]
        if want_test:
            conf_candidates.append(os.path.join(os.path.dirname(c_exp.rstrip("/")), "gridcoinresearch.conf"))
else:
    root_dir = os.path.expanduser("~/.GridcoinResearch")
    if want_test:
        cookie_dirs = [os.path.join(root_dir, "testnet"), root_dir]
        conf_candidates = [os.path.join(root_dir, "testnet", "gridcoinresearch.conf"), os.path.join(root_dir, "gridcoinresearch.conf")]
    else:
        cookie_dirs = [root_dir]
        conf_candidates = [os.path.join(root_dir, "gridcoinresearch.conf")]

result = {{"user": "", "password": "", "source": "", "data_dir": cookie_dirs[0]}}
for d in cookie_dirs:
    cookie_path = os.path.join(d, ".cookie")
    if os.path.isfile(cookie_path):
        try:
            raw = open(cookie_path, "r", encoding="utf-8", errors="ignore").read().strip()
            if ":" in raw:
                u, p = raw.split(":", 1)
                result["user"] = u.strip()
                result["password"] = p.strip()
                result["source"] = ".cookie"
                result["data_dir"] = d
                break
        except OSError:
            pass

if not result["password"]:
    for cp in conf_candidates:
        if os.path.isfile(cp):
            try:
                kv = _parse_conf(open(cp, "r", encoding="utf-8", errors="ignore").read())
            except OSError:
                continue
            u = kv.get("rpcuser", "")
            p = kv.get("rpcpassword", "")
            if u and p:
                result["user"] = u
                result["password"] = p
                result["source"] = "gridcoinresearch.conf"
                result["data_dir"] = os.path.dirname(cp)
                break

sys.stdout.write(json.dumps(result))
"""


def fetch_remote_rpc_auth(node_cfg, timeout=8.0):
    """Read remote Gridcoin .cookie or gridcoinresearch.conf over SSH strictly into memory."""
    payload = json.dumps({
        "network": node_cfg.get("network", "mainnet"),
        "data_dir": node_cfg.get("data_dir", ""),
    })
    script = _REMOTE_COOKIE_SCRIPT.format(payload=payload)
    out = run_remote_python(
        node_cfg.get("host"),
        script,
        ssh_user=node_cfg.get("ssh_user"),
        ssh_port=node_cfg.get("ssh_port", 22),
        ssh_jump=node_cfg.get("ssh_jump"),
        timeout=timeout,
    )
    try:
        data = json.loads(out or "{}")
    except json.JSONDecodeError:
        raise ConnectionError("Invalid auth response from remote host")
    user = str(data.get("user") or "")
    passwd = str(data.get("password") or "")
    if not passwd:
        d_dir = data.get("data_dir") or "~/.GridcoinResearch"
        raise ConnectionError(
            f"No .cookie or rpcpassword found in remote {d_dir} — ensure gridcoinresearchd is running"
        )
    return user, passwd, str(data.get("source") or "")


_REMOTE_DIAG_SCRIPT = """import json, os, socket, sys
cfg = json.loads({payload!r})
network = cfg.get("network") or "mainnet"
rpc_port = int(cfg.get("rpc_port") or 15715)
custom_dir = (cfg.get("data_dir") or "").strip()
base = os.path.expanduser(custom_dir) if custom_dir else os.path.expanduser("~/.GridcoinResearch")
if not custom_dir and network == "testnet":
    base = os.path.join(base, "testnet")

def _can_connect(addr, fam):
    try:
        s = socket.socket(fam, socket.SOCK_STREAM)
        s.settimeout(1.0)
        try:
            s.connect((addr, rpc_port))
            return True
        finally:
            s.close()
    except OSError:
        return False

conf_info = {{}}
for cp in (os.path.join(base, "gridcoinresearch.conf"), os.path.expanduser("~/.GridcoinResearch/gridcoinresearch.conf")):
    if os.path.isfile(cp):
        try:
            for line in open(cp, "r", encoding="utf-8", errors="ignore"):
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                kl = k.strip().lower()
                if kl in ("server", "rpcport", "rpcbind", "rpcallowip", "testnet", "rpcssl"):
                    conf_info.setdefault(kl, []).append(v.strip())
        except OSError:
            pass
        break

out = {{
    "ipv4_open": _can_connect("127.0.0.1", socket.AF_INET),
    "ipv6_open": _can_connect("::1", socket.AF_INET6),
    "cookie_exists": os.path.isfile(os.path.join(base, ".cookie")),
    "conf": conf_info,
    "rpc_port": rpc_port,
}}
sys.stdout.write(json.dumps(out))
"""


def diagnose_remote_rpc(node_cfg, timeout=6.0):
    """Inspect remote loopback RPC port & non-secret conf flags to explain Connection reset errors."""
    payload = json.dumps({
        "network": node_cfg.get("network", "mainnet"),
        "rpc_port": int(node_cfg.get("rpc_port") or 15715),
        "data_dir": node_cfg.get("data_dir", ""),
    })
    try:
        raw = run_remote_python(
            node_cfg.get("host"),
            _REMOTE_DIAG_SCRIPT.format(payload=payload),
            ssh_user=node_cfg.get("ssh_user"),
            ssh_port=node_cfg.get("ssh_port", 22),
            ssh_jump=node_cfg.get("ssh_jump"),
            timeout=timeout,
        )
        info = json.loads(raw or "{}")
    except Exception:
        return ""

    port = info.get("rpc_port", 15715)
    conf = info.get("conf") or {}
    hints = []
    if not info.get("ipv4_open"):
        if info.get("ipv6_open"):
            hints.append(f"port {port} listens only on IPv6 [::1], not 127.0.0.1 (add rpcbind=127.0.0.1)")
        else:
            hints.append(f"remote 127.0.0.1:{port} is NOT listening")
            if conf.get("rpcport"):
                hints.append(f"conf has rpcport={conf['rpcport'][-1]}")
            if conf.get("testnet") and conf["testnet"][-1] == "1":
                hints.append("conf has testnet=1 (port 25715)")
            if not conf.get("server") or conf["server"][-1] == "0":
                hints.append("add server=1 to gridcoinresearch.conf (or start gridcoinresearchd)")
            if conf.get("rpcbind"):
                hints.append(f"conf rpcbind={','.join(conf['rpcbind'])}")
    else:
        if conf.get("rpcssl") and conf["rpcssl"][-1] == "1":
            hints.append("conf has rpcssl=1 (disable SSL inside SSH tunnel)")
        if conf.get("rpcallowip"):
            hints.append(f"conf rpcallowip={','.join(conf['rpcallowip'])} (ensure 127.0.0.1 is allowed)")
    return "; ".join(hints)


_REMOTE_LOG_SCRIPT = """import json, os, sys
cfg = json.loads({payload!r})
network = (cfg.get("network") or "mainnet").strip().lower()
want_test = network in ("test", "testnet")
custom_dir = (cfg.get("data_dir") or "").strip()
max_lines = max(10, min(500, int(cfg.get("max_lines") or 150)))
if custom_dir:
    c_exp = os.path.expanduser(custom_dir)
    if want_test and os.path.basename(c_exp.rstrip("/")).lower() != "testnet":
        candidates = [os.path.join(c_exp, "testnet", "debug.log"), os.path.join(c_exp, "debug.log")]
    else:
        candidates = [os.path.join(c_exp, "debug.log")]
else:
    root_dir = os.path.expanduser("~/.GridcoinResearch")
    candidates = [os.path.join(root_dir, "testnet", "debug.log")] if want_test else [os.path.join(root_dir, "debug.log")]

log_path = next((p for p in candidates if os.path.isfile(p)), candidates[0])
lines = []
if os.path.isfile(log_path):
    try:
        size = os.path.getsize(log_path)
        read_bytes = min(size, max(65536, max_lines * 320))
        with open(log_path, "rb") as f:
            if size > read_bytes:
                f.seek(size - read_bytes)
            chunk = f.read().decode("utf-8", errors="replace")
        raw_lines = chunk.splitlines()
        if size > read_bytes and raw_lines:
            raw_lines = raw_lines[1:]
        lines = raw_lines[-max_lines:]
    except OSError:
        lines = []
sys.stdout.write(json.dumps({{"path": log_path, "lines": lines}}))
"""


def fetch_remote_debug_log(node_cfg, max_lines=150, timeout=8.0):
    """Tail the last N lines of remote debug.log efficiently over SSH ControlMaster."""
    payload = json.dumps({
        "network": node_cfg.get("network", "mainnet"),
        "data_dir": node_cfg.get("data_dir", ""),
        "max_lines": int(max_lines),
    })
    script = _REMOTE_LOG_SCRIPT.format(payload=payload)
    out = run_remote_python(
        node_cfg.get("host"),
        script,
        ssh_user=node_cfg.get("ssh_user"),
        ssh_port=node_cfg.get("ssh_port", 22),
        ssh_jump=node_cfg.get("ssh_jump"),
        timeout=timeout,
    )
    try:
        data = json.loads(out or "{}")
    except json.JSONDecodeError:
        return []
    return list(data.get("lines") or [])


def close_all_sockets():
    """Close all ControlMaster mux sockets, purge in-memory secrets, and remove Windows askpass."""
    global _ASKPASS_PATH
    with _LOCK:
        targets = list(_ACTIVE_TARGETS)
        _ACTIVE_TARGETS.clear()
        _SESSION_SECRETS.clear()
        askpass = _ASKPASS_PATH
        if sys.platform == "win32":
            _ASKPASS_PATH = None

    ctrl_path = get_control_path()
    if ctrl_path and sys.platform != "win32":
        for host, user, port in targets:
            try:
                subprocess.run(
                    ["ssh", "-O", "exit", "-o", f"ControlPath={ctrl_path}", "-p", str(port), "--", f"{user}@{host}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=1.5,
                )
            except Exception:
                pass
        sock_dir = get_control_socket_dir()
        if sock_dir and os.path.isdir(sock_dir):
            for p in glob.glob(os.path.join(sock_dir, "mux_*")):
                try:
                    os.unlink(p)
                except OSError:
                    pass

    if sys.platform == "win32" and askpass and os.path.exists(askpass):
        try:
            os.unlink(askpass)
        except OSError:
            pass


atexit.register(close_all_sockets)
