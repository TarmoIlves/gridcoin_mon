"""Interactive cooked-mode TUI dialogs facade (Inspector, Help, SSH Auth, Settings + re-exports)."""

import getpass
import json

from cli.terminal_explorer import (
    _show_decoded_tx_tui,
    prompt_block_explorer,
    prompt_cpid_inspector,
    prompt_project_inspector,
    prompt_superblock_analysis,
)
from cli.terminal_chain_feed import prompt_chain_feed
from cli.terminal_mempool import prompt_mempool
from cli.terminal_network_health import prompt_network_health
from cli.terminal_ops import (
    _fmt_bytes_tui,
    prompt_add_peer,
    prompt_banned_peers,
    prompt_conf_editor,
    prompt_create_poll,
    prompt_export_transactions,
    prompt_mrc_claim,
    prompt_peer_action,
    prompt_poll_vote,
    prompt_rpc_console,
    prompt_stop_daemon,
    show_daemon_info,
    show_sidestakes,
    show_statistics_charts,
)
from cli.terminal_theme import BOLD, BRIGHT_CYAN, BRIGHT_GREEN, BRIGHT_RED, BRIGHT_YELLOW, GRAY, RESET
from cli.terminal_wallet import (
    _parse_index_list,
    prompt_address_book,
    prompt_backup_wallet,
    prompt_beacon_status,
    prompt_receive_addresses,
    prompt_send_grc,
    prompt_sign_verify,
    prompt_utxo_health,
    prompt_wallet_security,
    prompt_wallet_unlock,
)
from core import config_manager, gridcoin_rpc, ssh_remote, wallet_actions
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


