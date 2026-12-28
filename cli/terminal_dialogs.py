"""Interactive cooked-mode TUI dialogs: Inspector, Help, SSH Auth, Log Search, and Settings."""

import getpass
import json

from cli.terminal_theme import BOLD, BRIGHT_CYAN, BRIGHT_GREEN, BRIGHT_RED, BRIGHT_YELLOW, GRAY, RESET
from core import config_manager, gridcoin_rpc, ssh_remote
from core.help_text import format_help_plain
from core.themes import PRESET_THEMES


def _clear_screen():
    print("\033[2J\033[H", end="", flush=True)


def show_help_view():
    _clear_screen()
    print(f"{BOLD}{BRIGHT_CYAN}GRIDCOIN MONITOR — HELP & SHORTCUTS{RESET}\n")
    print(format_help_plain())
    print(f"\n{GRAY}Press Enter to return...{RESET}", end="", flush=True)
    try:
        input()
    except (EOFError, KeyboardInterrupt):
        pass


def show_detail_inspector(title, item):
    _clear_screen()
    print(f"{BOLD}{BRIGHT_CYAN}{title}{RESET}\n")
    raw = item.get("raw", item) if isinstance(item, dict) else item
    txt = json.dumps(raw, indent=2, default=str)
    lines = txt.splitlines()
    for ln in lines[:45]:
        print(ln)
    if len(lines) > 45:
        print(f"{GRAY}... ({len(lines) - 45} more lines truncated){RESET}")
    print(f"\n{GRAY}Press Enter to return...{RESET}", end="", flush=True)
    try:
        input()
    except (EOFError, KeyboardInterrupt):
        pass


def prompt_ssh_secret(node_cfg):
    _clear_screen()
    user = node_cfg.get("ssh_user") or getpass.getuser()
    host = node_cfg.get("host") or ""
    print(f"{BOLD}{BRIGHT_CYAN}SSH AUTHENTICATION (MEMORY-ONLY){RESET}\n")
    print(f"Node: {node_cfg.get('name', host)}  ({user}@{host}:{node_cfg.get('ssh_port', 22)})")
    print(f"{GRAY}Stored in memory for this session only (never saved to disk).{RESET}\n")
    try:
        sec = getpass.getpass("SSH key passphrase or password (empty to cancel): ")
    except (EOFError, KeyboardInterrupt):
        return None
    return sec or None


def prompt_log_search(current_query=""):
    _clear_screen()
    print(f"{BOLD}{BRIGHT_CYAN}FILTER DEBUG.LOG{RESET}\n")
    print(f"Current filter: {current_query or '(none)'}")
    try:
        q = input("Keyword (empty to clear): ").strip()
    except (EOFError, KeyboardInterrupt):
        return current_query
    return q


def prompt_settings(cfg):
    """Interactive cooked-mode settings & node editor (1:1 parity with GTK 4 SettingsDialog)."""
    changed = False
    while True:
        _clear_screen()
        nodes = cfg.get("nodes") or [config_manager.default_node()]
        print(f"{BOLD}{BRIGHT_CYAN}GRIDCOIN MONITOR — APP PREFERENCES & NODES{RESET}\n")
        print(f"{BOLD}Configured Nodes:{RESET}")
        for idx, n in enumerate(nodes, 1):
            host = n.get("host", "127.0.0.1")
            mode = "Local RPC" if ssh_remote.is_local_host(host) else (
                f"SSH Jump ({n.get('ssh_jump')})" if n.get("ssh_jump") else "SSH Tunnel"
            )
            print(f"  [{idx}] {n.get('name', host)}  ({host}:{n.get('rpc_port', 15715)}, {n.get('network', 'mainnet')}, {mode})")

        print(
            f"\n{BOLD}Display & Log:{RESET}\n"
            f"  [i] Refresh interval : {cfg.get('refresh_interval', 10)}s\n"
            f"  [b] Recent blocks    : {cfg.get('block_count', 25)}\n"
            f"  [l] debug.log lines  : {cfg.get('log_lines', 8)} (0 = hide)\n"
            f"  [t] Theme preset     : {cfg.get('theme', {}).get('preset', 'Xed Cobalt')}\n"
        )
        print(
            f"{GRAY}Commands: [a] Add node  [e <n>] Edit node  [d <n>] Delete node  [i/b/l/t] Edit setting  [Enter] Save & Back{RESET}"
        )
        try:
            cmd = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            break

        if not cmd:
            break
        low = cmd.lower()

        if low == "a":
            node = _edit_node_prompt(config_manager.default_node("Remote Node", ""))
            if node:
                nodes.append(node)
                cfg["nodes"] = nodes
                changed = True
        elif low.startswith("e"):
            parts = cmd.split()
            try:
                idx = int(parts[1]) - 1 if len(parts) > 1 else int(input("Node number to edit: ").strip()) - 1
                if 0 <= idx < len(nodes):
                    updated = _edit_node_prompt(dict(nodes[idx]))
                    if updated:
                        nodes[idx] = updated
                        cfg["nodes"] = nodes
                        changed = True
            except (ValueError, EOFError, KeyboardInterrupt):
                pass
        elif low.startswith("d"):
            if len(nodes) <= 1:
                print(f"{BRIGHT_YELLOW}Cannot delete the last remaining node.{RESET}")
                input("Press Enter...")
                continue
            parts = cmd.split()
            try:
                idx = int(parts[1]) - 1 if len(parts) > 1 else int(input("Node number to delete: ").strip()) - 1
                if 0 <= idx < len(nodes):
                    nodes.pop(idx)
                    cfg["nodes"] = nodes
                    changed = True
            except (ValueError, EOFError, KeyboardInterrupt):
                pass
        elif low == "i":
            try:
                v = int(input(f"Refresh interval seconds [2-120] ({cfg.get('refresh_interval', 10)}): ").strip())
                cfg["refresh_interval"] = max(2, min(120, v))
                changed = True
            except (ValueError, EOFError, KeyboardInterrupt):
                pass
        elif low == "b":
            try:
                v = int(input(f"Recent blocks count [5-100] ({cfg.get('block_count', 25)}): ").strip())
                cfg["block_count"] = max(5, min(100, v))
                changed = True
            except (ValueError, EOFError, KeyboardInterrupt):
                pass
        elif low == "l":
            try:
                v = int(input(f"debug.log visible lines [0-40, 0=hide] ({cfg.get('log_lines', 8)}): ").strip())
                cfg["log_lines"] = max(0, min(40, v))
                changed = True
            except (ValueError, EOFError, KeyboardInterrupt):
                pass
        elif low == "t":
            names = list(PRESET_THEMES.keys())
            cur = cfg.get("theme", {}).get("preset", "Xed Cobalt")
            nxt = names[(names.index(cur) + 1) % len(names)] if cur in names else names[0]
            cfg["theme"] = {"preset": nxt, **PRESET_THEMES[nxt]}
            changed = True

    if changed:
        config_manager.save_config(cfg)
    return changed


