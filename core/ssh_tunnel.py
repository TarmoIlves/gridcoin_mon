"""Mandatory encrypted OpenSSH local port-forwarding tunnel manager (Variant B).

Remote gridcoinresearchd daemons remain bound strictly to 127.0.0.1:<rpc_port>.
All non-loopback nodes connect exclusively through an OpenSSH tunnel:
  ssh -N -L 127.0.0.1:<local_ephemeral>:127.0.0.1:<remote_rpc_port> [-J jump] -p <ssh_port> -- user@host
"""

import atexit
import getpass
import os
import socket
import subprocess
import sys
import threading
import time

from core import ssh_remote
from core.config_manager import redact_secrets

_LOCK = threading.Lock()
_KEY_LOCKS = {}
_TUNNELS = {}


def _get_key_lock(key):
    with _LOCK:
        lk = _KEY_LOCKS.get(key)
        if lk is None:
            lk = threading.Lock()
            _KEY_LOCKS[key] = lk
        return lk


def _pick_free_local_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def build_tunnel_command(
    remote_host,
    remote_rpc_port,
    local_port,
    ssh_user=None,
    ssh_port=22,
    ssh_jump=None,
    timeout=6.0,
):
    """Build hardened OpenSSH local port-forwarding command."""
    clean_host = ssh_remote.validate_ssh_host(remote_host, label="SSH tunnel host")
    rpc_port = ssh_remote.validate_ssh_port(remote_rpc_port, label="Gridcoin RPC port")
    loc_port = ssh_remote.validate_ssh_port(local_port, label="local tunnel port")
    jump = ssh_remote.validate_ssh_jump(ssh_jump)
    user = ssh_remote.validate_ssh_user((ssh_user or "").strip() or getpass.getuser(), label="SSH user")
    s_port = ssh_remote.validate_ssh_port(ssh_port or 22, label="SSH port")

    cmd = [
        "ssh",
        "-N",
        "-o", "ExitOnForwardFailure=yes",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=3",
        "-o", f"ConnectTimeout={max(3, int(timeout))}",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "NumberOfPasswordPrompts=1",
    ]
    if jump:
        cmd.extend(["-J", jump])
    forward_spec = f"127.0.0.1:{loc_port}:127.0.0.1:{rpc_port}"
    cmd.extend(["-L", forward_spec, "-p", str(s_port), "--", f"{user}@{clean_host}"])
    return cmd


def _terminate_proc(proc):
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=1.0)
    except Exception:
        pass
    try:
        if proc.stderr is not None:
            proc.stderr.close()
    except Exception:
        pass


def _wait_port_ready(local_port, proc, timeout):
    deadline = time.monotonic() + max(2.0, float(timeout))
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            err = ""
            try:
                err = (proc.stderr.read() or "").strip() if proc.stderr else ""
            except Exception:
                pass
            return False, err or f"SSH tunnel exited ({proc.returncode})"
        try:
            with socket.create_connection(("127.0.0.1", local_port), timeout=0.25):
                return True, ""
        except OSError:
            time.sleep(0.06)
    return False, "SSH tunnel timed out waiting for forwarded port"


def ensure_tunnel(
    remote_host,
    remote_rpc_port,
    ssh_user=None,
    ssh_port=22,
    ssh_jump=None,
    timeout=6.0,
):
    """Ensure an active local forwarded port (127.0.0.1:<port>) to the remote Gridcoin daemon."""
    clean_host = ssh_remote.validate_ssh_host(remote_host, label="SSH tunnel host")
    rpc_port = ssh_remote.validate_ssh_port(remote_rpc_port, label="Gridcoin RPC port")
    user = ssh_remote.validate_ssh_user((ssh_user or "").strip() or getpass.getuser(), label="SSH user")
    s_port = ssh_remote.validate_ssh_port(ssh_port or 22, label="SSH port")
    jump = ssh_remote.validate_ssh_jump(ssh_jump)
    key = (clean_host.lower(), rpc_port, user, s_port, jump)

    with _LOCK:
        existing = _TUNNELS.get(key)
        if existing is not None:
            proc, local_port = existing
            if proc.poll() is None:
                return local_port

    key_lock = _get_key_lock(key)
    with key_lock:
        with _LOCK:
            existing = _TUNNELS.get(key)
            if existing is not None:
                proc, local_port = existing
                if proc.poll() is None:
                    return local_port
                _TUNNELS.pop(key, None)
                _terminate_proc(proc)

        local_port = _pick_free_local_port()
        cmd = build_tunnel_command(
            clean_host,
            rpc_port,
            local_port,
            ssh_user=user,
            ssh_port=s_port,
            ssh_jump=jump,
            timeout=timeout,
        )

        secret = ssh_remote.get_session_secret(clean_host, user, s_port)
        env = os.environ.copy()
        env["SSH_ASKPASS"] = ssh_remote._ensure_askpass()
        env["SSH_ASKPASS_REQUIRE"] = "force"
        env["GRIDCOIN_MON_SSH_SECRET"] = secret
        env.setdefault("DISPLAY", ":0")

        popen_kwargs = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.PIPE,
            "text": True,
            "env": env,
        }
        if sys.platform == "win32":
            if hasattr(subprocess, "CREATE_NO_WINDOW"):
                popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        else:
            popen_kwargs["start_new_session"] = True

        try:
            proc = subprocess.Popen(cmd, **popen_kwargs)
        except FileNotFoundError:
            raise ConnectionError("OpenSSH client ('ssh') not found in PATH")

        ready, err_msg = _wait_port_ready(local_port, proc, timeout=max(float(timeout), 6.0))
        if not ready:
            _terminate_proc(proc)
            err_msg = redact_secrets(err_msg, [secret])
            low = err_msg.lower()
            if any(t in low for t in ("permission denied", "passphrase", "password", "authentication failed")):
                ssh_remote.clear_session_secret(clean_host, user, s_port)
                raise PermissionError(f"SSH authentication required for tunnel to {user}@{clean_host}")
            last_line = err_msg.splitlines()[-1] if err_msg else "SSH tunnel failed"
            raise ConnectionError(f"SSH tunnel error: {last_line}")

        with _LOCK:
            _TUNNELS[key] = (proc, local_port)
        return local_port


def resolve_rpc_endpoint(node_cfg, timeout=6.0):
    """Resolve node_cfg to ('127.0.0.1', port).

    Local hosts connect directly to 127.0.0.1:<rpc_port>.
    Remote hosts ALWAYS use an encrypted SSH tunnel (Variant B).
    """
    raw_host = (node_cfg.get("host") or "127.0.0.1").strip()
    rpc_port = ssh_remote.validate_ssh_port(node_cfg.get("rpc_port") or 15715, label="Gridcoin RPC port")
    if ssh_remote.is_local_host(raw_host):
        return "127.0.0.1", rpc_port

    local_port = ensure_tunnel(
        raw_host,
        rpc_port,
        ssh_user=node_cfg.get("ssh_user"),
        ssh_port=node_cfg.get("ssh_port", 22),
        ssh_jump=node_cfg.get("ssh_jump"),
        timeout=max(float(timeout), 6.0),
    )
    return "127.0.0.1", local_port


def close_all_tunnels():
    """Terminate all active OpenSSH port-forwarding tunnel processes cleanly."""
    with _LOCK:
        entries = list(_TUNNELS.values())
        _TUNNELS.clear()
    for proc, _port in entries:
        _terminate_proc(proc)


atexit.register(close_all_tunnels)