def show_detail_inspector(title, item, cfg=None, is_testnet=False, node_cfg=None):
    from core import address_book

    _clear_screen()
    print(f"{BOLD}{BRIGHT_CYAN}{title}{RESET}\n")
    raw = item.get("raw", item) if isinstance(item, dict) else item
    txt = json.dumps(raw, indent=2, default=str)
    lines = txt.splitlines()
    for ln in lines[:45]:
        print(ln)
    if len(lines) > 45:
        print(f"{GRAY}... ({len(lines) - 45} more lines truncated){RESET}")

    tx_addr = str(item.get("address") or "").strip() if (isinstance(item, dict) and item.get("txid")) else ""
    tx_bhash = str(item.get("blockhash") or "").strip() if (isinstance(item, dict) and item.get("txid")) else ""
    actions = []
    existing = None
    if cfg is not None and tx_addr:
        existing = next((e for e in address_book.list_contacts(cfg) if e["address"] == tx_addr), None)
        act_lbl = "Edit contact in Address Book" if existing else "Save address to Address Book"
        actions.append(f"[a] {act_lbl} ({tx_addr})")
    if node_cfg is not None and tx_bhash:
        actions.append("[b] Inspect Block")

    if actions:
        try:
            cmd = input(f"\n{GRAY}{'  |  '.join(actions)}  |  [Enter] Return: {RESET}").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return ""
        if cmd == "b" and node_cfg is not None and tx_bhash:
            prompt_block_explorer(node_cfg, initial_query=tx_bhash, is_testnet=is_testnet)
            return ""
        if cmd == "a" and cfg is not None and tx_addr:
            def_lbl = existing["label"] if existing else str(item.get("label") or "")
            def_note = existing.get("note", "") if existing else ""
            def_net = existing["network"] if existing else ("testnet" if is_testnet else "mainnet")
            try:
                lbl = input(f"Contact label [{def_lbl}]: ").strip() or def_lbl
                if not lbl:
                    return ""
                net = input(f"Network [mainnet/testnet/any] ({def_net}): ").strip() or def_net
                note = input(f"Optional note [{def_note}]: ").strip() or def_note
            except (EOFError, KeyboardInterrupt):
                return ""
            ok, msg = address_book.upsert_contact(cfg, lbl, tx_addr, network=net, note=note)
            print(f"\n{BRIGHT_GREEN if ok else BRIGHT_RED}{msg}{RESET}")
            try:
                input("Press Enter to return...")
            except (EOFError, KeyboardInterrupt):
                pass
            return msg if ok else ""
        return ""

    print(f"\n{GRAY}Press Enter to return...{RESET}", end="", flush=True)
    try:
        input()
    except (EOFError, KeyboardInterrupt):
        pass
    return ""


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

        pend_str = (
            "OFF"
            if not cfg.get("alert_pending_research", True)
            else f">={float(cfg.get('alert_pending_threshold', 500.0)):,.0f} GRC"
        )
        print(
            f"\n{BOLD}Display & Log:{RESET}\n"
            f"  [i] Refresh interval : {cfg.get('refresh_interval', 10)}s\n"
            f"  [b] Recent blocks    : {cfg.get('block_count', 25)}\n"
            f"  [l] debug.log lines  : {cfg.get('log_lines', 8)} (0 = hide)\n"
            f"  [t] Theme preset     : {cfg.get('theme', {}).get('preset', 'Gridcoin')}\n"
            f"  [w] Safety alerts    : Unlocked={'ON' if cfg.get('alert_fully_unlocked', True) else 'OFF'} | "
            f"Beacon<14d={'ON' if cfg.get('alert_beacon_expiring', True) else 'OFF'} | "
            f"Pending={pend_str}\n"
        )
        print(
            f"{GRAY}Commands: [a] Add node  [e <n>] Edit node  [d <n>] Delete node  [i/b/l/t/w] Settings  [Enter] Save & Back{RESET}"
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
            if _prompt_theme_picker(cfg):
                changed = True
        elif low == "w":
            if _prompt_alert_settings(cfg):
                changed = True

    if changed:
        config_manager.save_config(cfg)
    return changed


def _prompt_theme_picker(cfg):
    """Interactive TUI Theme Preset Preview & Picker (1:1 parity with GTK 4 Theme tab)."""
    from core.themes import hex_to_rgb
    from cli.terminal_charts import supports_truecolor

    names = list(PRESET_THEMES.keys())
    tc = supports_truecolor()
    changed = False

    def _preview_strip(bg_hex, acc_hex, label):
        if tc:
            br, bg_c, bb = hex_to_rgb(bg_hex, (0, 27, 51))
            ar, ag, ab = hex_to_rgb(acc_hex, (0, 215, 255))
            bg_esc = f"\033[48;2;{br};{bg_c};{bb}m"
            ac_esc = f"\033[38;2;{ar};{ag};{ab}m"
            fg_esc = "\033[38;2;230;240;248m"
            return (
                f"{bg_esc}{ac_esc} ⬢ Gridcoin Monitor {fg_esc}│ "
                f"{ac_esc}48,250 GRC {fg_esc}│ Mag 142.5 │ {label:<12} {RESET}"
            )
        return f"[{bg_hex} / {acc_hex}]  ⬢ Gridcoin Monitor │ 48,250 GRC │ {label}"

    while True:
        _clear_screen()
        th = cfg.get("theme") or {}
        cur = th.get("preset", "Gridcoin")
        print(f"{BOLD}{BRIGHT_CYAN}COLOR THEME PRESETS — LIVE PREVIEW{RESET}\n")
        for idx, pname in enumerate(names, 1):
            spec = PRESET_THEMES[pname]
            mark = f"{BRIGHT_GREEN}▸{RESET}" if pname == cur else " "
            strip = _preview_strip(spec["bg_hex"], spec["accent_hex"], pname)
            print(f"  {mark} [{idx}] {strip}  {GRAY}{spec['bg_hex']} / {spec['accent_hex']}{RESET}")
        c_mark = f"{BRIGHT_GREEN}▸{RESET}" if cur == "Custom" else " "
        c_bg = th.get("bg_hex", "#160d29")
        c_ac = th.get("accent_hex", "#b08cff")
        print(f"  {c_mark} [c] {_preview_strip(c_bg, c_ac, 'Custom')}  {GRAY}{c_bg} / {c_ac}{RESET}")

        try:
            cmd = input(f"\n{GRAY}Pick [1-{len(names)}], [c] Custom hex, or [Enter] Back: {RESET}").strip().lower()
        except (EOFError, KeyboardInterrupt):
            break
        if not cmd:
            break
        if cmd.isdigit():
            i = int(cmd) - 1
            if 0 <= i < len(names):
                chosen = names[i]
                cfg["theme"] = {"preset": chosen, **PRESET_THEMES[chosen]}
                changed = True
                break
        elif cmd == "c":
            try:
                nbg = input(f"  Background hex [{c_bg}]: ").strip() or c_bg
                nac = input(f"  Accent hex [{c_ac}]: ").strip() or c_ac
            except (EOFError, KeyboardInterrupt):
                continue
            cfg["theme"] = {"preset": "Custom", "bg_hex": nbg, "accent_hex": nac}
            changed = True
    return changed


def _prompt_alert_settings(cfg):
    """Interactive TUI submenu to toggle Wallet Safety Alerts & pending threshold."""
    changed = False
    toggles = [
        ("1", "alert_fully_unlocked", "Critical alert when wallet is left fully Unlocked"),
        ("2", "alert_beacon_expiring", "Warn when beacon expires in < 14 days"),
        ("3", "alert_new_stake", "Notify when a new stake is earned"),
        ("4", "alert_zero_peers", "Warn when 0 P2P peers connected"),
        ("5", "alert_node_offline", "Alert when node goes offline"),
        ("6", "alert_sync_stalled", "Warn when block sync stalls"),
        ("7", "alert_pending_research", "Alert when pending research reaches threshold"),
    ]
    while True:
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}WALLET SAFETY ALERTS SETTINGS{RESET}\n")
        for key, ckey, desc in toggles:
            val = bool(cfg.get(ckey, True))
            st = f"{BRIGHT_GREEN}ON {RESET}" if val else f"{GRAY}OFF{RESET}"
            print(f"  [{key}] {st}  {desc}")
        th = float(cfg.get("alert_pending_threshold", 500.0))
        th_state = "" if cfg.get("alert_pending_research", True) else f" {GRAY}(alert disabled){RESET}"
        print(f"  [p] Pending Research threshold: {BRIGHT_YELLOW}{th:,.0f} GRC{RESET}{th_state}")
        try:
            cmd = input("\nToggle [1-7], [p] Threshold, or [Enter] Back: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            break
        if not cmd:
            break
        matched = False
        for key, ckey, _ in toggles:
            if cmd == key:
                cfg[ckey] = not bool(cfg.get(ckey, True))
                changed = True
                matched = True
                break
        if not matched and cmd == "p":
            try:
                nv = float(input(f"Pending reward threshold in GRC (0=off) [{th:.0f}]: ").strip())
                cfg["alert_pending_threshold"] = max(0.0, nv)
                changed = True
            except (ValueError, EOFError, KeyboardInterrupt):
                pass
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