def _edit_node_prompt(node):
    print(f"\n{BOLD}Edit Gridcoin Node (Enter keeps current value):{RESET}")
    try:
        name = input(f"  Display Name [{node.get('name', '')}]: ").strip() or node.get("name", "Node")
        host = input(f"  Host (127.0.0.1 or SSH server) [{node.get('host', '127.0.0.1')}]: ").strip() or node.get("host", "127.0.0.1")
        net = input(f"  Network (mainnet/testnet) [{node.get('network', 'mainnet')}]: ").strip().lower() or node.get("network", "mainnet")
        net = "testnet" if net == "testnet" else "mainnet"
        def_p = 25715 if net == "testnet" else 15715
        cur_p = node.get("rpc_port") or def_p
        rpc_p_raw = input(f"  RPC Port [{cur_p}]: ").strip()
        rpc_port = ssh_remote.validate_ssh_port(rpc_p_raw or cur_p, label="RPC port")

        suser = node.get("ssh_user", "")
        sport = node.get("ssh_port", 22)
        sjump = node.get("ssh_jump", "")
        if not ssh_remote.is_local_host(host):
            ssh_remote.validate_ssh_host(host)
            suser = input(f"  SSH User (empty=current) [{suser}]: ").strip() or suser
            if suser:
                ssh_remote.validate_ssh_user(suser)
            sp_raw = input(f"  SSH Port [{sport}]: ").strip()
            sport = ssh_remote.validate_ssh_port(sp_raw or sport, label="SSH port")
            sj_raw = input(f"  SSH Jump/Bastion (optional, '-' to clear) [{sjump}]: ").strip()
            if sj_raw == "-":
                sjump = ""
            elif sj_raw:
                ssh_remote.validate_ssh_jump(sj_raw)
                sjump = sj_raw

        ddir_raw = input(f"  Data dir (empty=~/.GridcoinResearch, '-' to clear) [{node.get('data_dir', '')}]: ").strip()
        ddir = "" if ddir_raw == "-" else (ddir_raw or node.get("data_dir", ""))

        ruser_raw = input(f"  Manual rpcuser (optional, leave empty for .cookie, '-' to clear) [{node.get('rpc_user', '')}]: ").strip()
        ruser = "" if ruser_raw == "-" else (ruser_raw or node.get("rpc_user", ""))
        rpass = node.get("rpc_password", "")
        if ruser:
            rp = getpass.getpass("  Manual rpcpassword (Enter keeps current): ")
            if rp:
                rpass = rp
        else:
            rpass = ""
    except ValueError as exc:
        print(f"{BRIGHT_RED}Validation error: {exc}{RESET}")
        try:
            input("Press Enter...")
        except (EOFError, KeyboardInterrupt):
            pass
        return None
    except (EOFError, KeyboardInterrupt):
        return None

    return config_manager.normalize_node({
        "name": name,
        "host": host,
        "rpc_port": rpc_port,
        "network": net,
        "data_dir": ddir,
        "ssh_user": suser,
        "ssh_port": sport,
        "ssh_jump": sjump,
        "rpc_user": ruser,
        "rpc_password": rpass,
    })
