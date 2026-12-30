"""Interactive cooked-mode TUI dialogs: Inspector, Help, SSH Auth, Log Search, and Settings."""

import getpass
import json

from cli.terminal_theme import BOLD, BRIGHT_CYAN, BRIGHT_GREEN, BRIGHT_RED, BRIGHT_YELLOW, GRAY, RESET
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

        print(
            f"\n{BOLD}Display & Log:{RESET}\n"
            f"  [i] Refresh interval : {cfg.get('refresh_interval', 10)}s\n"
            f"  [b] Recent blocks    : {cfg.get('block_count', 25)}\n"
            f"  [l] debug.log lines  : {cfg.get('log_lines', 8)} (0 = hide)\n"
            f"  [t] Theme preset     : {cfg.get('theme', {}).get('preset', 'Xed Cobalt')}\n"
            f"  [w] Safety alerts    : Unlocked={'ON' if cfg.get('alert_fully_unlocked', True) else 'OFF'} | "
            f"Beacon<14d={'ON' if cfg.get('alert_beacon_expiring', True) else 'OFF'} | "
            f"Pending>={float(cfg.get('alert_pending_threshold', 500.0)):,.0f} GRC\n"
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
        cur = th.get("preset", "Xed Cobalt")
        print(f"{BOLD}{BRIGHT_CYAN}COLOR THEME PRESETS — LIVE PREVIEW{RESET}\n")
        for idx, pname in enumerate(names, 1):
            spec = PRESET_THEMES[pname]
            mark = f"{BRIGHT_GREEN}▸{RESET}" if pname == cur else " "
            strip = _preview_strip(spec["bg_hex"], spec["accent_hex"], pname)
            print(f"  {mark} [{idx}] {strip}  {GRAY}{spec['bg_hex']} / {spec['accent_hex']}{RESET}")
        c_mark = f"{BRIGHT_GREEN}▸{RESET}" if cur == "Custom" else " "
        c_bg = th.get("bg_hex", "#001b33")
        c_ac = th.get("accent_hex", "#00d7ff")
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
    ]
    while True:
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}WALLET SAFETY ALERTS SETTINGS{RESET}\n")
        for key, ckey, desc in toggles:
            val = bool(cfg.get(ckey, True))
            st = f"{BRIGHT_GREEN}ON {RESET}" if val else f"{GRAY}OFF{RESET}"
            print(f"  [{key}] {st}  {desc}")
        th = float(cfg.get("alert_pending_threshold", 500.0))
        print(f"  [p] Pending Research threshold: {BRIGHT_YELLOW}{th:,.0f} GRC{RESET} (0 = disabled)")
        try:
            cmd = input("\nToggle [1-6], [p] Threshold, or [Enter] Back: ").strip().lower()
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


def prompt_wallet_unlock(node_cfg, summary):
    """Interactive cooked-mode Wallet Lock / Unlock prompt (passphrase kept strictly in memory)."""
    _clear_screen()
    s = summary or {}
    lock_state = s.get("lock_state", "locked")
    print(f"{BOLD}{BRIGHT_CYAN}WALLET LOCK / UNLOCK — {node_cfg.get('name', 'Node')}{RESET}\n")

    if lock_state == "unencrypted":
        print(f"{BRIGHT_YELLOW}Wallet is unencrypted (cannot lock/unlock).{RESET}")
        try:
            input("\nPress Enter to return...")
        except (EOFError, KeyboardInterrupt):
            pass
        return ""

    if lock_state in ("staking", "unlocked"):
        print(f"Current status: {BRIGHT_GREEN}{s.get('lock_label', 'Unlocked')}{RESET}")
        try:
            ans = input("\nLock wallet now? [y/N]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return ""
        if ans in ("y", "yes"):
            ok, msg = wallet_actions.lock_wallet(node_cfg)
            c = BRIGHT_GREEN if ok else BRIGHT_RED
            print(f"\n{c}{msg}{RESET}")
            try:
                input("Press Enter to return...")
            except (EOFError, KeyboardInterrupt):
                pass
            return msg if ok else ""
        return ""

    print(f"Current status: {BRIGHT_YELLOW}Locked{RESET}")
    print(f"{GRAY}Passphrase is sent over SSH tunnel / localhost and NEVER written to disk.{RESET}\n")
    try:
        pw = getpass.getpass("Wallet passphrase (empty to cancel): ")
        if not pw:
            return ""
        mode = input("Unlock mode: [1] Staking Only (recommended)  [2] Full (allows sending) [1]: ").strip() or "1"
        staking_only = mode != "2"
        print("\nDuration presets:")
        for idx, (lbl, _secs) in enumerate(wallet_actions.UNLOCK_DURATION_PRESETS, 1):
            print(f"  [{idx}] {lbl}")
        def_idx = len(wallet_actions.UNLOCK_DURATION_PRESETS) if staking_only else 1
        d_raw = input(f"Select duration [1-{len(wallet_actions.UNLOCK_DURATION_PRESETS)}] ({def_idx}): ").strip()
        d_i = (int(d_raw) - 1) if d_raw.isdigit() else (def_idx - 1)
        if not (0 <= d_i < len(wallet_actions.UNLOCK_DURATION_PRESETS)):
            d_i = def_idx - 1
        secs = wallet_actions.UNLOCK_DURATION_PRESETS[d_i][1]
    except (EOFError, KeyboardInterrupt):
        return ""

    ok, msg = wallet_actions.unlock_wallet(node_cfg, pw, timeout_sec=secs, staking_only=staking_only)
    pw = ""
    c = BRIGHT_GREEN if ok else BRIGHT_RED
    print(f"\n{c}{msg}{RESET}")
    try:
        input("Press Enter to return...")
    except (EOFError, KeyboardInterrupt):
        pass
    return msg if ok else ""


def prompt_receive_addresses(node_cfg):
    """View receiving addresses, display Unicode QR codes, or generate a new address."""
    from core import qrcode_gen

    is_test = (node_cfg or {}).get("network") == "testnet"
    unit = "tGRC" if is_test else "GRC"
    while True:
        _clear_screen()
        tag = f" {BRIGHT_YELLOW}[TESTNET]{RESET}" if is_test else ""
        print(f"{BOLD}{BRIGHT_CYAN}RECEIVE {unit} — ADDRESSES ({node_cfg.get('name', 'Node')}){RESET}{tag}\n")
        addrs, err = wallet_actions.list_receive_addresses(node_cfg)
        if err:
            print(f"{BRIGHT_RED}{err}{RESET}")
        elif not addrs:
            print(f"{GRAY}No receiving addresses yet.{RESET}")
        else:
            for idx, item in enumerate(addrs[:25], 1):
                lbl = item["label"] or "(unlabeled)"
                print(f"  {idx:>2}. {lbl:<18} {item['address']}  ({gridcoin_rpc.fmt_grc(item['amount'], 2)} {unit})")

        print(f"\n{GRAY}[1-{min(25, len(addrs))}] Show QR code   [n] Generate new address   [Enter] Return{RESET}")
        try:
            cmd = input("> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return
        if cmd == "n":
            try:
                lbl = input("Optional label for new address: ").strip()
            except (EOFError, KeyboardInterrupt):
                return
            ok, res = wallet_actions.generate_new_address(node_cfg, label=lbl)
            c = BRIGHT_GREEN if ok else BRIGHT_RED
            print(f"\n{c}{'New address: ' + res if ok else res}{RESET}")
            try:
                input("Press Enter...")
            except (EOFError, KeyboardInterrupt):
                return
        elif cmd.isdigit() and addrs:
            idx = int(cmd) - 1
            if 0 <= idx < min(25, len(addrs)):
                item = addrs[idx]
                _clear_screen()
                print(f"{BOLD}{BRIGHT_CYAN}RECEIVE QR CODE — {item['label'] or '(unlabeled)'}{RESET}{tag}\n")
                try:
                    amt_s = input(f"Optional amount in {unit} (blank for address only): ").strip().replace(",", ".")
                except (EOFError, KeyboardInterrupt):
                    return
                payload = item["address"]
                if amt_s:
                    try:
                        val = float(amt_s)
                        if val > 0:
                            payload = f"gridcoin:{item['address']}?amount={val:g}"
                    except ValueError:
                        pass
                try:
                    mat = qrcode_gen.encode_qr(payload)
                    print("\n" + qrcode_gen.render_qr_unicode(mat, quiet=2, invert=True) + "\n")
                    print(f"Payload: {BOLD}{payload}{RESET}")
                except ValueError as exc:
                    print(f"{BRIGHT_RED}{exc}{RESET}")
                try:
                    input("\nPress Enter to return...")
                except (EOFError, KeyboardInterrupt):
                    return
        else:
            return


def prompt_send_grc(node_cfg, summary, cfg=None):
    """Two-step validated Send GRC prompt with Address Book quick-pick and confirmation."""
    from core import address_book

    _clear_screen()
    s = summary or {}
    is_test = bool(s.get("is_testnet")) or (node_cfg or {}).get("network") == "testnet"
    unit = "tGRC" if is_test else "GRC"
    avail = float(s.get("balance") or 0.0)
    tag = f" {BRIGHT_YELLOW}[TESTNET]{RESET}" if is_test else ""
    print(f"{BOLD}{BRIGHT_CYAN}SEND {unit} — {node_cfg.get('name', 'Node')}{RESET}{tag}\n")
    print(f"Available balance: {BRIGHT_GREEN}{gridcoin_rpc.fmt_grc(avail, 6)} {unit}{RESET}")
    lock_state = s.get("lock_state", "locked")
    if lock_state in ("locked", "staking"):
        print(f"{BRIGHT_YELLOW}Warning: Wallet is {s.get('lock_label', lock_state)} — sending requires Full unlock ([U]).{RESET}")

    contacts = address_book.list_contacts(cfg or {}, is_testnet=is_test)
    if contacts:
        print(f"\n{GRAY}Address Book (enter @1..@{len(contacts)} as recipient to pick):{RESET}")
        for idx, c in enumerate(contacts[:10], 1):
            print(f"  @{idx}  {c['label']:<18} {c['address']}")
    print()

    default_to = ""
    try:
        addr = input("Recipient address or @# (empty to cancel): ").strip()
        if not addr:
            return ""
        if addr.startswith("@") and addr[1:].isdigit():
            c_idx = int(addr[1:]) - 1
            if 0 <= c_idx < len(contacts):
                default_to = contacts[c_idx]["label"]
                addr = contacts[c_idx]["address"]
                print(f"{GRAY}Selected: {default_to} -> {addr}{RESET}")
        ok_v, err_v, _info = wallet_actions.validate_address(node_cfg, addr)
        if not ok_v:
            print(f"{BRIGHT_RED}{err_v}{RESET}")
            input("Press Enter...")
            return ""
        amt_raw = input(f"Amount in {unit}: ").strip().replace(",", ".")
        amt = round(float(amt_raw), 8)
        if amt <= 0 or (avail > 0 and amt > avail):
            print(f"{BRIGHT_RED}Invalid amount or exceeds available balance.{RESET}")
            input("Press Enter...")
            return ""
        comment = input("Comment (optional): ").strip()
        comment_to = input(f"Recipient label [{default_to}]: ").strip() or default_to
        print(f"\n{BRIGHT_YELLOW}Confirm irreversible {unit} transfer:{RESET}")
        print(f"  Recipient : {addr}")
        print(f"  Amount    : {amt:.8f} {unit}")
        if comment:
            print(f"  Comment   : {comment}")
        confirm = input("\nType YES to broadcast transaction: ").strip()
    except (ValueError, EOFError, KeyboardInterrupt):
        return ""

    if confirm != "YES":
        return ""

    ok, res = wallet_actions.send_grc(node_cfg, addr, amt, comment=comment, comment_to=comment_to)
    c = BRIGHT_GREEN if ok else BRIGHT_RED
    print(f"\n{c}{'Sent! TxID: ' + res if ok else res}{RESET}")
    try:
        input("Press Enter to return...")
    except (EOFError, KeyboardInterrupt):
        pass
    return f"Sent {amt:.4f} {unit}" if ok else ""


def prompt_beacon_status(node_cfg):
    """Inspect beaconstatus (clean Details view + optional Raw JSON toggle) and advertise/renew."""
    show_raw = False
    data, err = wallet_actions.get_beacon_status(node_cfg)
    while True:
        _clear_screen()
        is_test = (node_cfg or {}).get("network") == "testnet"
        tag = f" {BRIGHT_YELLOW}[TESTNET]{RESET}" if is_test else ""
        print(f"{BOLD}{BRIGHT_CYAN}RESEARCHER BEACON STATUS — {node_cfg.get('name', 'Node')}{RESET}{tag}\n")
        if err:
            print(f"{BRIGHT_RED}{err}{RESET}")
        elif show_raw:
            print(f"{GRAY}(Raw JSON view){RESET}\n")
            txt = json.dumps(data, indent=2, default=str)
            for ln in txt.splitlines()[:38]:
                print(ln)
        else:
            headline, kind, sections = wallet_actions.format_beacon_details(data)
            h_col = BRIGHT_GREEN if kind == "ok" else (BRIGHT_YELLOW if kind == "warn" else GRAY)
            print(f"{BOLD}{h_col}{headline}{RESET}\n")
            col_map = {
                "ok": BRIGHT_GREEN,
                "warn": BRIGHT_YELLOW,
                "err": BRIGHT_RED,
                "accent": BRIGHT_CYAN,
                "muted": GRAY,
            }
            for sec_title, rows in sections:
                print(f"{BOLD}{sec_title}{RESET}")
                for k, v, rkind in rows:
                    vc = col_map.get(rkind, "")
                    print(f"  {GRAY}{k:<20}{RESET} {vc}{v}{RESET}")
                print()

        view_lbl = "Details view" if show_raw else "Raw JSON"
        print(f"\n{GRAY}[j] {view_lbl}   [a] Advertise / Renew Beacon   [r] Refresh   [Enter] Return{RESET}")
        try:
            cmd = input("> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return ""
        if cmd == "j":
            show_raw = not show_raw
            continue
        if cmd == "r":
            data, err = wallet_actions.get_beacon_status(node_cfg)
            continue
        if cmd != "a":
            return ""
        try:
            ans = input("Send `advertisebeacon` (requires Full wallet unlock + small fee)? [y/N]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return ""
        if ans not in ("y", "yes"):
            continue
        ok, res = wallet_actions.advertise_beacon(node_cfg)
        c = BRIGHT_GREEN if ok else BRIGHT_RED
        print(f"\n{c}{json.dumps(res, indent=2, default=str) if ok else res}{RESET}")
        try:
            input("Press Enter to return...")
        except (EOFError, KeyboardInterrupt):
            pass
        return "Beacon advertised" if ok else ""


def prompt_backup_wallet(node_cfg):
    """Trigger server-side `backupwallet` with confirmation."""
    _clear_screen()
    print(f"{BOLD}{BRIGHT_CYAN}BACKUP WALLET — {node_cfg.get('name', 'Node')}{RESET}\n")
    print("This runs `backupwallet` on the daemon, saving timestamped backups of")
    print("wallet.dat, gridcoinresearch.conf, and gridcoinsettings.json into walletbackups/.\n")
    try:
        ans = input("Run backupwallet now? [y/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return ""
    if ans not in ("y", "yes"):
        return ""
    ok, res = wallet_actions.backup_wallet(node_cfg)
    c = BRIGHT_GREEN if ok else BRIGHT_RED
    print(f"\n{c}{json.dumps(res, indent=2, default=str) if ok else res}{RESET}")
    try:
        input("Press Enter to return...")
    except (EOFError, KeyboardInterrupt):
        pass
    return "Wallet backup completed" if ok else ""


def prompt_poll_vote(node_cfg, poll, summary):
    """Display live poll results (`getpollresults`) and allow casting a vote (`votebyid`)."""
    _clear_screen()
    print(f"{BOLD}{BRIGHT_CYAN}POLL RESULTS & VOTING{RESET}\n")
    print(f"{BOLD}{poll.get('title', '(untitled)')}{RESET}")
    if poll.get("question"):
        print(f"Question : {poll['question']}")
    print(
        f"{GRAY}Type: {poll.get('poll_type', '-')} | Mode: {poll.get('response_type', '-')} | "
        f"Expires: {poll.get('expiration', '-')}{RESET}\n"
    )

    res, err = gridcoin_rpc.get_poll_results(node_cfg, poll.get("id"))
    expired = False
    if err or not isinstance(res, dict):
        print(f"{BRIGHT_YELLOW}{err or 'Could not fetch detailed poll results.'}{RESET}\n")
        resp_by_id = {}
        tot_w = 0.0
    else:
        expired = bool(res.get("poll_expired"))
        tot_w = float(res.get("total_weight") or 0.0)
        avw = res.get("vote_percent_avw")
        avw_s = f" | AVW: {float(avw):.1f}%" if avw is not None else ""
        print(
            f"Status: {'Finished' if expired else BRIGHT_GREEN + 'Active' + RESET} | "
            f"Votes: {res.get('votes', 0)}{avw_s} | Leading: {res.get('top_choice') or '-'}\n"
        )
        resp_by_id = {int(r.get("id") or 0): r for r in (res.get("responses") or []) if isinstance(r, dict)}

    for ch in (poll.get("choices") or []):
        cid = int(ch.get("id") or 0)
        clbl = ch.get("label") or f"Choice {cid}"
        r = resp_by_id.get(cid, {})
        w_v = float(r.get("weight") or 0.0)
        pct = (w_v / tot_w * 100.0) if tot_w > 0 else 0.0
        bar = "█" * int(round(pct / 5.0)) + "─" * (20 - int(round(pct / 5.0)))
        print(f"  [{cid}] {clbl:<32} [{bar}] {pct:5.1f}% ({r.get('votes', 0)}v)")

    if expired:
        print(f"\n{GRAY}This poll is finished. Press Enter to return...{RESET}", end="", flush=True)
        try:
            input()
        except (EOFError, KeyboardInterrupt):
            pass
        return ""

    lock_state = (summary or {}).get("lock_state", "locked")
    if lock_state in ("locked", "staking"):
        print(f"\n{BRIGHT_YELLOW}Note: Voting requires Full wallet unlock ([U]) and a tiny tx fee.{RESET}")

    hint = "comma-separated choice IDs" if poll.get("is_multi") else "choice ID"
    try:
        raw = input(f"\nEnter {hint} to vote (empty to return): ").strip()
        if not raw:
            return ""
        choice_ids = [int(tok.strip()) for tok in raw.replace(",", " ").split() if tok.strip()]
        if not choice_ids:
            return ""
        ans = input(f"Confirm vote for choice(s) {choice_ids}? [y/N]: ").strip().lower()
    except (ValueError, EOFError, KeyboardInterrupt):
        return ""

    if ans not in ("y", "yes"):
        return ""

    ok, out = gridcoin_rpc.vote_poll(node_cfg, poll.get("id"), choice_ids)
    c = BRIGHT_GREEN if ok else BRIGHT_RED
    print(f"\n{c}{'Vote submitted! ' + json.dumps(out, default=str) if ok else out}{RESET}")
    try:
        input("Press Enter to return...")
    except (EOFError, KeyboardInterrupt):
        pass
    return "Poll vote submitted" if ok else ""


def prompt_rpc_console(node_cfg, is_testnet=False):
    """Interactive cooked-mode JSON-RPC console REPL with strict secret redaction."""
    from core import rpc_console

    _clear_screen()
    node_name = (node_cfg or {}).get("name") or (node_cfg or {}).get("host") or "Node"
    tag = f" {BRIGHT_YELLOW}[TESTNET]{RESET}" if is_testnet or (node_cfg or {}).get("network") == "testnet" else ""
    print(f"{BOLD}{BRIGHT_CYAN}RPC CONSOLE — {node_name}{RESET}{tag}")
    print(f"{GRAY}Quick commands: {', '.join(rpc_console.QUICK_COMMANDS)}")
    print(f"Type 'history' for redacted history, or blank/'exit' to return.{RESET}\n")

    history = []
    while True:
        try:
            raw = input(f"{BOLD}{BRIGHT_CYAN}rpc>{RESET} ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not raw or raw.lower() in ("exit", "quit", "q"):
            break
        if raw.lower() == "clear":
            _clear_screen()
            continue
        if raw.lower() == "history":
            if not history:
                print(f"{GRAY}(history empty){RESET}\n")
            else:
                for i, h_cmd in enumerate(history, 1):
                    print(f"  {GRAY}{i:>2}.{RESET} {h_cmd}")
                print()
            continue

        safe_cmd = rpc_console.format_command_for_history(raw)
        if safe_cmd:
            history.append(safe_cmd)
            if len(history) > 50:
                history = history[-50:]

        res = rpc_console.execute_rpc_command(node_cfg, raw, timeout=12.0)
        if res.get("ok"):
            print(f"{res.get('output', '')}\n")
        else:
            print(f"{BRIGHT_RED}Error: {res.get('output', '')}{RESET}\n")


def _fmt_bytes_tui(n):
    val = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return "0 B"


def show_daemon_info(node_cfg, release_info=None):
    """Display Backend Daemon Info & Gridcoin official release status in cooked mode."""
    from core import daemon_update

    rel = dict(release_info) if isinstance(release_info, dict) else None
    while True:
        _clear_screen()
        node_name = (node_cfg or {}).get("name") or (node_cfg or {}).get("host") or "Node"
        print(f"{BOLD}{BRIGHT_CYAN}BACKEND DAEMON INFO — {node_name}{RESET}\n")
        print(f"{GRAY}Fetching daemon diagnostics...{RESET}")
        try:
            info = gridcoin_rpc.get_daemon_info(node_cfg, timeout=8.0)
        except Exception as exc:
            print(f"\n{BRIGHT_RED}Error: {exc}{RESET}\n")
            try:
                input("Press Enter to return...")
            except (EOFError, KeyboardInterrupt):
                pass
            return rel

        if not rel or not rel.get("ok"):
            rel = daemon_update.fetch_latest_gridcoin_release(force=False, timeout=6.0)
        cmp_res = daemon_update.compare_daemon_to_release(info, rel)

        _clear_screen()
        t_tag = f" {BRIGHT_YELLOW}[TESTNET]{RESET}" if info.get("is_testnet") else ""
        print(f"{BOLD}{BRIGHT_CYAN}BACKEND DAEMON INFO — {node_name}{RESET}{t_tag}\n")

        st = cmp_res.get("status")
        st_col = (
            BRIGHT_RED if st == "mandatory_update"
            else BRIGHT_YELLOW if st == "leisure_update"
            else BRIGHT_GREEN if st == "up_to_date"
            else BRIGHT_CYAN
        )
        rows = [
            ("Client / Version", info.get("subversion") or "gridcoinresearchd"),
            ("Protocol / Offset", f"protocol {info.get('protocolversion', '-')}  •  timeoffset {int(info.get('timeoffset') or 0):+d}s"),
        ]
        clk = info.get("clock_stats")
        if isinstance(clk, dict):
            q_col = BRIGHT_GREEN if clk.get("time_quorum") else BRIGHT_YELLOW
            q_lbl = "Active (Network Quorum)" if clk.get("time_quorum") else "Local Clock Fallback (No Peer Quorum)"
            rows.append((
                "Clock Quorum",
                f"{q_col}{q_lbl}{RESET}  •  median {int(clk.get('peer_median') or 0):+d}s  •  "
                f"lead>16s: {int(clk.get('lead_over_16') or 0)}/{int(clk.get('blocks_seen') or 0):,}",
            ))
        rows.extend([
            ("Release Status", f"{st_col}{cmp_res.get('summary_line', '-')}{RESET}"),
            ("Latest Release", cmp_res.get("release_name") or "-"),
            ("Release URL", cmp_res.get("release_url") or daemon_update.GRIDCOIN_RELEASES_URL),
            ("Chain", f"{info.get('chain', 'main').upper()} (TESTNET)" if info.get("is_testnet") else str(info.get("chain", "main")).title()),
            ("Blocks / Headers", f"{info.get('blocks', 0):,} / {info.get('headers', 0):,}  ({info.get('sync_pct', 0.0):.2f}%)"),
            ("Superblock", f"#{info.get('superblock_height', 0):,}  (age: {info.get('superblock_age_str', 'N/A')})"),
            ("Peers (In / Out)", f"{info.get('connections', 0)} total  ({info.get('inbound_peers', 0)} in / {info.get('outbound_peers', 0)} out)"),
            ("Network Traffic", f"Recv {_fmt_bytes_tui(info.get('bytes_recv', 0))}  /  Sent {_fmt_bytes_tui(info.get('bytes_sent', 0))}"),
            ("Transport", info.get("transport") or "-"),
            ("Auth Source", info.get("auth_source") or "-"),
            ("Wallet Version", f"{info.get('walletversion', '-')}  •  {info.get('txcount', 0):,} txs  •  keypool {info.get('keypoolsize', 0):,}"),
            ("Daemon Warnings", info.get("warnings") or "None"),
        ])
        for k, v in rows:
            print(f"  {GRAY}{k:<22}{RESET} {v}")

        try:
            cmd = input(f"\n{GRAY}[r] Re-check GitHub releases  |  [Enter] Return: {RESET}").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return rel
        if cmd == "r":
            rel = daemon_update.fetch_latest_gridcoin_release(force=True, timeout=6.0)
            continue
        return rel


def prompt_export_transactions(txs, earnings_summary, node_name="node", chain="main"):
    """Interactive TUI prompt to export loaded transactions to CSV or JSON."""
    import os
    from core import earnings

    _clear_screen()
    unit = "tGRC" if str(chain).lower() in ("test", "testnet") else "GRC"
    print(f"{BOLD}{BRIGHT_CYAN}EXPORT TRANSACTIONS — {node_name}{RESET}\n")
    print(f"Loaded transactions : {len(txs or [])}")
    print(f"Earnings summary    : {earnings.format_earnings_bar(earnings_summary, unit=unit)}\n")
    try:
        fmt = input("Format [1=CSV, 2=JSON] (default 1): ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return ""
    is_json = fmt in ("2", "json", "j")
    ext = "json" if is_json else "csv"
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in (node_name or "node")).strip("_") or "node"
    default_path = os.path.expanduser(f"~/gridcoin_txs_{safe}.{ext}")
    try:
        path = input(f"Output path [{default_path}]: ").strip() or default_path
    except (EOFError, KeyboardInterrupt):
        return ""
    try:
        if is_json:
            saved = earnings.export_transactions_json(txs, path, summary=earnings_summary, node_name=node_name, chain=chain)
        else:
            saved = earnings.export_transactions_csv(txs, path)
        print(f"\n{BRIGHT_GREEN}Exported {len(txs or [])} transaction(s) to {saved}{RESET}")
        msg = f"Exported -> {os.path.basename(saved)}"
    except OSError as exc:
        print(f"\n{BRIGHT_RED}Export failed: {exc}{RESET}")
        msg = ""
    try:
        input("Press Enter to return...")
    except (EOFError, KeyboardInterrupt):
        pass
    return msg


def prompt_mrc_claim(node_cfg, summary=None):
    """GridcoinStats-style MRC Fee/Loss/Wait-Savings Calculator + Dry-Run & Confirmed `createmrcrequest`."""
    from core import node_ops

    is_test = bool((summary or {}).get("is_testnet")) or (node_cfg or {}).get("network") == "testnet"
    unit = "tGRC" if is_test else "GRC"
    _clear_screen()
    tag = f" {BRIGHT_YELLOW}[TESTNET]{RESET}" if is_test else ""
    print(f"{BOLD}{BRIGHT_CYAN}MANUAL REWARD CLAIM (MRC) & FEE CALCULATOR — {node_cfg.get('name', 'Node')}{RESET}{tag}\n")
    print(f"{GRAY}Fetching live getmrcinfo, magnitude & pending accrual (works with locked wallet)...{RESET}")
    dash, err = node_ops.fetch_mrc_dashboard(node_cfg, summary=summary)
    if err or not dash:
        print(f"{BRIGHT_RED}MRC dashboard unavailable: {err or 'No data'}{RESET}\n")
        try:
            input("Press Enter to return...")
        except (EOFError, KeyboardInterrupt):
            pass
        return ""

    live_calc = dash["calc"]
    pend = float(live_calc["pending_reward"])
    days = float(live_calc["accrual_days"])
    mag = float(live_calc["magnitude"])
    mag_u = float(live_calc["magnitude_unit"])
    show_json = False
    notice = ""
    last_rpc_out = None

    while True:
        _clear_screen()
        res = node_ops.compute_mrc_fee_schedule(
            pending_reward=pend,
            accrual_days=days,
            magnitude=mag,
            magnitude_unit=mag_u,
        )
        today = res["today"]
        w_mrc = dash.get("wallet_mrc") or {}
        n_mrc = dash.get("network_mrc") or {}

        print(f"{BOLD}{BRIGHT_CYAN}MANUAL REWARD CLAIM (MRC) & FEE CALCULATOR — {node_cfg.get('name', 'Node')}{RESET}{tag}")
        if notice:
            print(f"{BRIGHT_YELLOW}{notice}{RESET}")
        print()

        if show_json:
            payload = last_rpc_out if last_rpc_out is not None else (dash.get("raw") or {})
            lines = json.dumps(payload, indent=2, default=str).splitlines()
            for ln in lines[:44]:
                print(ln)
            if len(lines) > 44:
                print(f"{GRAY}... ({len(lines) - 44} more lines truncated){RESET}")
        else:
            if res["eligible_now"]:
                elig_s = f"{BRIGHT_GREEN}ELIGIBLE NOW{RESET} (Age {days:.1f}d >= 14d minimum)"
            else:
                elig_s = f"{BRIGHT_RED}LOCKED{RESET} — wait {res['days_until_eligible']:.1f}d to reach 14d minimum (100% fee < 14d)"

            print(f"{BOLD}CLAIMING RIGHT NOW (GridcoinStats Breakdown){RESET}")
            print(f"  {GRAY}{'MRC Eligibility:':<24}{RESET} {elig_s}")
            if dash.get("last_payout_utc"):
                print(f"  {GRAY}{'Last Stake / MRC:':<24}{RESET} {dash['last_payout_utc']}  ({dash.get('last_payout_source', '')})")
            print(f"  {GRAY}{'Pending Research:':<24}{RESET} {BRIGHT_CYAN}{pend:,.4f} {unit}{RESET}  (Mag {mag:.2f}  •  +{res['daily_grc']:,.2f} {unit}/day)")
            print(f"  {GRAY}{'Total Fee Lost:':<24}{RESET} {BRIGHT_RED}-{today['fee_grc']:,.4f} {unit}  ({today['fee_pct']:.2f}%){RESET}")
            print(f"  {GRAY}{'Fee Split (80/20):':<24}{RESET} {BRIGHT_YELLOW}Foundation {today['foundation_fee']:,.4f}{RESET}  •  Staker {today['staker_fee']:,.4f} {unit}")
            print(f"  {GRAY}{'Net You Receive:':<24}{RESET} {BRIGHT_GREEN}{today['net_grc']:,.4f} {unit}  ({today['keep_pct']:.2f}% kept){RESET}")
            if today.get("work_days_lost") is not None:
                print(f"  {GRAY}{'Work Equivalent Lost:':<24}{RESET} ~{today['work_days_lost']:.1f} days of crunching")
            if int(w_mrc.get("total_mrcs_paid") or 0) > 0:
                print(
                    f"  {GRAY}{'Your Past MRCs:':<24}{RESET} {int(w_mrc['total_mrcs_paid']):,} paid  •  "
                    f"Net {float(w_mrc['total_net_paid']):,.2f} {unit}  •  Avg Fee {float(w_mrc['avg_fee_pct']):.1f}%"
                )
            if int(n_mrc.get("total_mrcs_paid") or 0) > 0:
                print(
                    f"  {GRAY}{'Network MRCs:':<24}{RESET} {int(n_mrc['total_mrcs_paid']):,} paid  •  "
                    f"Avg Fee {float(n_mrc['avg_fee_pct']):.1f}%"
                )

            print(f"\n{BOLD}WAIT vs CLAIM SCHEDULE (Baseline: {res['baseline_label']}){RESET}")
            print(
                f"  {GRAY}{'SCENARIO':<14} {'AGE':>5} {'EST.PEND':>10} {'FEE%':>7} "
                f"{'FEE LOST':>10} {'FOUND.80%':>10} {'NET REC.':>10} {'FEE SAVED':>15}{RESET}"
            )
            for row_d in res["schedule"]:
                elig = row_d["eligible"]
                fc = BRIGHT_RED if (not elig or row_d["fee_pct"] >= 25.0) else (BRIGHT_YELLOW if row_d["fee_pct"] >= 10.0 else BRIGHT_GREEN)
                sp = float(row_d.get("fee_pct_drop") or 0.0)
                sg = float(row_d.get("saved_on_current_grc") or 0.0)
                if not elig:
                    sav_s, sc = "Locked", BRIGHT_RED
                elif sp > 0.01:
                    sav_s = f"+{sg:,.1f}(-{sp:.1f}%)" if pend > 0 else f"-{sp:.1f}%"
                    sc = BRIGHT_GREEN
                else:
                    sav_s, sc = "Baseline", GRAY
                lbl_c = BRIGHT_CYAN if row_d["is_today"] else RESET
                fee_p_s = f"{row_d['fee_pct']:.1f}%" if elig else "LOCKED"
                fee_g_s = f"-{row_d['fee_grc']:,.1f}" if elig else "-"
                found_s = f"{row_d['foundation_fee']:,.1f}" if elig else "-"
                print(
                    f"  {lbl_c}{row_d['label']:<14}{RESET} {row_d['age_days']:>4.0f}d {row_d['est_pending']:>10,.1f} "
                    f"{fc}{fee_p_s:>7}{RESET} "
                    f"{fc}{fee_g_s:>10}{RESET} "
                    f"{found_s:>10} "
                    f"{(BRIGHT_GREEN if elig else BRIGHT_RED)}{row_d['net_grc']:>10,.1f}{RESET} "
                    f"{sc}{sav_s:>15}{RESET}"
                )

        print(
            f"\n{GRAY}Commands: [w] What-If Inputs  [l] Fill Current State  [j] Raw JSON  "
            f"[d] Daemon Dry-Run  [c] Submit MRC Claim  [Enter] Back{RESET}"
        )
        try:
            choice = input("> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return ""
        notice = ""
        if not choice or choice == "q":
            return ""
        if choice == "j":
            show_json = not show_json
        elif choice == "l":
            pend = float(live_calc["pending_reward"])
            days = float(live_calc["accrual_days"])
            mag = float(live_calc["magnitude"])
            notice = "Reset calculator inputs to live node values."
        elif choice == "w":
            try:
                p_in = input(f"Pending {unit} (current {pend:.2f}, Enter to keep): ").strip()
                d_in = input(f"Days since last claim (current {days:.1f}, Enter to keep): ").strip()
                m_in = input(f"Magnitude (current {mag:.2f}, Enter to keep): ").strip()
                if p_in:
                    pend = max(0.0, float(p_in.replace(",", "")))
                if d_in:
                    days = max(0.0, float(d_in.replace(",", "")))
                if m_in:
                    mag = max(0.0, float(m_in.replace(",", "")))
            except (ValueError, EOFError, KeyboardInterrupt):
                notice = "Invalid numeric input."
        elif choice in ("d", "c"):
            try:
                fee_raw = input(f"Optional custom fee ({unit}, blank = auto minimum): ").strip()
            except (EOFError, KeyboardInterrupt):
                continue
            fee = fee_raw if fee_raw else None
            if choice == "c":
                try:
                    ans = input("Broadcast createmrcrequest to network now? [y/N]: ").strip().lower()
                except (EOFError, KeyboardInterrupt):
                    continue
                if ans not in ("y", "yes"):
                    continue
            ok, rpc_res = node_ops.create_mrc_request(node_cfg, fee=fee, dry_run=(choice == "d"))
            last_rpc_out = rpc_res
            c = BRIGHT_GREEN if ok else BRIGHT_RED
            out_s = json.dumps(rpc_res, indent=2, default=str) if isinstance(rpc_res, (dict, list)) else str(rpc_res)
            print(f"\n{c}{out_s}{RESET}")
            try:
                input("\nPress Enter to continue...")
            except (EOFError, KeyboardInterrupt):
                pass
            if ok and choice == "c":
                return "MRC request submitted"
        else:
            notice = "Use w (What-If), l (Live), j (JSON), d (Dry-Run), c (Submit), or Enter."


def show_sidestakes(node_cfg):
    """Display active local & mandatory sidestaking splits (`listsidestakes`)."""
    from core import node_ops

    _clear_screen()
    print(f"{BOLD}{BRIGHT_CYAN}ACTIVE SIDE-STAKING SPLITS — {node_cfg.get('name', 'Node')}{RESET}\n")
    items, err = node_ops.get_sidestakes(node_cfg)
    if err:
        print(f"{BRIGHT_RED}Error: {err}{RESET}\n")
    elif not items:
        print(f"{GRAY}No local or mandatory sidestakes configured on this daemon.{RESET}\n")
    else:
        tot = sum(float(s.get("allocation_pct") or 0.0) for s in items)
        print(f"Found {len(items)} sidestake(s)  •  Total allocation: {tot:.2f}%\n")
        for s in items:
            kc = BRIGHT_YELLOW if s.get("mandatory") else BRIGHT_CYAN
            print(
                f"  {kc}{s.get('kind', 'Local'):<10}{RESET} "
                f"{BRIGHT_GREEN}{float(s.get('allocation_pct') or 0.0):6.2f}%{RESET}  "
                f"{s.get('address', '-')}  {GRAY}{s.get('description') or s.get('status') or ''}{RESET}"
            )
        print()
    try:
        input("Press Enter to return...")
    except (EOFError, KeyboardInterrupt):
        pass


def prompt_add_peer(node_cfg):
    """Prompt to add/connect/remove a peer via `addnode`."""
    from core import node_ops

    _clear_screen()
    print(f"{BOLD}{BRIGHT_CYAN}ADD / CONNECT PEER (`addnode`) — {node_cfg.get('name', 'Node')}{RESET}\n")
    try:
        addr = input("Peer host:port (empty to cancel): ").strip()
        if not addr:
            return ""
        cmd = input("Action [onetry / add / remove] (default onetry): ").strip().lower() or "onetry"
    except (EOFError, KeyboardInterrupt):
        return ""
    ok, msg = node_ops.add_peer_node(node_cfg, addr, command=cmd)
    c = BRIGHT_GREEN if ok else BRIGHT_RED
    print(f"\n{c}{msg}{RESET}")
    try:
        input("Press Enter to return...")
    except (EOFError, KeyboardInterrupt):
        pass
    return msg if ok else ""


def prompt_peer_action(node_cfg, peer, action="disconnect"):
    """Prompt to disconnect or ban the currently selected peer."""
    from core import node_ops

    addr = (peer or {}).get("addr") or ""
    if not addr:
        return ""
    _clear_screen()
    if action == "ban":
        print(f"{BOLD}{BRIGHT_CYAN}BAN PEER (`setban`) — {addr}{RESET}\n")
        try:
            dur_s = input("Ban duration in hours [default 24]: ").strip() or "24"
            hrs = max(1.0, float(dur_s))
            ans = input(f"Ban {addr} for {hrs:g} hour(s)? [y/N]: ").strip().lower()
        except (ValueError, EOFError, KeyboardInterrupt):
            return ""
        if ans not in ("y", "yes"):
            return ""
        ok, msg = node_ops.ban_peer(node_cfg, addr, duration_sec=int(hrs * 3600))
    else:
        print(f"{BOLD}{BRIGHT_CYAN}DISCONNECT PEER (`disconnectnode`) — {addr}{RESET}\n")
        try:
            ans = input(f"Disconnect peer {addr}? [y/N]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return ""
        if ans not in ("y", "yes"):
            return ""
        ok, msg = node_ops.disconnect_peer(node_cfg, addr)
    c = BRIGHT_GREEN if ok else BRIGHT_RED
    print(f"\n{c}{msg}{RESET}")
    try:
        input("Press Enter to return...")
    except (EOFError, KeyboardInterrupt):
        pass
    return msg if ok else ""


def prompt_banned_peers(node_cfg):
    """Display `listbanned` and allow unbanning by number or manually banning an IP/subnet."""
    from core import node_ops

    while True:
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}BANNED PEERS (`listbanned` / `setban`) — {node_cfg.get('name', 'Node')}{RESET}\n")
        items, err = node_ops.list_banned_peers(node_cfg)
        if err:
            print(f"{BRIGHT_RED}Error: {err}{RESET}\n")
        elif not items:
            print(f"{GRAY}No banned peers.{RESET}\n")
        else:
            for idx, b in enumerate(items, 1):
                until = gridcoin_rpc.fmt_timestamp(b.get("banned_until"))
                print(f"  [{idx}] {b.get('address', '-'):<24} until {until}  {GRAY}({b.get('ban_reason', '')}){RESET}")
            print()
        try:
            cmd = input("Enter # to unban, [b] to ban IP/subnet, or [Enter] to return: ").strip()
        except (EOFError, KeyboardInterrupt):
            return ""
        if not cmd:
            return ""
        if cmd.lower() == "b":
            try:
                ip = input("IP or CIDR subnet to ban: ").strip()
                if not ip:
                    continue
                hrs = max(1.0, float(input("Hours [24]: ").strip() or "24"))
            except (ValueError, EOFError, KeyboardInterrupt):
                continue
            ok, msg = node_ops.ban_peer(node_cfg, ip, duration_sec=int(hrs * 3600))
            print(f"\n{BRIGHT_GREEN if ok else BRIGHT_RED}{msg}{RESET}")
            try:
                input("Press Enter...")
            except (EOFError, KeyboardInterrupt):
                return ""
            continue
        if cmd.isdigit():
            i = int(cmd) - 1
            if 0 <= i < len(items):
                ok, msg = node_ops.unban_peer(node_cfg, items[i]["address"])
                print(f"\n{BRIGHT_GREEN if ok else BRIGHT_RED}{msg}{RESET}")
                try:
                    input("Press Enter...")
                except (EOFError, KeyboardInterrupt):
                    return ""


def prompt_stop_daemon(node_cfg, is_testnet=False):
    """Explicit STOP confirmation before sending graceful `stop` RPC to daemon."""
    from core import node_ops

    _clear_screen()
    name = (node_cfg or {}).get("name") or (node_cfg or {}).get("host") or "Node"
    tag = f" {BRIGHT_YELLOW}[TESTNET]{RESET}" if is_testnet else ""
    print(f"{BOLD}{BRIGHT_RED}GRACEFUL DAEMON STOP (`stop`) — {name}{RESET}{tag}\n")
    print("This cleanly shuts down gridcoinresearchd (useful before upgrading or recompiling).")
    print("The node will remain offline until started again on the host.\n")
    try:
        typed = input("Type STOP to shut down the daemon (anything else cancels): ").strip()
    except (EOFError, KeyboardInterrupt):
        return ""
    if typed.upper() != "STOP":
        return ""
    ok, msg = node_ops.stop_daemon(node_cfg)
    c = BRIGHT_GREEN if ok else BRIGHT_RED
    print(f"\n{c}{msg}{RESET}")
    try:
        input("Press Enter to return...")
    except (EOFError, KeyboardInterrupt):
        pass
    return msg if ok else ""


def prompt_address_book(cfg, node_cfg=None, is_testnet=False):
    """Manage labeled Address Book contacts stored in config.json."""
    from core import address_book

    while True:
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}ADDRESS BOOK{RESET}\n")
        entries = address_book.list_contacts(cfg)
        if not entries:
            print(f"{GRAY}No saved contacts yet.{RESET}\n")
        else:
            for idx, e in enumerate(entries, 1):
                nc = BRIGHT_YELLOW if e["network"] == "testnet" else GRAY
                note = f"  ({e['note']})" if e.get("note") else ""
                print(f"  [{idx:>2}] {e['label']:<18} {nc}{e['network']:<7}{RESET}  {e['address']}{GRAY}{note}{RESET}")
            print()

        try:
            cmd = input("[a] Add/Update  |  [d #] Delete  |  [Enter] Return: ").strip()
        except (EOFError, KeyboardInterrupt):
            return ""
        if not cmd:
            return ""
        if cmd.lower() == "a":
            try:
                lbl = input("Contact label: ").strip()
                addr = input("Gridcoin address: ").strip()
                if not lbl or not addr:
                    continue
                if node_cfg:
                    ok_v, err_v, _info = wallet_actions.validate_address(node_cfg, addr)
                    if not ok_v:
                        ans_v = input(f"{BRIGHT_YELLOW}Daemon validation note: {err_v} — save anyway? [y/N]: {RESET}").strip().lower()
                        if ans_v not in ("y", "yes"):
                            continue
                def_net = "testnet" if is_testnet else "mainnet"
                net = input(f"Network [mainnet / testnet / any] ({def_net}): ").strip() or def_net
                note = input("Optional note: ").strip()
            except (EOFError, KeyboardInterrupt):
                return ""
            ok, msg = address_book.upsert_contact(cfg, lbl, addr, network=net, note=note)
            print(f"\n{BRIGHT_GREEN if ok else BRIGHT_RED}{msg}{RESET}")
            try:
                input("Press Enter...")
            except (EOFError, KeyboardInterrupt):
                return msg if ok else ""
        elif cmd.lower().startswith("d"):
            tok = cmd[1:].strip()
            if tok.isdigit():
                i = int(tok) - 1
                if 0 <= i < len(entries):
                    ok, msg = address_book.delete_contact(cfg, entries[i]["address"])
                    print(f"\n{BRIGHT_GREEN if ok else BRIGHT_RED}{msg}{RESET}")
                    try:
                        input("Press Enter...")
                    except (EOFError, KeyboardInterrupt):
                        return ""


def prompt_wallet_security(node_cfg, summary=None):
    """Change Passphrase (`walletpassphrasechange`) or Encrypt Wallet (`encryptwallet`)."""
    _clear_screen()
    lock_state = (summary or {}).get("lock_state", "locked")
    unencrypted = lock_state == "unencrypted"
    title = "ENCRYPT WALLET" if unencrypted else "CHANGE WALLET PASSPHRASE"
    print(f"{BOLD}{BRIGHT_CYAN}{title} — {node_cfg.get('name', 'Node')}{RESET}\n")
    print(f"{GRAY}Passphrases are sent strictly over localhost / SSH tunnel and NEVER written to disk.{RESET}\n")

    if unencrypted:
        print(f"{BRIGHT_YELLOW}WARNING: Encrypting stops gridcoinresearchd cleanly. Restart & backup immediately!{RESET}\n")

    old_pw = ""
    new_pw = ""
    conf_pw = ""
    try:
        if not unencrypted:
            old_pw = getpass.getpass("Current wallet passphrase (empty to cancel): ")
            if not old_pw:
                return ""
        new_pw = getpass.getpass("New passphrase (min 8 chars, empty to cancel): ")
        if not new_pw:
            return ""
        conf_pw = getpass.getpass("Confirm new passphrase: ")
    except (EOFError, KeyboardInterrupt):
        return ""

    if new_pw != conf_pw:
        print(f"\n{BRIGHT_RED}New passphrases do not match.{RESET}")
        old_pw = new_pw = conf_pw = ""
        try:
            input("Press Enter...")
        except (EOFError, KeyboardInterrupt):
            pass
        return ""

    try:
        if unencrypted:
            ok, msg = wallet_actions.encrypt_wallet(node_cfg, new_pw)
        else:
            ok, msg = wallet_actions.change_passphrase(node_cfg, old_pw, new_pw)
    finally:
        old_pw = new_pw = conf_pw = ""
        _ = (old_pw, new_pw, conf_pw)

    c = BRIGHT_GREEN if ok else BRIGHT_RED
    print(f"\n{c}{msg}{RESET}")
    try:
        input("Press Enter to return...")
    except (EOFError, KeyboardInterrupt):
        pass
    return msg if ok else ""


def prompt_sign_verify(node_cfg, summary=None):
    """Sign (`signmessage`) or Verify (`verifymessage`) a Gridcoin message."""
    _clear_screen()
    print(f"{BOLD}{BRIGHT_CYAN}SIGN & VERIFY MESSAGE — {node_cfg.get('name', 'Node')}{RESET}\n")
    try:
        mode = input("[1] Sign Message  |  [2] Verify Message  |  [Enter] Return: ").strip()
    except (EOFError, KeyboardInterrupt):
        return ""
    if mode == "1":
        if (summary or {}).get("lock_state") in ("locked", "staking"):
            print(f"\n{BRIGHT_YELLOW}Note: Signing requires Full wallet unlock ([U]).{RESET}")
        addrs, _err = wallet_actions.list_receive_addresses(node_cfg)
        if addrs:
            print(f"\n{GRAY}Wallet addresses (enter #1..#{min(10, len(addrs))} or paste address):{RESET}")
            for i, a in enumerate(addrs[:10], 1):
                print(f"  #{i}  {(a['label'] or '(unlabeled)'):<16} {a['address']}")
        try:
            raw_a = input("\nSigning address (or #N): ").strip()
            if not raw_a:
                return ""
            if raw_a.startswith("#") and raw_a[1:].isdigit():
                idx = int(raw_a[1:]) - 1
                if 0 <= idx < len(addrs):
                    raw_a = addrs[idx]["address"]
            msg = input("Message to sign: ")
        except (EOFError, KeyboardInterrupt):
            return ""
        ok, out = wallet_actions.sign_message(node_cfg, raw_a, msg)
        if ok:
            print(f"\n{BRIGHT_GREEN}Signature:{RESET}\n{out}")
        else:
            print(f"\n{BRIGHT_RED}{out}{RESET}")
        try:
            input("\nPress Enter to return...")
        except (EOFError, KeyboardInterrupt):
            pass
        return "Message signed" if ok else ""
    elif mode == "2":
        try:
            addr = input("\nSigner address: ").strip()
            sig = input("Base64 signature: ").strip()
            msg = input("Original message: ")
        except (EOFError, KeyboardInterrupt):
            return ""
        ok, out = wallet_actions.verify_message(node_cfg, addr, sig, msg)
        if ok and out is True:
            print(f"\n{BRIGHT_GREEN}✓ Signature is VALID.{RESET}")
        elif ok and out is False:
            print(f"\n{BRIGHT_RED}✕ Signature is INVALID.{RESET}")
        else:
            print(f"\n{BRIGHT_RED}{out}{RESET}")
        try:
            input("\nPress Enter to return...")
        except (EOFError, KeyboardInterrupt):
            pass
    return ""


def _parse_index_list(raw_str, max_len):
    out = []
    seen = set()
    for tok in str(raw_str or "").replace(",", " ").split():
        if tok.isdigit():
            i = int(tok) - 1
            if 0 <= i < max_len and i not in seen:
                seen.add(i)
                out.append(i)
    return out


def prompt_utxo_health(node_cfg, summary=None, cfg=None):
    """UTXO Health inspector + Consolidation + Coin Control + Send Many (`sendmany`)."""
    from core import address_book, coin_control

    is_test = bool((summary or {}).get("is_testnet")) or (node_cfg or {}).get("network") == "testnet"
    unit = "tGRC" if is_test else "GRC"
    tag = f" {BRIGHT_YELLOW}[TESTNET]{RESET}" if is_test else ""

    while True:
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}UTXO HEALTH, CONSOLIDATION & COIN CONTROL — {node_cfg.get('name', 'Node')}{RESET}{tag}\n")
        utxos, err = coin_control.list_utxos(node_cfg, min_conf=0)
        if err:
            print(f"{BRIGHT_RED}Error: {err}{RESET}\n")
            try:
                input("Press Enter to return...")
            except (EOFError, KeyboardInterrupt):
                pass
            return ""

        s = coin_control.summarize_utxos(utxos)
        print(
            f"Total: {s['total_count']} UTXOs ({s['total_grc']:,.4f} {unit})  |  "
            f"{BRIGHT_GREEN}Mature (>16h): {s['mature_count']} ({s['mature_grc']:,.2f}){RESET}  |  "
            f"{BRIGHT_YELLOW}Immature: {s['immature_count']} ({s['immature_grc']:,.2f}){RESET}"
        )
        b_line = "  |  ".join(f"{b['label']}: {b['count']} ({b['grc']:,.0f})" for b in s["buckets"])
        print(f"{GRAY}Buckets: {b_line}{RESET}\n")

        shown = utxos[:25]
        for idx, u in enumerate(shown, 1):
            mc = BRIGHT_GREEN if u["mature"] else BRIGHT_YELLOW
            m_tag = "Mat" if u["mature"] else "Imm"
            lbl = u["label"] or u["address"][:18]
            print(
                f"  [{idx:>2}] {mc}{u['amount']:>12,.4f} {unit} ({m_tag}, {u['confirmations']:>5}c){RESET}  "
                f"{lbl:<20} {GRAY}{u['txid_short']}:{u['vout']}{RESET}"
            )
        if len(utxos) > 25:
            print(f"  {GRAY}... and {len(utxos) - 25} more UTXO(s){RESET}")

        print(f"\n{GRAY}[c] Consolidate UTXOs  |  [s] Coin Control Spend  |  [m] Send Many  |  [Enter] Return{RESET}")
        try:
            cmd = input("> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return ""
        if not cmd:
            return ""

        if cmd == "c":
            try:
                pick = input("Enter UTXO #s (comma-separated) or 'small' (<100): ").strip().lower()
                if not pick:
                    continue
                if pick == "small":
                    chosen = [u for u in utxos if u["spendable"] and u["amount"] < 100.0][:coin_control.MAX_CONSOLIDATION_INPUTS]
                else:
                    chosen = [shown[i] for i in _parse_index_list(pick, len(shown)) if shown[i]["spendable"]]
                if len(chosen) < 2:
                    print(f"{BRIGHT_YELLOW}Need at least 2 spendable UTXOs to consolidate.{RESET}")
                    input("Press Enter...")
                    continue
                tot = sum(u["amount"] for u in chosen)
                ans = input(
                    f"Merge {len(chosen)} UTXO(s) totaling {tot:,.6f} {unit} (fee {coin_control.DEFAULT_FEE_GRC:.4f})? Type YES: "
                ).strip()
            except (EOFError, KeyboardInterrupt):
                return ""
            if ans != "YES":
                continue
            ok, res = coin_control.consolidate_utxos(node_cfg, chosen)
            print(f"\n{BRIGHT_GREEN if ok else BRIGHT_RED}{'Consolidated! TxID: ' + res if ok else res}{RESET}")
            try:
                input("Press Enter...")
            except (EOFError, KeyboardInterrupt):
                return "UTXOs consolidated" if ok else ""
            if ok:
                return "UTXOs consolidated"

        elif cmd in ("s", "m"):
            chosen = []
            if cmd == "s":
                try:
                    pick = input("Enter UTXO #s to spend (comma-separated): ").strip()
                    chosen = [shown[i] for i in _parse_index_list(pick, len(shown)) if shown[i]["spendable"]]
                    if not chosen:
                        continue
                    print(f"{GRAY}Selected {len(chosen)} input(s) = {sum(u['amount'] for u in chosen):,.6f} {unit}{RESET}")
                except (EOFError, KeyboardInterrupt):
                    return ""

            contacts = address_book.list_contacts(cfg or {}, is_testnet=is_test)
            if contacts:
                print(f"{GRAY}Address Book (@1..@{len(contacts)}): " + ", ".join(f"@{i}:{c['label']}" for i, c in enumerate(contacts[:6], 1)) + f"{RESET}")
            recs = []
            print(f"Enter recipients as `address amount` (or `@# amount`), blank line to finish:")
            while True:
                try:
                    line = input(f"  Recipient #{len(recs) + 1}: ").strip()
                except (EOFError, KeyboardInterrupt):
                    return ""
                if not line:
                    break
                parts = line.split()
                if len(parts) != 2:
                    print(f"  {BRIGHT_YELLOW}Use format: <address_or_@#> <amount>{RESET}")
                    continue
                addr_tok, amt_tok = parts
                if addr_tok.startswith("@") and addr_tok[1:].isdigit():
                    ci = int(addr_tok[1:]) - 1
                    if 0 <= ci < len(contacts):
                        addr_tok = contacts[ci]["address"]
                try:
                    val = round(float(amt_tok.replace(",", ".")), 8)
                    if val <= 0:
                        raise ValueError
                except ValueError:
                    print(f"  {BRIGHT_YELLOW}Invalid positive amount.{RESET}")
                    continue
                recs.append((addr_tok, val))
            if not recs:
                continue
            tot_out = sum(v for _, v in recs)
            try:
                ans = input(f"Broadcast {len(recs)} output(s) totaling {tot_out:,.6f} {unit}? Type YES: ").strip()
            except (EOFError, KeyboardInterrupt):
                return ""
            if ans != "YES":
                continue
            if cmd == "s":
                ok, res = coin_control.send_raw_coin_control(node_cfg, chosen, recs)
            else:
                ok, res = coin_control.send_many_grc(node_cfg, recs)
            print(f"\n{BRIGHT_GREEN if ok else BRIGHT_RED}{'Sent! TxID: ' + res if ok else res}{RESET}")
            try:
                input("Press Enter...")
            except (EOFError, KeyboardInterrupt):
                return f"Sent {tot_out:.4f} {unit}" if ok else ""
            if ok:
                return f"Sent {tot_out:.4f} {unit}"


def prompt_create_poll(node_cfg, summary=None):
    """Guided TUI wizard to create a Gridcoin network poll (`addpoll`)."""
    is_test = bool((summary or {}).get("is_testnet")) or (node_cfg or {}).get("network") == "testnet"
    unit = "tGRC" if is_test else "GRC"
    tag = f" {BRIGHT_YELLOW}[TESTNET]{RESET}" if is_test else ""

    _clear_screen()
    print(f"{BOLD}{BRIGHT_CYAN}CREATE GRIDCOIN POLL (`addpoll`) — {node_cfg.get('name', 'Node')}{RESET}{tag}\n")
    print(f"{BRIGHT_YELLOW}Requires >= 100,000 {unit} balance • Costs 50 {unit} • Wallet must be fully unlocked.{RESET}\n")
    print(f"{GRAY}Valid poll types: {', '.join(gridcoin_rpc.POLL_TYPES)}{RESET}")

    try:
        ptype = input("Poll type [survey]: ").strip().lower() or "survey"
        title = input("Poll title (empty to cancel): ").strip()
        if not title:
            return ""
        days = int(input("Duration in days [14]: ").strip() or "14")
        question = input("Poll question: ").strip()
        print("Response mode: [1] Yes/No/Abstain  [2] Single Choice  [3] Multiple Choice")
        rtype = int(input("Response mode [1]: ").strip() or "1")
        choices = ""
        if rtype != 1:
            choices = input("Semicolon-separated choices (e.g. Option A;Option B): ").strip()
        print("Vote weight: [1] Balance  [2] Magnitude + Balance")
        wtype = int(input("Vote weight [2]: ").strip() or "2")
        url = input("Discussion URL (https://...): ").strip()
        req_f = input("Optional required_fields (name=value;..., blank if none): ").strip()
        fee_op = input("Optional fee_outpoint (<txid>:<vout>, blank = auto): ").strip()

        print(f"\n{BOLD}POLL PREVIEW:{RESET}")
        print(f"  Type     : {ptype}")
        print(f"  Title    : {title}")
        print(f"  Days     : {days}")
        print(f"  Question : {question}")
        print(f"  Mode     : {rtype}  |  Weight: {wtype}")
        if choices:
            print(f"  Choices  : {choices}")
        print(f"  URL      : {url}")
        confirm = input(f"\nType CREATE to broadcast on-chain (costs 50 {unit}, irreversible): ").strip()
    except (ValueError, EOFError, KeyboardInterrupt):
        return ""

    if confirm != "CREATE":
        return ""

    ok, res = gridcoin_rpc.create_poll(
        node_cfg,
        poll_type=ptype,
        title=title,
        duration_days=days,
        question=question,
        answers=choices,
        weight_type=wtype,
        response_type=rtype,
        url=url,
        required_fields=req_f,
        fee_outpoint=fee_op,
    )
    out_s = json.dumps(res, indent=2, default=str) if isinstance(res, dict) else str(res)
    print(f"\n{BRIGHT_GREEN if ok else BRIGHT_RED}{out_s}{RESET}")
    try:
        input("Press Enter to return...")
    except (EOFError, KeyboardInterrupt):
        pass
    return "Poll created" if ok else ""


def show_statistics_charts(node_cfg, summary=None):
    """Interactive cooked-mode On-Chain Statistics & Analytics viewer (TUI 1:1 parity)."""
    import shutil
    from core import analytics

    node_name = (node_cfg or {}).get("name") or (node_cfg or {}).get("host") or "Node"
    is_test = bool((summary or {}).get("is_testnet")) or (node_cfg or {}).get("network") == "testnet"
    tag = f" {BRIGHT_YELLOW}[TESTNET]{RESET}" if is_test else ""

    tf = "30d"
    view = "1"
    trend_idx = 0
    trend_auto = False
    tab5_mode = "projects"  # "projects" | "traffic"
    trend_defs = [
        ("cpid_magnitude", "Your CPID Magnitude (Superblocks)"),
        ("difficulty", "Network Difficulty (On-Chain)"),
        ("magnitude_unit", "Magnitude Unit (GRC/Mag/day)"),
        ("active_beacons", "Active Beacons (Superblocks)"),
    ]

    def _fetch(cur_tf):
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}ON-CHAIN STATISTICS & ANALYTICS — {node_name}{RESET}{tag}\n")
        print(f"{GRAY}Querying on-chain blocks, superblocks & wallet stats ({cur_tf.upper()})...{RESET}")
        return analytics.fetch_analytics_bundle(node_cfg, days=analytics.TIMEFRAME_DAYS.get(cur_tf), tx_limit=2000)

    bundle, err = _fetch(tf)

    while True:
        _clear_screen()
        tw = max(76, shutil.get_terminal_size(fallback=(100, 30)).columns - 2)
        print(f"{BOLD}{BRIGHT_CYAN}ON-CHAIN STATISTICS & ANALYTICS — {node_name}{RESET}{tag}  {GRAY}[{tf.upper()}]{RESET}\n")

        if err or not bundle:
            print(f"{BRIGHT_RED}Error: {err or 'Unable to fetch analytics.'}{RESET}\n")
            try:
                cmd = input("[r] Retry  |  [Enter] Return: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                return
            if cmd == "r":
                bundle, err = _fetch(tf)
                continue
            return

        days = analytics.TIMEFRAME_DAYS.get(tf)
        unit = bundle["unit"]
        b_rew = bundle.get("block_rewards") or {}
        proj = bundle.get("projections") or {}

        tabs_bar = "  ".join(
            f"{BOLD}{BRIGHT_CYAN}[{k}:{lbl}]{RESET}" if view == k else f"{GRAY}{k}:{lbl}{RESET}"
            for k, lbl in (("1", "Earnings"), ("2", "Staking Freq"), ("3", "UTXOs"), ("4", "Chain Trends"), ("5", "Projects/Net"))
        )
        print(tabs_bar)
        print(f"{GRAY}{'─' * min(tw, 96)}{RESET}")

        if view == "1":
            earn = analytics.build_earnings_series(bundle["txs"], days=days, block_rewards=b_rew)
            print(
                f"Total ({tf.upper()}): {BRIGHT_GREEN}+{earn['total_grc']:,.2f} {unit}{RESET} "
                f"(PoS: {BRIGHT_CYAN}+{earn['total_pos_grc']:,.2f}{RESET} | "
                f"POR: {BRIGHT_YELLOW}+{earn['total_por_grc']:,.2f}{RESET})  |  "
                f"Stakes: {earn['total_stakes']}  |  Avg/d: +{earn['avg_per_day']:,.2f}"
            )
            if proj.get("is_cruncher"):
                lt_s = f"  |  Lifetime POR: {proj['lifetime_research_paid']:,.1f} {unit}" if proj.get("lifetime_research_paid", 0) > 0 else ""
                print(
                    f"Est. POR: {BRIGHT_YELLOW}+{proj['expected_daily_grc']:,.2f} {unit}/d{RESET} "
                    f"(+{proj['expected_monthly_grc']:,.1f}/mo){lt_s}"
                )
            if earn["cumulative_vals"]:
                sp = analytics.render_unicode_sparkline(earn["cumulative_vals"], width=min(54, tw - 22))
                print(f"Cumulative Curve: {BRIGHT_CYAN}{sp}{RESET}\n")
            for ln in analytics.render_unicode_bars(earn["labels"], earn["total_vals"], max_width=min(tw, 96), unit=unit, max_rows=14):
                print(ln)

        elif view == "2":
            freq = analytics.build_stake_frequency(
                bundle["txs"], days=days, expected_time_sec=bundle.get("expected_time"), block_rewards=b_rew
            )
            print(
                f"Stakes ({tf.upper()}): {BRIGHT_GREEN}{freq['total_stakes']}{RESET}  |  "
                f"Avg: {BRIGHT_CYAN}{freq['avg_interval_str']}{RESET}  |  "
                f"Med: {freq['median_interval_str']}  |  "
                f"Min/Max: {freq['min_interval_str']}/{freq['max_interval_str']}  |  "
                f"Est: {BRIGHT_YELLOW}{freq['expected_time_str']}{RESET}\n"
            )
            for ln in analytics.render_unicode_bars(freq["labels"], freq["counts"], max_width=min(tw, 96), unit="stk", max_rows=14):
                print(ln)

        elif view == "3":
            uh = analytics.build_utxo_histogram(bundle["utxos"], staking_info=bundle.get("staking_info"))
            us = uh["summary"]
            hl = uh["health"]
            print(
                f"UTXOs: {us['total_count']} ({us['total_grc']:,.2f} {unit})  |  "
                f"{BRIGHT_GREEN}Active >16h: {hl['mature_pct']:.1f}% ({us['mature_count']}){RESET}  |  "
                f"{BRIGHT_YELLOW}Cooldown: {hl['immature_pct']:.1f}% (Next: {hl['next_mature_str']}){RESET}"
            )
            print(f"Avg UTXO: {hl['avg_utxo_grc']:,.1f} {unit}  |  Health: {BRIGHT_CYAN}{hl['health_note']}{RESET}\n")
            labels = [b["label"] for b in uh["buckets"]]
            counts = [b["total_count"] for b in uh["buckets"]]
            for b, ln in zip(uh["buckets"], analytics.render_unicode_bars(labels, counts, max_width=min(tw, 92), unit="utxo", max_rows=6)):
                print(f"{ln}  {GRAY}({b['mature_count']}m/{b['immature_count']}i, {b['total_grc']:,.0f} {unit}){RESET}")

        elif view == "4":
            trends = analytics.build_chain_trends(
                bundle.get("superblocks") or [],
                bundle.get("block_samples") or [],
                days=days,
            )
            if not trend_auto:
                trend_auto = True
                if not trends.get("has_cpid_magnitude"):
                    trend_idx = 1  # Default to Network Difficulty for Investor wallets
            tkey, tlbl = trend_defs[trend_idx]
            ser = trends.get(tkey) or {}
            print(f"On-Chain Metric: {BOLD}{tlbl}{RESET}  |  Samples ({tf.upper()}): {ser.get('count', 0)}  {GRAY}([m] cycle metric){RESET}\n")
            if ser.get("count", 0) < 2:
                if tkey == "cpid_magnitude":
                    print(f"  {GRAY}No CPID magnitude found in recent superblocks (Investor mode or inactive beacon). Press [m] for Network Difficulty.{RESET}")
                else:
                    print(f"  {GRAY}Not enough on-chain samples available for this timeframe.{RESET}")
            else:
                vals = ser["values"]
                sp = analytics.render_unicode_sparkline(vals, width=min(60, tw - 14))
                print(f"  Trend  : {BRIGHT_CYAN}{sp}{RESET}")
                print(f"  Latest : {ser['latest']:,.4f}  |  Avg: {ser['avg']:,.4f}  |  Min: {ser['min']:,.4f}  |  Max: {ser['max']:,.4f}\n")
                for ln in analytics.render_unicode_bars(ser["labels"], vals, max_width=min(tw, 96), max_rows=10):
                    print(ln)

        elif view == "5":
            if tab5_mode == "projects":
                pd = analytics.build_project_breakdown(
                    bundle.get("explain_magnitude") or [],
                    magnitude_unit=proj.get("magnitude_unit", 0.0),
                )
                projs = pd["projects"]
                print(
                    f"Mode: {BOLD}BOINC Projects{RESET}  {GRAY}([v] switch to Net Traffic){RESET}  |  "
                    f"Total Mag: {BRIGHT_CYAN}{pd['total_magnitude']:,.2f}{RESET}  |  "
                    f"Est. POR: {BRIGHT_GREEN}+{pd['total_daily_grc']:,.2f} {unit}/d{RESET} (+{pd['total_monthly_grc']:,.1f}/mo)\n"
                )
                if not projs:
                    print(f"  {GRAY}No active BOINC project magnitude reported by daemon (`explainmagnitude`). Press [v] for Net Traffic.{RESET}")
                else:
                    shown = projs[:12]
                    labels = [p["project"] for p in shown]
                    mags = [p["magnitude"] for p in shown]
                    for p, ln in zip(shown, analytics.render_unicode_bars(labels, mags, max_width=min(tw, 80), unit="Mag", max_rows=12)):
                        print(f"{ln}  {GRAY}({p['share_pct']:.0f}%, +{p['est_daily_grc']:.2f} {unit}/d){RESET}")
            else:
                tr = bundle.get("traffic") or []
                last = tr[-1] if tr else {"rx_kbs": 0.0, "tx_kbs": 0.0}
                print(
                    f"Mode: {BOLD}Live Net Traffic{RESET}  {GRAY}([v] switch to Projects){RESET}  |  "
                    f"Recv: {BRIGHT_CYAN}{gridcoin_rpc.fmt_bytes(bundle['bytes_recv'])}{RESET}  |  "
                    f"Sent: {BRIGHT_YELLOW}{gridcoin_rpc.fmt_bytes(bundle['bytes_sent'])}{RESET}"
                )
                print(f"Latest Rate: RX {last['rx_kbs']:.2f} KB/s  |  TX {last['tx_kbs']:.2f} KB/s  (press [r] to sample again)\n")
                if len(tr) >= 2:
                    rx_sp = analytics.render_unicode_sparkline([s["rx_kbs"] for s in tr], width=min(54, tw - 18))
                    tx_sp = analytics.render_unicode_sparkline([s["tx_kbs"] for s in tr], width=min(54, tw - 18))
                    print(f"  RX KB/s : {BRIGHT_CYAN}{rx_sp}{RESET}")
                    print(f"  TX KB/s : {BRIGHT_YELLOW}{tx_sp}{RESET}")
                else:
                    print(f"  {GRAY}Press [r] after a few seconds to record a second sample and plot KB/s throughput.{RESET}")

        print(f"\n{GRAY}[1-5] Chart  [7]7d [3]30d [9]90d [a]All  [m]Metric  [v]Proj/Net  [r]Refresh  [Enter/q]Return{RESET}")
        try:
            cmd = input("> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return
        if not cmd or cmd == "q":
            return
        if cmd in ("1", "2", "3", "4", "5"):
            view = cmd
        elif cmd in ("7", "3", "9", "a"):
            new_tf = {"7": "7d", "3": "30d", "9": "90d", "a": "all"}[cmd]
            if new_tf != tf:
                tf = new_tf
                bundle, err = _fetch(tf)
        elif cmd == "m":
            trend_idx = (trend_idx + 1) % len(trend_defs)
        elif cmd == "v":
            tab5_mode = "traffic" if tab5_mode == "projects" else "projects"
        elif cmd == "r":
            bundle, err = _fetch(tf)


def prompt_conf_editor(node_cfg, is_testnet=False):
    """Interactive TUI gridcoinresearch.conf editor & concurrent addnode health checker."""
    from core import gridcoin_conf

    net = "testnet" if is_testnet else str((node_cfg or {}).get("network") or "mainnet")
    _clear_screen()
    print(f"{BOLD}{BRIGHT_CYAN}GRIDCOINRESEARCH.CONF EDITOR & ADDNODE CHECKER{RESET}")
    print(f"{GRAY}Loading gridcoinresearch.conf...{RESET}", flush=True)

    data, err = gridcoin_conf.load_gridcoin_conf(node_cfg)
    if err or not data:
        print(f"\n{BRIGHT_RED}Failed to load gridcoinresearch.conf: {err or 'Unknown error'}{RESET}")
        try:
            input("Press Enter to return...")
        except (EOFError, KeyboardInterrupt):
            pass
        return ""

    conf_path = data["path"]
    orig_text = data["raw_text"]
    is_demo = bool(data.get("is_demo"))
    is_remote = bool(data.get("is_remote"))
    parsed = data["parsed"]
    target_sec = parsed.get("target_section", "")
    values = dict(parsed.get("values") or {})
    addnodes = list(parsed.get("addnodes") or [])
    sidestakes = list(parsed.get("sidestakes") or [])
    probe_map = {}
    dirty = False
    cat_idx = 0  # 0..4 curated categories, 5 = Raw INI preview
    notice = ""

    cats = list(gridcoin_conf.CONF_CATEGORIES)

    def _edit_option(opt):
        nonlocal dirty, notice
        ck = opt["key"]
        cur = values.get(ck, "")
        print(f"\n{BOLD}{BRIGHT_CYAN}{opt['label']}{RESET} {GRAY}({ck}){RESET}")
        print(f"  {opt['desc']}")
        if opt.get("default"):
            print(f"  {GRAY}Default: {opt['default']}{RESET}")
        cur_disp = "(secret set)" if (opt["kind"] == "secret" and cur) else (cur or "(unset)")
        print(f"  Current: {BRIGHT_YELLOW}{cur_disp}{RESET}")
        if opt["kind"] == "bool":
            prompt_s = "New value [1=Enabled, 0=Disabled, -=Unset, Enter=keep]: "
        elif opt["kind"] == "choice":
            ch_s = ", ".join(c for c in opt.get("choices", ()) if c)
            prompt_s = f"New value [{ch_s}, -=Unset, Enter=keep]: "
        else:
            ph = f" ({opt['placeholder']})" if opt.get("placeholder") else ""
            prompt_s = f"New value{ph} [-=Unset, Enter=keep]: "
        try:
            if opt["kind"] == "secret":
                raw = getpass.getpass(prompt_s).strip()
            else:
                raw = input(prompt_s).strip()
        except (EOFError, KeyboardInterrupt):
            return
        if not raw:
            return
        new_v = "" if raw == "-" else raw
        if opt["kind"] == "bool" and new_v:
            norm = gridcoin_conf.normalize_bool_str(new_v)
            if not norm:
                notice = f"Invalid boolean for {ck} (use 1 or 0)"
                return
            new_v = norm
        elif opt["kind"] == "int" and new_v:
            try:
                int(new_v)
            except ValueError:
                notice = f"{ck} must be an integer"
                return
        elif opt["kind"] == "float" and new_v:
            try:
                float(new_v)
            except ValueError:
                notice = f"{ck} must be a number"
                return
        elif opt["kind"] == "choice" and new_v and new_v not in opt.get("choices", ()):
            notice = f"Invalid choice for {ck}"
            return
        values[ck] = new_v
        dirty = True
        notice = f"Updated {ck} (press [s] to save)"

    def _run_addnode_menu():
        nonlocal addnodes, dirty, notice
        p2p_port = gridcoin_conf.default_p2p_port(net)
        while True:
            _clear_screen()
            print(f"{BOLD}{BRIGHT_CYAN}ADDNODES & LIVE HEALTH CHECKER{RESET}  {GRAY}(default P2P port {p2p_port}){RESET}\n")
            if not addnodes:
                print(f"  {GRAY}No addnode= entries configured in this section.{RESET}")
            else:
                tested = online_c = conn_c = dead_c = 0
                for idx, entry in enumerate(addnodes, 1):
                    pr = probe_map.get(entry)
                    if pr is None:
                        st_s = f"{GRAY}○ Not tested{RESET}"
                    else:
                        tested += 1
                        ip_s = f" {GRAY}({pr['resolved_ip']}){RESET}" if pr.get("resolved_ip") else ""
                        if pr["status"] == "connected":
                            online_c += 1
                            conn_c += 1
                            rtt = f" {pr['rtt_ms']:.0f}ms" if pr.get("rtt_ms") is not None else ""
                            st_s = f"{BRIGHT_GREEN}● {pr['reason']}{rtt}{RESET}{ip_s}"
                        elif pr["status"] == "online":
                            online_c += 1
                            st_s = f"{BRIGHT_CYAN}● {pr['reason']}{RESET}{ip_s}"
                        else:
                            dead_c += 1
                            st_s = f"{BRIGHT_RED}✕ Dead ({pr['reason']}){RESET}{ip_s}"
                    print(f"  {idx:>2}. {entry:<34} {st_s}")
                if tested:
                    print(
                        f"\n  Summary: {len(addnodes)} total  |  "
                        f"{BRIGHT_GREEN}{online_c} online ({conn_c} connected){RESET}  |  "
                        f"{BRIGHT_RED if dead_c else GRAY}{dead_c} dead{RESET}"
                    )
            if notice:
                print(f"\n  {BRIGHT_YELLOW}{notice}{RESET}")
                notice = ""
            print(
                f"\n{GRAY}[t] Test All  [a] Add host  [p] Paste & Test List  [d#] Delete #  "
                f"[x] Remove Dead  [l] Apply Live RPC  [Enter/q] Back{RESET}"
            )
            try:
                cmd = input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                return
            low = cmd.lower()
            if not low or low == "q":
                return
            if low == "t":
                if not addnodes:
                    notice = "No addnodes to test"
                    continue
                print(f"{GRAY}Testing {len(addnodes)} addnode(s) concurrently...{RESET}", flush=True)
                results, summary = gridcoin_conf.probe_addnodes(addnodes, node_cfg=node_cfg, network=net, timeout=2.5)
                for e, r in zip(addnodes, results):
                    probe_map[e] = r
                notice = f"Tested {summary['total']}: {summary['online']} online ({summary['connected']} connected), {summary['dead']} dead"
            elif low == "a":
                try:
                    raw_h = input("Addnode host[:port] (empty to cancel): ").strip()
                except (EOFError, KeyboardInterrupt):
                    continue
                cands = gridcoin_conf.parse_addnode_candidates(raw_h)
                added = 0
                for c in cands:
                    if c not in addnodes:
                        addnodes.append(c)
                        added += 1
                if added:
                    dirty = True
                    notice = f"Added {added} addnode(s)"
            elif low == "p":
                print(f"{GRAY}Paste addnode lines below (empty line finishes):{RESET}")
                lines = []
                while True:
                    try:
                        ln = input()
                    except (EOFError, KeyboardInterrupt):
                        break
                    if not ln.strip():
                        break
                    lines.append(ln)
                cands = gridcoin_conf.parse_addnode_candidates("\n".join(lines))
                if not cands:
                    notice = "No valid hostnames parsed"
                    continue
                print(f"{GRAY}Testing {len(cands)} candidate node(s)...{RESET}", flush=True)
                results, summary = gridcoin_conf.probe_addnodes(cands, node_cfg=node_cfg, network=net, timeout=2.5)
                for r in results:
                    col = BRIGHT_GREEN if r["online"] else BRIGHT_RED
                    sym = "●" if r["online"] else "✕"
                    print(f"  {col}{sym} {r['entry']:<32} {r['reason']}{RESET}")
                print(f"\nFound {summary['online']} online / {summary['dead']} dead.")
                try:
                    ans = input("Import [o] Online only / [a] All / [n] Cancel [o]: ").strip().lower() or "o"
                except (EOFError, KeyboardInterrupt):
                    continue
                if ans in ("o", "a"):
                    chosen = [r for r in results if (r["online"] if ans == "o" else True)]
                    added = 0
                    for r in chosen:
                        if r["entry"] not in addnodes:
                            addnodes.append(r["entry"])
                            added += 1
                        probe_map[r["entry"]] = r
                    if added:
                        dirty = True
                    notice = f"Imported {added} new addnode(s)"
            elif low == "x":
                before = len(addnodes)
                kept = []
                for e in addnodes:
                    pr = probe_map.get(e)
                    if pr is not None and not pr.get("online"):
                        probe_map.pop(e, None)
                        continue
                    kept.append(e)
                removed = before - len(kept)
                addnodes = kept
                if removed:
                    dirty = True
                    notice = f"Removed {removed} dead addnode(s)"
                else:
                    notice = "No tested dead addnodes to remove (press [t] first)"
            elif low == "l":
                targets = [e for e in addnodes if (probe_map.get(e) or {}).get("online", True)] if probe_map else list(addnodes)
                ok, msg = gridcoin_conf.apply_live_addnodes(node_cfg, targets)
                notice = msg
            elif low.startswith("d") and low[1:].isdigit():
                idx = int(low[1:]) - 1
                if 0 <= idx < len(addnodes):
                    rm = addnodes.pop(idx)
                    probe_map.pop(rm, None)
                    dirty = True
                    notice = f"Removed {rm}"

    while True:
        _clear_screen()
        loc_tag = "Demo" if is_demo else ("Remote SSH" if is_remote else "Local")
        sec_tag = f"[{target_sec}]" if target_sec else "Global"
        dirty_tag = f" {BRIGHT_YELLOW}(unsaved){RESET}" if dirty else ""
        print(f"{BOLD}{BRIGHT_CYAN}GRIDCOINRESEARCH.CONF EDITOR{RESET}  {GRAY}{conf_path}  ({loc_tag} • {sec_tag}){RESET}{dirty_tag}")
        print(f"{GRAY}Changes take effect after restarting gridcoinresearchd (0600 atomic save + .bak backup).{RESET}\n")

        tab_line = []
        for idx, (_cid, ctitle, _cdesc) in enumerate(cats):
            short = ctitle.split(" ", 1)[-1]
            if idx == cat_idx:
                tab_line.append(f"{BOLD}{BRIGHT_CYAN}[{idx + 1}:{short}]{RESET}")
            else:
                tab_line.append(f"{GRAY}{idx + 1}:{short}{RESET}")
        raw_lbl = f"{BOLD}{BRIGHT_CYAN}[6:Raw INI]{RESET}" if cat_idx == 5 else f"{GRAY}6:Raw INI{RESET}"
        tab_line.append(raw_lbl)
        print("  " + "  ".join(tab_line) + "\n")

        cur_opts = []
        if cat_idx < 5:
            cid, _ctitle, cdesc = cats[cat_idx]
            print(f"  {GRAY}{cdesc}{RESET}\n")
            cur_opts = [o for o in gridcoin_conf.CONF_OPTIONS if o["cat"] == cid]
            for idx, opt in enumerate(cur_opts, 1):
                ck = opt["key"]
                v = values.get(ck, "")
                if opt["kind"] == "secret" and v:
                    v_disp = f"{BRIGHT_YELLOW}•••••• (set){RESET}"
                elif v:
                    v_disp = f"{BRIGHT_GREEN}{v}{RESET}"
                else:
                    def_s = f"default: {opt['default']}" if opt.get("default") else "unset"
                    v_disp = f"{GRAY}({def_s}){RESET}"
                print(f"  [e{idx}] {BOLD}{opt['label']}{RESET} {GRAY}({ck}){RESET} = {v_disp}")
                print(f"      {GRAY}{opt['desc']}{RESET}")
            if cid == "research":
                print(f"\n  {BOLD}Side-Staking (sidestake=):{RESET} {len(sidestakes)} entry(ies)  {GRAY}(press [e] to manage){RESET}")
                for ss in sidestakes[:5]:
                    print(f"      • {ss}")
            elif cid == "network":
                dead_c = sum(1 for e in addnodes if (probe_map.get(e) or {}).get("online") is False)
                on_c = sum(1 for e in addnodes if (probe_map.get(e) or {}).get("online") is True)
                stat_s = f" ({on_c} online, {dead_c} dead)" if probe_map else ""
                print(f"\n  {BOLD}Addnodes (addnode=):{RESET} {len(addnodes)} entry(ies){stat_s}  {BRIGHT_CYAN}(press [n] to test / edit / prune){RESET}")
                for an in addnodes[:6]:
                    pr = probe_map.get(an)
                    badge = (
                        f"{BRIGHT_GREEN}● {pr['reason']}{RESET}" if (pr and pr["online"])
                        else (f"{BRIGHT_RED}✕ {pr['reason']}{RESET}" if pr else f"{GRAY}○ untested{RESET}")
                    )
                    print(f"      • {an:<30} {badge}")
                if len(addnodes) > 6:
                    print(f"      {GRAY}... and {len(addnodes) - 6} more{RESET}")
        else:
            try:
                preview = gridcoin_conf.merge_conf_text(
                    orig_text,
                    values,
                    addnodes=addnodes,
                    sidestakes=sidestakes,
                    network=net,
                    conf_path=conf_path,
                    target_section=target_sec,
                )
            except ValueError as exc:
                preview = f"# Validation error: {exc}\n\n{orig_text}"
            for ln in preview.splitlines()[:35]:
                if ln.strip().lower().startswith("rpcpassword="):
                    print("  rpcpassword=•••••••• (masked)")
                else:
                    print(f"  {ln}")
            total_lns = len(preview.splitlines())
            if total_lns > 35:
                print(f"  {GRAY}... ({total_lns - 35} more lines){RESET}")

        if notice:
            print(f"\n  {BRIGHT_YELLOW}{notice}{RESET}")
            notice = ""

        extra_hint = "  [e] Sidestakes" if cat_idx == 0 else ""
        print(f"\n{GRAY}[1-6] Tab  [e1..e6] Edit option  [n] Addnodes & Check{extra_hint}  [s] Save  [q] Back{RESET}")
        try:
            cmd = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            return ""
        low = cmd.lower()
        if low == "q" or not low:
            if dirty:
                try:
                    c2 = input("Discard unsaved changes? [y/N]: ").strip().lower()
                except (EOFError, KeyboardInterrupt):
                    return ""
                if c2 not in ("y", "yes"):
                    continue
            return ""
        if low in ("1", "2", "3", "4", "5", "6") and len(low) == 1:
            # Disambiguate: '1'..'6' switches tabs; 'e1'..'e9' or 'o1'..'o9' edits option
            cat_idx = int(low) - 1
            continue
        if (low.startswith(("e", "o", "a")) and low[1:].isdigit()) and cat_idx < 5:
            oi = int(low[1:]) - 1
            if 0 <= oi < len(cur_opts):
                _edit_option(cur_opts[oi])
            continue
        if low == "n":
            _run_addnode_menu()
            continue
        if low == "e" and cat_idx == 0:
            print(f"\n{BOLD}Current sidestake= entries:{RESET}")
            for idx, ss in enumerate(sidestakes, 1):
                print(f"  {idx}. {ss}")
            print(f"{GRAY}Enter 'addr,pct,desc' to add, 'd#' to delete, or blank to cancel:{RESET}")
            try:
                scmd = input("sidestake> ").strip()
            except (EOFError, KeyboardInterrupt):
                continue
            if scmd.lower().startswith("d") and scmd[1:].isdigit():
                si = int(scmd[1:]) - 1
                if 0 <= si < len(sidestakes):
                    sidestakes.pop(si)
                    dirty = True
                    notice = "Removed sidestake entry"
            elif scmd:
                sidestakes.append(scmd)
                dirty = True
                notice = "Added sidestake entry"
            continue
        if low == "s":
            try:
                final_text = gridcoin_conf.merge_conf_text(
                    orig_text,
                    values,
                    addnodes=addnodes,
                    sidestakes=sidestakes,
                    network=net,
                    conf_path=conf_path,
                    target_section=target_sec,
                )
            except ValueError as exc:
                notice = f"Validation error: {exc}"
                continue
            ok, msg = gridcoin_conf.save_gridcoin_conf(node_cfg, conf_path, final_text)
            if ok:
                orig_text = final_text
                dirty = False
            notice = msg
            continue
        notice = "Tip: use 1-6 for tabs, e1..e6 to edit an option, n for Addnode Checker, s to Save"


def _show_decoded_tx_tui(node_cfg, tx_summary, is_testnet=False, summary=None):
    """Display a decoded transaction (inputs, outputs, Gridcoin contracts & JSON) in TUI."""
    unit = "tGRC" if is_testnet else "GRC"
    show_json = False
    while True:
        _clear_screen()
        tid_s = tx_summary.get("txid_short") or str(tx_summary.get("txid") or "")[:16]
        print(f"{BOLD}{BRIGHT_CYAN}DECODED TRANSACTION — {tid_s}{RESET}  [{BRIGHT_GREEN}{tx_summary.get('kind', 'Tx')}{RESET}]\n")
        if show_json:
            lines = json.dumps(tx_summary.get("raw") or tx_summary, indent=2, default=str).splitlines()
            for ln in lines[:48]:
                print(ln)
            if len(lines) > 48:
                print(f"{GRAY}... ({len(lines) - 48} more lines truncated){RESET}")
        else:
            print(f"  {GRAY}{'TxID:':<18}{RESET} {tx_summary.get('txid', '-')}")
            print(f"  {GRAY}{'Confirmations:':<18}{RESET} {int(tx_summary.get('confirmations') or 0):,}")
            print(f"  {GRAY}{'Inputs / Outputs:':<18}{RESET} {tx_summary.get('vin_count', 0)} in / {tx_summary.get('vout_count', 0)} out")
            print(f"  {GRAY}{'Total Output:':<18}{RESET} {BRIGHT_GREEN}{float(tx_summary.get('total_out') or 0.0):,.8f} {unit}{RESET}")
            if tx_summary.get("blockhash"):
                print(f"  {GRAY}{'Block Hash:':<18}{RESET} {tx_summary['blockhash']}")
            contracts = tx_summary.get("contracts") or []
            if contracts:
                print(f"\n  {BOLD}Gridcoin Contracts ({len(contracts)}):{RESET}")
                for c in contracts:
                    print(f"    {BRIGHT_CYAN}{c['type']}{RESET} ({c.get('action') or 'payload'}): {c.get('summary', '')}")
            outputs = tx_summary.get("outputs") or []
            if outputs:
                print(f"\n  {BOLD}Outputs ({len(outputs)}):{RESET}")
                for vo in outputs[:20]:
                    val = float(vo.get("value") or 0.0)
                    print(f"    {GRAY}#{vo.get('n', 0):<2}{RESET} {vo.get('address_display', '-'):<40} {BRIGHT_GREEN if val > 0 else GRAY}{val:>16,.8f} {unit}{RESET}")
        bhash = str(tx_summary.get("blockhash") or "").strip()
        from core import block_explorer as _be
        tx_cpids = _be.extract_tx_cpids(tx_summary)
        opts = ["[j] Toggle JSON"]
        if bhash:
            opts.append("[b] Open Block")
        if tx_cpids:
            opts.append(f"[c] Inspect CPID ({tx_cpids[0][:10]}…)")
        opts.append("[Enter] Back")
        try:
            cmd = input(f"\n{GRAY}{'  '.join(opts)}: {RESET}").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return
        if not cmd or cmd == "q":
            return
        if cmd == "j":
            show_json = not show_json
        elif cmd == "b" and bhash:
            prompt_block_explorer(node_cfg, initial_query=bhash, is_testnet=is_testnet, summary=summary)
            return
        elif cmd == "c" and tx_cpids:
            prompt_cpid_inspector(node_cfg, initial_cpid=tx_cpids[0], is_testnet=is_testnet, summary=summary)


def prompt_cpid_inspector(node_cfg, initial_cpid="", is_testnet=False, summary=None, resolved_from_address=""):
    """Interactive cooked-mode CPID Researcher Inspector (1:1 GTK 4 parity)."""
    from core import block_explorer

    cpid = str(initial_cpid or "").strip().lower()
    res_addr = str(resolved_from_address or "").strip()
    if not cpid:
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}CPID RESEARCHER INSPECTOR{RESET}\n")
        try:
            cpid = input("Enter 32-char CPID (Enter to cancel): ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return ""
        if not cpid:
            return ""

    tab = 1  # 1=Overview+Projects, 2=History, 3=Raw JSON
    lb_idx = 1  # default 30 SBs
    hist_chart_mode = False
    unit = "tGRC" if is_testnet else "GRC"
    data = None
    notice = ""

    def _load(target_cpid):
        nonlocal data, notice, cpid
        cpid = target_cpid.strip().lower()
        lb = block_explorer.SB_LOOKBACK_CHOICES[lb_idx]
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}CPID RESEARCHER INSPECTOR{RESET}\n")
        print(f"{GRAY}Querying beacon, explainmagnitude & {lb}-SB history for {cpid}...{RESET}")
        res, err = block_explorer.fetch_cpid_inspection(node_cfg, cpid, lookback=lb, timeout=14.0)
        if err or not res:
            data = None
            notice = err or "CPID lookup failed."
        else:
            data = res
            notice = ""

    _load(cpid)
    while True:
        _clear_screen()
        lb = block_explorer.SB_LOOKBACK_CHOICES[lb_idx]
        tabs = "  ".join(
            f"{BOLD}{BRIGHT_CYAN}[{i}: {nm}]{RESET}" if i == tab else f"{GRAY}[{i}: {nm}]{RESET}"
            for i, nm in ((1, "Overview & Projects"), (2, f"History ({lb} SBs)"), (3, "Raw JSON"))
        )
        print(f"{BOLD}{BRIGHT_CYAN}CPID INSPECTOR — {cpid}{RESET}")
        if res_addr:
            print(f"{BRIGHT_GREEN}Resolved from GRC Address: {res_addr}{RESET}")
        print(f"{tabs}\n")
        if notice:
            print(f"{BRIGHT_RED}{notice}{RESET}\n")
        if data:
            if tab == 1:
                b = data["beacon"]
                b_col = BRIGHT_GREEN if "active" in b["status"].lower() else BRIGHT_YELLOW
                print(f"  {GRAY}{'Beacon Status:':<22}{RESET} {b_col}{b['status']}{RESET}")
                print(f"  {GRAY}{'Beacon Address:':<22}{RESET} {b['address']}")
                print(f"  {GRAY}{'Magnitude:':<22}{RESET} {BRIGHT_CYAN}{data['magnitude']:.2f}{RESET}  (Min {data['mag_min']:.2f} / Avg {data['mag_avg']:.2f} / Max {data['mag_max']:.2f})")
                print(f"  {GRAY}{'Est. Earnings:':<22}{RESET} {BRIGHT_GREEN}{data['est_daily_grc']:,.2f} {unit}/day{RESET}  •  {data['est_monthly_grc']:,.1f} {unit}/mo")
                mrc_s = data.get("mrc_summary") if isinstance(data.get("mrc_summary"), dict) else None
                if mrc_s and int(mrc_s.get("total_mrcs_paid") or 0) > 0:
                    print(
                        f"  {GRAY}{'MRC History:':<22}{RESET} {int(mrc_s['total_mrcs_paid']):,} paid  •  "
                        f"Net {float(mrc_s.get('total_net_paid') or 0.0):,.2f} {unit}  •  Avg Fee {float(mrc_s.get('avg_fee_pct') or 0.0):.1f}%"
                    )
                projs = data.get("projects") or []
                print(f"\n  {BOLD}BOINC Projects ({len(projs)}):{RESET}")
                if not projs:
                    print(f"  {GRAY}(No project breakdown returned){RESET}")
                else:
                    # 1:1 TUI proportional distribution bar (mirrors GTK 4 Donut Chart)
                    active_p = [p for p in projs if float(p.get("magnitude") or 0.0) > 0]
                    tot_pm = sum(float(p["magnitude"]) for p in active_p)
                    if active_p and tot_pm > 0:
                        from cli.terminal_box import get_terminal_size
                        from cli.terminal_theme import BRIGHT_MAGENTA, CYAN, GREEN, MAGENTA, YELLOW
                        bar_colors = (BRIGHT_CYAN, BRIGHT_GREEN, BRIGHT_MAGENTA, BRIGHT_YELLOW, BRIGHT_RED, CYAN, GREEN, YELLOW, MAGENTA)
                        tw, _th = get_terminal_size()
                        bar_w = max(36, min(68, tw - 8))
                        segs = []
                        used = 0
                        for idx, p in enumerate(active_p):
                            col = bar_colors[idx % len(bar_colors)]
                            frac = float(p["magnitude"]) / tot_pm
                            w_seg = max(1, int(round(frac * bar_w))) if idx < len(active_p) - 1 else max(1, bar_w - used)
                            if used + w_seg > bar_w:
                                w_seg = max(0, bar_w - used)
                            if w_seg > 0:
                                segs.append(f"{col}{'█' * w_seg}{RESET}")
                                used += w_seg
                        print(f"  [{''.join(segs)}]")
                        leg_bits = [
                            f"{bar_colors[i % len(bar_colors)]}■{RESET} {p['project'][:14]} {p['share_pct']:.0f}%"
                            for i, p in enumerate(active_p[:6])
                        ]
                        if len(active_p) > 6:
                            leg_bits.append(f"{GRAY}+{len(active_p) - 6} more{RESET}")
                        print(f"  {'  '.join(leg_bits)}\n")
                    print(f"  {GRAY}{'ROW':>3}  {'PROJECT':<24} {'RAC':>12} {'MAG':>9} {'SHARE':>7}{RESET}")
                    for idx, p in enumerate(projs[:20], 1):
                        print(f"  {GRAY}{idx:>3}{RESET}  {BRIGHT_CYAN}{p['project'][:24]:<24}{RESET} {p['rac']:>12,.1f} {p['magnitude']:>9.2f} {p['share_pct']:>6.1f}%")
            elif tab == 2:
                from cli.terminal_box import get_terminal_size
                from cli.terminal_charts import render_area_chart, supports_braille, supports_truecolor

                hist = data.get("history") or []
                tr = data.get("trend") or block_explorer.compute_linear_trend(
                    [r["magnitude"] for r in reversed(hist)], step_unit="SB", unit_label="mag"
                )
                t_col = BRIGHT_GREEN if tr["direction"] == "rising" else (BRIGHT_RED if tr["direction"] == "falling" else GRAY)
                mode_lbl = "Chart + Trend" if hist_chart_mode else "Table"
                print(f"  {GRAY}View:{RESET} {BRIGHT_CYAN}{mode_lbl}{RESET}  |  {t_col}{tr['summary']}{RESET}\n")
                if hist_chart_mode:
                    chron = list(reversed(hist))
                    vals = [float(r["magnitude"]) for r in chron]
                    lbls = [(r.get("date") or f"#{r['height']}")[5:10] if len(r.get("date") or "") >= 10 else f"#{r['height']}" for r in chron]
                    tw, th = get_terminal_size()
                    ch_lines = render_area_chart(
                        vals,
                        lbls,
                        width=max(64, tw - 4),
                        height=max(8, min(14, th - 12)),
                        gradient="cyan",
                        use_braille=supports_braille(),
                        truecolor=supports_truecolor(),
                        unit_suffix="",
                        zoom_y=True,
                    )
                    for ln in ch_lines:
                        print("  " + ln)
                else:
                    print(f"  {GRAY}{'ROW':>3}  {'HEIGHT':>10}  {'DATE (UTC)':<19}  {'MAGNITUDE':>10}  {'DELTA':>8}{RESET}")
                    for idx, r in enumerate(hist[:22], 1):
                        dv = r.get("delta")
                        ds = f"{dv:+.2f}" if dv is not None else "-"
                        dc = BRIGHT_GREEN if (dv or 0) > 0 else (BRIGHT_RED if (dv or 0) < 0 else GRAY)
                        print(f"  {GRAY}{idx:>3}{RESET}  {BRIGHT_CYAN}{r['height']:>10,}{RESET}  {(r.get('date') or '-')[:19]:<19}  {r['magnitude']:>10.2f}  {dc}{ds:>8}{RESET}")
            else:
                lines = json.dumps(data.get("raw") or {}, indent=2, default=str).splitlines()
                for ln in lines[:45]:
                    print(ln)
                if len(lines) > 45:
                    print(f"{GRAY}... ({len(lines) - 45} more lines truncated){RESET}")

        v_hint = f"  [v] Table/Chart  [w] Window ({lb} SBs)" if tab == 2 else "  [p <row>] Project Explorer"
        print(f"\n{GRAY}Commands: [1-3] Tabs{v_hint}  [g <cpid>] Lookup Another CPID  [i <row|height>] Inspect SB  [Enter] Back{RESET}")
        try:
            cmd = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            return ""
        if not cmd or cmd.lower() == "q":
            return ""
        low = cmd.lower()
        if low in ("1", "2", "3"):
            tab = int(low)
        elif low == "v":
            tab = 2
            hist_chart_mode = not hist_chart_mode
        elif low == "w":
            lb_idx = (lb_idx + 1) % len(block_explorer.SB_LOOKBACK_CHOICES)
            _load(cpid)
        elif low.startswith("p") and data:
            arg = cmd[2:].strip() if low.startswith("p ") else ""
            projs = data.get("projects") or []
            p_idx = (int(arg) - 1) if arg.isdigit() else 0
            if 0 <= p_idx < len(projs):
                prompt_project_inspector(
                    node_cfg,
                    project_name=projs[p_idx]["project"],
                    magnitude_unit=float(data.get("magnitude_unit") or 0.25),
                    is_testnet=is_testnet,
                )
            else:
                notice = f"Enter a project row 1..{len(projs)}."
        elif low.startswith("g"):
            arg = cmd[2:].strip() if low.startswith("g ") else ""
            if not arg:
                try:
                    arg = input("32-char CPID: ").strip()
                except (EOFError, KeyboardInterrupt):
                    continue
            if arg:
                res_addr = ""
                _load(arg)
        elif low.startswith("i") and data:
            arg = cmd[2:].strip() if low.startswith("i ") else ""
            hist = data.get("history") or []
            th = None
            if arg.isdigit():
                num = int(arg)
                th = hist[num - 1]["height"] if 1 <= num <= len(hist) else num
            elif hist:
                th = hist[0]["height"]
            if th:
                prompt_block_explorer(node_cfg, initial_query=str(th), is_testnet=is_testnet, summary=summary)


def prompt_block_explorer(node_cfg, initial_block=None, initial_query=None, is_testnet=False, summary=None):
    """Interactive cooked-mode Universal Block / TxID / CPID / Date Explorer (1:1 GTK 4 parity)."""
    from core import block_explorer

    cur_blk = None
    decoded_txs = None
    notice = ""
    view_mode = "details"  # details | txs | json
    unit = "tGRC" if is_testnet else "GRC"

    def _run_universal(q):
        nonlocal cur_blk, decoded_txs, notice, view_mode
        kind, val, perr = block_explorer.parse_block_query(q)
        if perr:
            notice = perr
            return False
        if kind == "cpid":
            prompt_cpid_inspector(node_cfg, initial_cpid=val, is_testnet=is_testnet, summary=summary)
            return True
        rtype, payload, err = block_explorer.universal_lookup(node_cfg, q, timeout=12.0)
        if err or not payload:
            notice = f"Lookup failed: {err or 'Not found'}"
            return False
        if rtype == "tx":
            _show_decoded_tx_tui(node_cfg, payload, is_testnet=is_testnet, summary=summary)
            return True
        if rtype == "cpid":
            prompt_cpid_inspector(
                node_cfg,
                initial_cpid=payload.get("cpid", ""),
                is_testnet=is_testnet,
                summary=summary,
                resolved_from_address=str(payload.get("resolved_from_address") or ""),
            )
            return True
        cur_blk = payload
        decoded_txs = None
        view_mode = "details"
        return True

    if isinstance(initial_block, dict) and initial_block:
        raw = initial_block.get("raw") if isinstance(initial_block.get("raw"), dict) else initial_block
        cur_blk = block_explorer.normalize_block_detail(raw)
    elif initial_query is not None and str(initial_query).strip():
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}BLOCK EXPLORER{RESET}\n")
        print(f"{GRAY}Looking up '{initial_query}'...{RESET}")
        _run_universal(str(initial_query).strip())
        if cur_blk is None and not notice:
            return ""
    else:
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}UNIVERSAL EXPLORER — BLOCK / TXID / CPID / ADDRESS / DATE{RESET}\n")
        print(f"{GRAY}Enter height (3400000), 64-char hash/TxID, 32-char CPID, GRC address (S…/R…), date (2026-12-25), 'latest', or 'superblock'.{RESET}")
        try:
            q = input("Query (Enter to cancel): ").strip()
        except (EOFError, KeyboardInterrupt):
            return ""
        if not q:
            return ""
        print(f"{GRAY}Looking up '{q}'...{RESET}")
        ok = _run_universal(q)
        if not ok:
            print(f"\n{BRIGHT_RED}{notice}{RESET}")
            try:
                input("Press Enter to return...")
            except (EOFError, KeyboardInterrupt):
                pass
            return ""
        if cur_blk is None:
            return ""

    while True:
        _clear_screen()
        if cur_blk:
            h = int(cur_blk.get("height") or 0)
            btype = cur_blk.get("type") or "PoS"
            badge = f"{BRIGHT_CYAN}★ SUPERBLOCK{RESET}" if cur_blk.get("is_superblock") else f"{BRIGHT_GREEN}{btype}{RESET}"
            print(f"{BOLD}{BRIGHT_CYAN}BLOCK EXPLORER — #{h:,}{RESET}  [{badge}]  {GRAY}(view: {view_mode}){RESET}")
            if notice:
                print(f"{BRIGHT_YELLOW}{notice}{RESET}")
            print()
            if view_mode == "details":
                for k, v in block_explorer.build_block_summary_pairs(cur_blk, is_testnet=is_testnet):
                    print(f"  {GRAY}{k + ':':<24}{RESET} {v}")
            elif view_mode == "txs":
                if decoded_txs is None:
                    print(f"  {GRAY}Decoding transactions & Gridcoin contracts...{RESET}")
                    dec, derr = block_explorer.fetch_block_transactions(node_cfg, cur_blk, timeout=12.0)
                    if derr:
                        print(f"  {BRIGHT_RED}Decode error: {derr}{RESET}")
                        decoded_txs = []
                    else:
                        decoded_txs = dec
                print(f"  {BOLD}Decoded Transactions in block #{h:,} ({len(decoded_txs)}):{RESET}\n")
                if not decoded_txs:
                    print(f"  {GRAY}(No transactions listed){RESET}")
                else:
                    for idx, tx in enumerate(decoded_txs[:30], 1):
                        kc = BRIGHT_CYAN if tx.get("contracts") else (BRIGHT_GREEN if tx.get("is_coinstake") else GRAY)
                        extra = tx["contracts"][0]["summary"] if tx.get("contracts") else tx.get("txid_short", "")
                        tot_o = float(tx.get("total_out") or 0.0)
                        out_s = f"{tot_o:,.4f} {unit}" if tot_o > 0 else "-"
                        print(f"  {GRAY}{idx:>2}.{RESET} {kc}{tx.get('kind', 'Tx'):<18}{RESET} {extra[:36]:<36} {out_s:>16}")
                    if len(decoded_txs) > 30:
                        print(f"  {GRAY}... ({len(decoded_txs) - 30} more transactions){RESET}")
                    print(f"\n  {GRAY}Tip: type tx1, tx2, ... to inspect full inputs, outputs & contracts.{RESET}")
            else:
                raw_obj = cur_blk.get("raw") if isinstance(cur_blk.get("raw"), dict) else cur_blk
                lines = json.dumps(raw_obj, indent=2, default=str).splitlines()
                for ln in lines[:48]:
                    print(ln)
                if len(lines) > 48:
                    print(f"{GRAY}... ({len(lines) - 48} more lines truncated){RESET}")
        else:
            print(f"{BOLD}{BRIGHT_CYAN}BLOCK EXPLORER{RESET}")
            if notice:
                print(f"\n{BRIGHT_RED}{notice}{RESET}")

        sb_hint = "  [ps/ns] Prev/Next SB" if (cur_blk and cur_blk.get("is_superblock")) else ""
        print(
            f"\n{GRAY}Commands: [p] Prev  [n] Next{sb_hint}  [g <query>] Jump (h/hash/TxID/CPID/Addr/Date)  "
            f"[l] Latest  [s] SB  [c] CPID  [t] TXs  [j] JSON  [z] SB Analysis  [Enter] Back{RESET}"
        )
        try:
            cmd = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            return ""
        notice = ""
        if not cmd or cmd.lower() == "q":
            return ""

        low = cmd.lower()
        if low == "p" and cur_blk:
            _run_universal(cur_blk.get("prev_hash") or str(max(0, int(cur_blk.get("height") or 0) - 1)))
        elif low == "n" and cur_blk:
            _run_universal(cur_blk.get("next_hash") or str(int(cur_blk.get("height") or 0) + 1))
        elif low in ("ps", "ns") and cur_blk:
            th, err = block_explorer.find_adjacent_superblock(node_cfg, cur_blk.get("height", 0), direction=(-1 if low == "ps" else 1))
            if th and not err:
                _run_universal(str(th))
            else:
                notice = err or "Adjacent superblock not found."
        elif low == "l":
            _run_universal("latest")
        elif low == "s":
            _run_universal("superblock")
        elif low == "c":
            cp = str((cur_blk or {}).get("cpid") or "").strip()
            if not block_explorer._HEX32_RE.match(cp):
                cp = ""
            prompt_cpid_inspector(node_cfg, initial_cpid=cp, is_testnet=is_testnet, summary=summary)
        elif low == "t":
            view_mode = "details" if view_mode == "txs" else "txs"
        elif low.startswith("tx") and low[2:].isdigit():
            if decoded_txs is None and cur_blk:
                decoded_txs, _ = block_explorer.fetch_block_transactions(node_cfg, cur_blk, timeout=12.0)
            ti = int(low[2:]) - 1
            if decoded_txs and 0 <= ti < len(decoded_txs):
                _show_decoded_tx_tui(node_cfg, decoded_txs[ti], is_testnet=is_testnet, summary=summary)
            else:
                notice = "Invalid transaction index."
        elif low == "j":
            view_mode = "details" if view_mode == "json" else "json"
        elif low == "z":
            prompt_superblock_analysis(node_cfg, summary=summary, is_testnet=is_testnet)
        elif low == "g" or low.startswith("g "):
            arg = cmd[2:].strip() if low.startswith("g ") else ""
            if not arg:
                try:
                    arg = input("Height, Hash/TxID, 32-char CPID, YYYY-MM-DD date, 'latest', or 'superblock': ").strip()
                except (EOFError, KeyboardInterrupt):
                    continue
            if arg:
                _run_universal(arg)
        else:
            kind, _v, perr = block_explorer.parse_block_query(cmd)
            if not perr and kind:
                _run_universal(cmd)
            else:
                notice = "Unknown command. Use p, n, ps, ns, g <query>, l, s, c, t, tx1, j, z, or Enter."


def prompt_project_inspector(node_cfg, project_row=None, project_name=None, magnitude_unit=0.25, is_testnet=False):
    """Interactive cooked-mode BOINC Project Explorer + History + What-If Calculator (1:1 GTK 4 parity)."""
    from core import block_explorer

    unit = "tGRC" if is_testnet else "GRC"
    mag_u = float(magnitude_unit or 0.25)
    if mag_u <= 0:
        mag_u = 0.25
    proj = dict(project_row) if isinstance(project_row, dict) else None
    pname = str(project_name or (proj or {}).get("name") or "").strip()
    tab = 1  # 1=Overview & Calc, 2=On-Chain History, 3=Raw JSON
    lb_idx = 1  # default 30 SBs
    hist_chart_mode = True
    hist_metric_idx = 0
    hist_metrics = (
        ("total_rac", "Total Project RAC", "RAC", "cyan"),
        ("avg_rac", "Avg RAC / CPID", "RAC", "green"),
        ("cpid_count", "Est. Active CPIDs", "CPIDs", "purple"),
        ("rac_per_1_mag", "RAC per +1 Mag", "RAC", "amber"),
        ("user_share_at_current_rac", "Your Share @ Cur RAC", "%", "cyan"),
    )
    hist_data = None
    hist_loaded_lb = None
    hist_attempted_lb = None
    notice = ""

    def _refresh():
        nonlocal proj, mag_u, notice
        if not pname:
            notice = "No project name specified."
            return
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}BOINC PROJECT EXPLORER{RESET}\n")
        print(f"{GRAY}Loading live competition & whitelist stats for '{pname}'...{RESET}")
        row, mu, err = block_explorer.fetch_project_detail(node_cfg, pname, timeout=12.0)
        if mu and mu > 0:
            mag_u = float(mu)
        if err or not row:
            notice = err or f"Project '{pname}' not found."
        else:
            proj = row
            notice = ""

    def _load_history(force=False):
        nonlocal hist_data, hist_loaded_lb, hist_attempted_lb, notice
        lb = block_explorer.SB_LOOKBACK_CHOICES[lb_idx]
        if not force and hist_attempted_lb == lb:
            return
        hist_attempted_lb = lb
        target_p = (proj or {}).get("name") or pname
        u_rac = float((proj or {}).get("user_rac") or 0.0)
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}PROJECT HISTORY — {target_p}{RESET}\n")
        print(f"{GRAY}Fetching {lb} on-chain superblock contracts via superblocks({lb}, true)...{RESET}")
        hres, herr = block_explorer.fetch_project_history(node_cfg, target_p, lookback=lb, user_rac=u_rac, timeout=22.0)
        if herr or not hres:
            notice = herr or "Failed to load project history."
            hist_data = None
        else:
            hist_data = hres
            hist_loaded_lb = lb
            notice = ""

    if not proj or not (proj.get("total_rac") or proj.get("project_mag_pool") or proj.get("raw_contract")):
        _refresh()

    if not proj:
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}BOINC PROJECT EXPLORER{RESET}\n")
        print(f"{BRIGHT_RED}{notice or 'Unable to load project details.'}{RESET}")
        try:
            input("\nPress Enter to return...")
        except (EOFError, KeyboardInterrupt):
            pass
        return ""

    target_rac = float(proj.get("user_rac") or 0.0) or float(proj.get("avg_rac") or 0.0) or 100000.0

    while True:
        _clear_screen()
        lb = block_explorer.SB_LOOKBACK_CHOICES[lb_idx]
        dname = proj.get("display_name") or proj.get("name") or "Project"
        st = proj.get("status") or "Active"
        st_low = st.lower()
        st_col = BRIGHT_YELLOW if "grey" in st_low else (BRIGHT_RED if ("exclud" in st_low or "remov" in st_low) else BRIGHT_GREEN)
        tabs_bar = "  ".join(
            f"{BOLD}{BRIGHT_CYAN}[{i}: {nm}]{RESET}" if i == tab else f"{GRAY}[{i}: {nm}]{RESET}"
            for i, nm in ((1, "Overview & Calc"), (2, f"History ({lb} SBs)"), (3, "Raw JSON"))
        )
        print(f"{BOLD}{BRIGHT_CYAN}PROJECT EXPLORER — {dname}{RESET}  [{st_col}{st}{RESET}]")
        print(f"{tabs_bar}")
        if notice:
            print(f"{BRIGHT_YELLOW}{notice}{RESET}")
        print()

        if tab == 3:
            raw_obj = {
                "project": proj.get("name"),
                "display_name": dname,
                "status": st,
                "whitelist": proj.get("raw_whitelist") or {},
                "contract": proj.get("raw_contract") or {},
            }
            lines = json.dumps(raw_obj, indent=2, default=str).splitlines()
            for ln in lines[:46]:
                print(ln)
            if len(lines) > 46:
                print(f"{GRAY}... ({len(lines) - 46} more lines truncated){RESET}")
        elif tab == 2:
            if hist_data is None:
                _load_history(force=False)
            rows = (hist_data or {}).get("history") or []
            if not rows:
                print(f"  {GRAY}No on-chain superblock contract history found for this project.{RESET}")
            elif hist_chart_mode:
                from cli.terminal_box import get_terminal_size
                from cli.terminal_charts import render_area_chart, supports_braille, supports_truecolor

                mkey, mlbl, munit, mgrad = hist_metrics[hist_metric_idx]
                chron = list(reversed(rows))
                vals, lbls = [], []
                for r in chron:
                    if r.get(mkey) is None:
                        continue
                    vals.append(float(r[mkey]))
                    lbls.append(r.get("short_date") or block_explorer.format_short_sb_date(r.get("date"), r.get("ts", 0), r["height"]))
                if not vals:
                    print(f"  {GRAY}No values for '{mlbl}' (press [m] to switch metric).{RESET}")
                else:
                    tr = block_explorer.compute_linear_trend(vals, step_unit="SB", unit_label=munit)
                    t_col = BRIGHT_GREEN if tr["direction"] == "rising" else (BRIGHT_RED if tr["direction"] == "falling" else GRAY)
                    u_note = ""
                    if mkey == "avg_rac" and float(proj.get("user_rac") or 0.0) > 0:
                        u_note = f"  |  {BRIGHT_CYAN}Your RAC: {float(proj['user_rac']):,.0f}{RESET}"
                    print(f"  {BOLD}{BRIGHT_CYAN}{mlbl}{RESET}  |  {t_col}{tr['summary']}{RESET}{u_note}\n")
                    tw, th = get_terminal_size()
                    ch_lines = render_area_chart(
                        vals,
                        lbls,
                        width=max(64, tw - 4),
                        height=max(8, min(14, th - 12)),
                        gradient=mgrad,
                        use_braille=supports_braille(),
                        truecolor=supports_truecolor(),
                        unit_suffix=("" if munit == "RAC" else munit),
                        zoom_y=True,
                    )
                    for ln in ch_lines:
                        print("  " + ln)
            else:
                print(f"  {GRAY}{'HEIGHT':>10}  {'DATE (UTC)':<19}  {'CPIDS':>6}  {'AVG RAC':>10}  {'TOTAL RAC':>13}  {'RAC/1MAG':>10}{RESET}")
                for r in rows[:24]:
                    print(
                        f"  {BRIGHT_CYAN}{r['height']:>10,}{RESET}  {(r.get('date') or '-')[:19]:<19}  "
                        f"{r['cpid_count']:>6,}  {r['avg_rac']:>10,.0f}  {r['total_rac']:>13,.0f}  {BRIGHT_GREEN}{r['rac_per_1_mag']:>10,.0f}{RESET}"
                    )
                if len(rows) > 24:
                    print(f"  {GRAY}... ({len(rows) - 24} older superblocks in window){RESET}")
        else:
            gdpr = proj.get("gdpr_controls")
            gdpr_s = "Yes (requires stats consent)" if gdpr is True else ("No" if gdpr is False else "-")
            print(f"{BOLD}PROFILE & WHITELIST{RESET}")
            print(f"  {GRAY}{'Contract Key:':<24}{RESET} {proj.get('name', '-')}")
            print(f"  {GRAY}{'Whitelist Status:':<24}{RESET} {st_col}{proj.get('whitelist_status') or st}{RESET}")
            print(f"  {GRAY}{'GDPR Controls:':<24}{RESET} {gdpr_s}  |  {GRAY}Updated:{RESET} {proj.get('whitelisted_time') or '-'}")
            if proj.get("display_url"):
                print(f"  {GRAY}{'Website:':<24}{RESET} {BRIGHT_CYAN}{proj['display_url']}{RESET}")

            cpids = int(proj.get("cpid_count") or 0)
            avg_r = float(proj.get("avg_rac") or 0.0)
            tot_r = float(proj.get("total_rac") or 0.0)
            pool = float(proj.get("project_mag_pool") or 0.0)
            r1m = float(proj.get("rac_per_1_mag") or 0.0)
            r1g = float(proj.get("rac_per_1_grc_day") or 0.0)
            t_cr = float(proj.get("team_total_credit") or 0.0)
            a_cr = float(proj.get("all_cpid_total_credit") or 0.0)
            cr_pct = float(proj.get("gridcoin_credit_share_pct") or 0.0)
            urac = float(proj.get("user_rac") or 0.0)
            umag = float(proj.get("user_mag") or 0.0)

            print(f"\n{BOLD}COMPETITION & GRIDCOIN FOOTPRINT{RESET}")
            print(f"  {GRAY}{'Est. Active CPIDs:':<24}{RESET} {BRIGHT_CYAN}~{cpids:,}{RESET}" if cpids > 0 else f"  {GRAY}{'Est. Active CPIDs:':<24}{RESET} -")
            print(f"  {GRAY}{'Total / Avg RAC:':<24}{RESET} {tot_r:,.0f} total  •  {avg_r:,.1f} avg/CPID" if tot_r > 0 else f"  {GRAY}{'Total / Avg RAC:':<24}{RESET} -")
            print(f"  {GRAY}{'Project Mag Pool:':<24}{RESET} {BRIGHT_CYAN}{pool:,.2f} mag{RESET}  |  {BRIGHT_GREEN}{r1m:,.1f} RAC / +1 Mag{RESET}" if pool > 0 else f"  {GRAY}{'Project Mag Pool:':<24}{RESET} {BRIGHT_YELLOW}0.00 (inactive / greylisted){RESET}")
            if r1g > 0:
                print(f"  {GRAY}{f'RAC / +1 {unit}/day:':<24}{RESET} {r1g:,.1f} RAC  (mag unit {mag_u:.4f})")
            if urac > 0 or umag > 0:
                print(f"  {GRAY}{'Your Contribution:':<24}{RESET} {BRIGHT_GREEN}RAC {urac:,.1f} ({float(proj.get('user_rac_share_pct') or 0.0):.3f}%)  •  Mag {umag:.2f}{RESET}")
            if t_cr > 0 and a_cr > 0:
                bar_w = 24
                filled = max(0, min(bar_w, int(round(cr_pct / 100.0 * bar_w))))
                bar_s = f"{BRIGHT_CYAN}{'█' * filled}{GRAY}{'░' * (bar_w - filled)}{RESET}"
                print(f"  {GRAY}{'Gridcoin Credit Share:':<24}{RESET} [{bar_s}] {BRIGHT_CYAN}{cr_pct:.1f}%{RESET}  ({t_cr:,.0f} / {a_cr:,.0f})")

            # What-If RAC Calculator
            est = block_explorer.estimate_project_rac_rewards(proj, target_rac, magnitude_unit=mag_u)
            print(f"\n{BOLD}\"WHAT-IF\" RAC CALCULATOR (Target RAC: {BRIGHT_CYAN}{target_rac:,.0f}{RESET}{BOLD}){RESET}")
            print(
                f"  Est. Magnitude: {BRIGHT_CYAN}{est['est_mag']:.2f}{RESET}  |  "
                f"Est. Daily: {BRIGHT_GREEN}+{est['est_daily_grc']:,.2f} {unit}/day{RESET}  |  "
                f"Est. 30d: {BRIGHT_GREEN}+{est['est_monthly_grc']:,.1f} {unit}{RESET}  |  "
                f"Share: {est['est_share_pct']:.3f}%"
            )

        if tab == 2:
            hint = f"[1-3] Tabs  [w] Window ({lb} SBs)  [v] Chart/Table  [m] Metric  [r] Refresh  [Enter] Back"
        else:
            hint = "[1-3] Tabs  [w <rac>] What-If RAC  [a] Avg RAC  [x] 2x Avg  [r] Refresh  [Enter] Back"
        print(f"\n{GRAY}Commands: {hint}{RESET}")
        try:
            cmd = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            return ""
        notice = ""
        if not cmd or cmd.lower() == "q":
            return ""
        low = cmd.lower()
        if low in ("1", "2", "3"):
            tab = int(low)
            if tab == 2:
                _load_history(force=False)
        elif low == "j":
            tab = 1 if tab == 3 else 3
        elif low == "r":
            if tab == 2:
                _load_history(force=True)
            else:
                _refresh()
        elif low == "v":
            tab = 2
            hist_chart_mode = not hist_chart_mode
            _load_history(force=False)
        elif low == "m":
            tab = 2
            hist_chart_mode = True
            hist_metric_idx = (hist_metric_idx + 1) % len(hist_metrics)
            _load_history(force=False)
        elif low == "w" and tab == 2:
            lb_idx = (lb_idx + 1) % len(block_explorer.SB_LOOKBACK_CHOICES)
            _load_history(force=True)
        elif low == "a":
            target_rac = float(proj.get("avg_rac") or 100000.0)
        elif low == "x":
            target_rac = float(proj.get("avg_rac") or 100000.0) * 2.0
        elif low == "w" or low.startswith("w "):
            arg = cmd[2:].strip() if low.startswith("w ") else ""
            if not arg:
                try:
                    arg = input("Target BOINC RAC: ").strip()
                except (EOFError, KeyboardInterrupt):
                    continue
            try:
                val = float(arg.replace(",", "").replace(" ", ""))
                if val < 0:
                    raise ValueError
                target_rac = val
            except ValueError:
                notice = "Enter a valid non-negative RAC number."
        elif tab == 1 and low.replace(",", "").replace(".", "", 1).isdigit():
            target_rac = float(low.replace(",", ""))
        else:
            notice = "Use 1-3 (Tabs), w (Window / What-If RAC), v (Chart/Table), m (Metric), r (Refresh), or Enter."


def prompt_superblock_analysis(node_cfg, summary=None, is_testnet=False):
    """Interactive cooked-mode Superblock Analysis, Projects, Leaderboard, Beacons & Protocol Rules."""
    from core import block_explorer

    lb_idx = 1  # default 30 superblocks
    tab = 1  # 1=Overview, 2=History, 3=Projects, 4=Leaderboard, 5=Beacons, 6=Protocol, 7=Raw JSON
    hist_chart_mode = False
    lb_show_all = False
    sb_metric_idx = 0
    proj_sort_idx = 0
    proj_sort_asc = False
    bcn_data = None
    bcn_filter_idx = 0
    bcn_filters = (("all", "All"), ("active", "Active"), ("pending", "Pending"), ("expiring", "Expiring ≤30d"))
    bcn_search = ""
    proto_data = None
    unit = "tGRC" if is_testnet else "GRC"
    sb_metrics = (
        ("active_beacons", "Active Beacons", "", "purple"),
        ("interval_hours", "SB Interval (Hours)", "h", "amber"),
        ("user_magnitude", "Your CPID Magnitude", "mag", "cyan"),
        ("total_cpids", "Total CPIDs", "", "green"),
    )
    cpid = str((summary or {}).get("cpid") or "")
    data = None
    notice = ""
    custom_diff_line = ""

    def _reload():
        nonlocal data, notice, custom_diff_line
        custom_diff_line = ""
        lb = block_explorer.SB_LOOKBACK_CHOICES[lb_idx]
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}SUPERBLOCK ANALYSIS & SCRAPER CONVERGENCE{RESET}\n")
        print(f"{GRAY}Querying last {lb} superblocks, convergence report & project averages...{RESET}")
        res, err = block_explorer.fetch_superblock_analysis(node_cfg, lookback=lb, cpid=cpid, timeout=14.0)
        if err or not res:
            notice = err or "Failed to load superblock analysis."
            data = None
        else:
            data = res
            notice = ""

    def _load_beacons(force=False):
        nonlocal bcn_data, notice
        if not force and bcn_data is not None:
            return
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}NETWORK BEACONS EXPLORER{RESET}\n")
        print(f"{GRAY}Loading live beaconreport...{RESET}")
        res, err = block_explorer.fetch_beacons_report(node_cfg, timeout=16.0)
        if err or not res:
            notice = err or "beaconreport unavailable."
        else:
            bcn_data = res
            notice = ""

    def _load_protocol(force=False):
        nonlocal proto_data, notice
        if not force and proto_data is not None:
            return
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}ON-CHAIN PROTOCOL RULES & MRC ECONOMICS{RESET}\n")
        print(f"{GRAY}Loading listprotocolentries & network getmrcinfo...{RESET}")
        res, err = block_explorer.fetch_protocol_rules(node_cfg, timeout=14.0)
        if err or not res:
            notice = err or "Protocol rules unavailable."
        else:
            proto_data = res
            notice = ""

    def _fmt_d(val, is_float=False):
        if val is None:
            return f"{GRAY}-{RESET}"
        if is_float:
            if val > 0.005:
                return f"{BRIGHT_GREEN}+{val:.2f}{RESET}"
            if val < -0.005:
                return f"{BRIGHT_RED}{val:.2f}{RESET}"
            return f"{GRAY}0.00{RESET}"
        iv = int(val)
        if iv > 0:
            return f"{BRIGHT_GREEN}+{iv:,}{RESET}"
        if iv < 0:
            return f"{BRIGHT_RED}{iv:,}{RESET}"
        return f"{GRAY}0{RESET}"

    _reload()
    while True:
        _clear_screen()
        lb = block_explorer.SB_LOOKBACK_CHOICES[lb_idx]
        tabs_bar = "  ".join(
            f"{BOLD}{BRIGHT_CYAN}[{i}: {nm}]{RESET}" if i == tab else f"{GRAY}[{i}: {nm}]{RESET}"
            for i, nm in ((1, "Overview"), (2, "History"), (3, "Projects"), (4, "Leaderboard"), (5, "Beacons"), (6, "Protocol"), (7, "JSON"))
        )
        print(f"{BOLD}{BRIGHT_CYAN}SUPERBLOCK ANALYSIS{RESET}  {GRAY}(Window: {lb} SBs){RESET}")
        print(f"{tabs_bar}\n")
        if notice:
            print(f"{BRIGHT_YELLOW}{notice}{RESET}\n")

        if not data:
            print(f"{BRIGHT_RED}No superblock data available.{RESET}")
        elif tab == 1:
            conv = data.get("convergence") or {}
            latest = data.get("latest") or {}
            diff = data.get("diff")
            cmeta = data.get("contract_meta") or {}
            h_col = BRIGHT_RED if data.get("is_overdue") else BRIGHT_GREEN
            avg_i = data.get("avg_interval_hours")
            cad = (
                f"{avg_i:.2f}h avg (min {data['min_interval_hours']:.1f}h / max {data['max_interval_hours']:.1f}h)"
                if avg_i is not None else "N/A"
            )
            print(f"{BOLD}SUPERBLOCK HEALTH & CADENCE{RESET}")
            print(f"  {GRAY}{'Current Superblock:':<24}{RESET} {BRIGHT_CYAN}#{int(data.get('current_height') or 0):,}{RESET}  ({data.get('current_timestamp', '-')})")
            print(f"  {GRAY}{'Age & Health:':<24}{RESET} {h_col}{data.get('age_str', 'N/A')} — {data.get('health_status', '-')}{RESET}")
            if data.get("pending_height"):
                print(f"  {GRAY}{'Pending SB Height:':<24}{RESET} #{int(data['pending_height']):,}")
            print(f"  {GRAY}{'Interval Cadence:':<24}{RESET} {cad}")
            late_c = int(data.get("late_count") or 0)
            l_col = BRIGHT_YELLOW if late_c > 0 else BRIGHT_GREEN
            print(f"  {GRAY}{'Late SBs (>28h):':<24}{RESET} {l_col}{late_c}{RESET} of {max(0, int(data.get('count') or 0) - 1)} intervals")
            print(f"  {GRAY}{'Active Beacons (Δ):':<24}{RESET} {int(latest.get('active_beacons') or 0):,}  ({_fmt_d(data.get('beacon_window_delta'))})")
            print(f"  {GRAY}{'Network Mag / Projs:':<24}{RESET} {float(latest.get('total_magnitude') or 0.0):,.0f}  •  {int(latest.get('total_projects') or 0)} projects")
            if cmeta.get("beacon_participant_count") or cmeta.get("avg_mag"):
                p_s = f"{int(cmeta.get('beacon_participant_count') or 0):,} earning CPIDs"
                if cmeta.get("avg_mag"):
                    p_s += f"  •  Avg Mag {float(cmeta['avg_mag']):.2f}"
                if cmeta.get("size"):
                    p_s += f"  •  {gridcoin_rpc.fmt_bytes(cmeta['size'])}"
                print(f"  {GRAY}{'Contract Summary:':<24}{RESET} {p_s}")
            if latest.get("user_magnitude") is not None:
                print(f"  {GRAY}{'Your CPID Mag (Δ):':<24}{RESET} {BRIGHT_CYAN}{latest['user_magnitude']:.2f}{RESET}  ({_fmt_d(data.get('user_mag_window_delta'), True)})")

            if diff:
                print(f"\n{BOLD}LATEST vs PREVIOUS (#{diff['latest_height']:,} vs #{diff['prev_height']:,}){RESET}")
                iv_s = f"{diff['interval_hours']:.2f}h ({diff.get('interval_blocks') or 0:,} blks)" if diff.get("interval_hours") is not None else "-"
                print(f"  {GRAY}{'Interval:':<24}{RESET} {iv_s}")
                print(f"  {GRAY}{'Active Beacons:':<24}{RESET} {diff['beacons_prev']:,} -> {diff['beacons_now']:,}  ({_fmt_d(diff.get('beacons_delta'))})")
                print(f"  {GRAY}{'Total CPIDs:':<24}{RESET} {diff['cpids_prev']:,} -> {diff['cpids_now']:,}  ({_fmt_d(diff.get('cpids_delta'))})")
                print(f"  {GRAY}{'Total Magnitude:':<24}{RESET} {diff['total_mag_prev']:,.1f} -> {diff['total_mag_now']:,.1f}  ({_fmt_d(diff.get('total_mag_delta'), True)})")
                if diff.get("user_mag_now") is not None and diff.get("user_mag_prev") is not None:
                    print(f"  {GRAY}{'Your CPID Magnitude:':<24}{RESET} {diff['user_mag_prev']:.2f} -> {diff['user_mag_now']:.2f}  ({_fmt_d(diff.get('user_mag_delta'), True)})")

            c_col = BRIGHT_GREEN if conv.get("converged") is True else (BRIGHT_RED if conv.get("converged") is False else GRAY)
            print(f"\n{BOLD}SCRAPER CONVERGENCE (convergencereport){RESET}")
            print(f"  {GRAY}{'Status:':<24}{RESET} {c_col}{conv.get('status_text', 'Unavailable')}{RESET}")
            if conv.get("convergence_datetime"):
                print(f"  {GRAY}{'Convergence Time:':<24}{RESET} {conv['convergence_datetime']}")
            if conv.get("quorum_hash"):
                print(f"  {GRAY}{'Quorum Hash:':<24}{RESET} {conv['quorum_hash']}")
            conv_p = conv.get("converged_projects") or []
            excl_p = conv.get("excluded_projects") or []
            grey_p = conv.get("greylisted_projects") or []
            if conv_p:
                print(f"  {GRAY}{f'Converged ({len(conv_p)}):':<24}{RESET} {', '.join(conv_p[:8])}" + (f" (+{len(conv_p) - 8} more)" if len(conv_p) > 8 else ""))
            if excl_p:
                print(f"  {GRAY}{f'Excluded ({len(excl_p)}):':<24}{RESET} {BRIGHT_RED}{', '.join(excl_p)}{RESET}")
            if grey_p:
                g_s = ", ".join(g["project_name"] for g in grey_p)
                print(f"  {GRAY}{f'Greylisted ({len(grey_p)}):':<24}{RESET} {BRIGHT_YELLOW}{g_s}{RESET}")
            for sc in (conv.get("scrapers") or [])[:10]:
                sl = sc["status"].lower()
                sc_c = BRIGHT_GREEN if ("includ" in sl or "converg" in sl or "ok" in sl) else (BRIGHT_RED if "exclud" in sl else BRIGHT_YELLOW)
                seen_s = sc.get("last_seen") or ""
                hash_s = sc.get("hash") or ""
                print(f"    {sc['id']:<35} {sc_c}{sc['status']:<10}{RESET} {GRAY}{seen_s:<23}{RESET} {BRIGHT_CYAN}{hash_s}{RESET}")

        elif tab == 2:
            rows = data.get("history") or []
            if hist_chart_mode:
                from cli.terminal_box import get_terminal_size
                from cli.terminal_charts import render_area_chart, supports_braille, supports_truecolor

                mkey, mlbl, munit, mgrad = sb_metrics[sb_metric_idx]
                chron = list(reversed(rows))
                vals, lbls = [], []
                for r in chron:
                    if r.get(mkey) is None:
                        continue
                    vals.append(float(r[mkey]))
                    lbls.append(r.get("short_date") or block_explorer.format_short_sb_date(r.get("date"), r.get("ts", 0), r["height"]))
                tr = block_explorer.compute_linear_trend(vals, step_unit="SB", unit_label=munit)
                t_col = BRIGHT_GREEN if tr["direction"] == "rising" else (BRIGHT_RED if tr["direction"] == "falling" else GRAY)
                print(f"  {BOLD}{BRIGHT_CYAN}{mlbl}{RESET}  |  {t_col}{tr['summary']}{RESET}\n")
                tw, th = get_terminal_size()
                ch_lines = render_area_chart(
                    vals,
                    lbls,
                    width=max(64, tw - 4),
                    height=max(8, min(14, th - 12)),
                    gradient=mgrad,
                    use_braille=supports_braille(),
                    truecolor=supports_truecolor(),
                    unit_suffix=munit,
                    zoom_y=True,
                )
                for ln in ch_lines:
                    print("  " + ln)
            else:
                if custom_diff_line:
                    print(f"{BRIGHT_CYAN}{custom_diff_line}{RESET}\n")
                print(f"{GRAY}{'ROW':>3}  {'HEIGHT':>10}  {'DATE (UTC)':<19}  {'INTVL':>6}  {'BEACONS':>12}  {'PROJ':>4}  {'YOUR MAG':>12}{RESET}")
                for idx, r in enumerate(rows[:25], 1):
                    iv = f"{r['interval_hours']:.1f}h" if r.get("interval_hours") is not None else "-"
                    iv_c = BRIGHT_YELLOW if r.get("is_late") else (BRIGHT_GREEN if r.get("interval_hours") is not None else GRAY)
                    b_s = f"{r['active_beacons']:,}"
                    if r.get("delta_beacons") is not None:
                        b_s += f"({r['delta_beacons']:+d})"
                    um = r.get("user_magnitude")
                    u_s = f"{um:.2f}" if um is not None else "-"
                    print(
                        f"{GRAY}{idx:>3}{RESET}  {BRIGHT_CYAN}{r['height']:>10,}{RESET}  "
                        f"{(r.get('date') or '-')[:19]:<19}  {iv_c}{iv:>6}{RESET}  "
                        f"{b_s:>12}  {int(r.get('total_projects') or 0):>4}  {u_s:>12}"
                    )
                if len(rows) > 25:
                    print(f"{GRAY}... ({len(rows) - 25} older superblocks in window){RESET}")

        elif tab == 3:
            s_key, s_lbl = block_explorer.PROJECT_SORT_KEYS[proj_sort_idx]
            projs = block_explorer.sort_projects(data.get("projects") or [], s_key, ascending=proj_sort_asc)
            dir_ch = "▲" if proj_sort_asc else "▼"
            print(f"{GRAY}Sorted by:{RESET} {BRIGHT_CYAN}{s_lbl} {dir_ch}{RESET}\n")
            print(f"{GRAY}{'ROW':>3} {'PROJECT':<21} {'STATUS':<13} {'CPIDS':>5} {'AVG RAC':>9} {'TOTAL RAC':>12} {'RAC/1MAG':>9} {'Y.MAG':>7}{RESET}")
            for idx, p in enumerate(projs[:28], 1):
                um = float(p.get("user_mag") or 0.0)
                ar = float(p.get("avg_rac") or 0.0)
                tr = float(p.get("total_rac") or 0.0)
                cp = int(p.get("cpid_count") or 0)
                r1m = float(p.get("rac_per_1_mag") or 0.0)
                dname = p.get("display_name") or p["name"]
                p_c = BRIGHT_CYAN if um > 0 else RESET
                print(
                    f"{GRAY}{idx:>3}{RESET} {p_c}{dname[:21]:<21}{RESET} {(p.get('status') or 'Active')[:13]:<13} "
                    f"{(f'{cp:,}' if cp > 0 else '-'):>5} {(f'{ar:,.0f}' if ar > 0 else '-'):>9} "
                    f"{(f'{tr:,.0f}' if tr > 0 else '-'):>12} {(f'{r1m:,.0f}' if r1m > 0 else '-'):>9} "
                    f"{(f'{um:.2f}' if um > 0 else '-'):>7}"
                )
            print(f"\n{GRAY}Tip: type `i <row>` for Project Explorer, `s` to cycle sort column, `a` to flip ▲/▼.{RESET}")

        elif tab == 4:
            lbd = data.get("leaderboard") or {}
            top = lbd.get("top_cpids") or []
            tot_p = int(lbd.get("total_participants") or 0)
            avg_m = float(lbd.get("avg_mag") or 0.0)
            if not lbd.get("available"):
                print(f"{GRAY}Daemon did not include contract.magnitudes in currentcontractaverage.{RESET}")
            else:
                if lbd.get("user_rank"):
                    vs_a = lbd.get("user_vs_avg_pct")
                    vs_s = f" ({vs_a:+.1f}% vs avg {avg_m:.2f})" if vs_a is not None else ""
                    print(
                        f"{BRIGHT_CYAN}★ Your Rank: #{lbd['user_rank']:,} / {tot_p:,}  "
                        f"(Top {lbd['user_percentile']:.1f}%)  •  Mag {lbd['user_mag']:.2f}{vs_s}{RESET}\n"
                    )
                else:
                    print(
                        f"{GRAY}Active Earning Researchers: {tot_p:,}  •  Avg Mag: {avg_m:.2f}  •  "
                        f"Total Mag: {float(lbd.get('total_magnitude') or 0.0):,.0f}{RESET}\n"
                    )
                limit = 50 if lb_show_all else 25
                print(f"{GRAY}{'RANK':>5}  {'CPID':<34}  {'MAGNITUDE':>10}  {'SHARE':>7}  {f'EST {unit}/D':>12}{RESET}")
                for item in top[:limit]:
                    is_u = bool(item.get("is_user"))
                    rc = BRIGHT_CYAN if is_u else (BRIGHT_GREEN if item["rank"] <= 3 else RESET)
                    tag_u = " ★" if is_u else ""
                    print(
                        f"{rc}#{item['rank']:>4}{RESET}  {rc}{item['cpid']:<32}{tag_u:<2}{RESET}  "
                        f"{item['magnitude']:>10,.2f}  {item['share_pct']:>6.2f}%  "
                        f"{BRIGHT_GREEN}{item['est_daily_grc']:>12,.2f}{RESET}"
                    )
                if len(top) > limit:
                    print(f"{GRAY}... showing top {limit} of {len(top)} (type `m` to toggle Top 25 / Top 50){RESET}")
                print(f"\n{GRAY}Tip: type `i <rank>` to inspect any researcher CPID.{RESET}")

        elif tab == 5:
            if bcn_data is None:
                _load_beacons(force=False)
            if not bcn_data:
                print(f"{GRAY}Network beacon report unavailable.{RESET}")
            else:
                fk, flbl = bcn_filters[bcn_filter_idx]
                q_s = bcn_search.strip().lower()
                matched = []
                for b in (bcn_data.get("beacons") or []):
                    if fk == "active" and not b["is_active"]:
                        continue
                    if fk == "pending" and not b["is_pending"]:
                        continue
                    if fk == "expiring" and not b["expiring_soon"]:
                        continue
                    if q_s and (q_s not in b["cpid"].lower()) and (q_s not in b["address"].lower()):
                        continue
                    matched.append(b)
                print(
                    f"{GRAY}Total:{RESET} {bcn_data['total']:,}  •  {BRIGHT_GREEN}Active:{RESET} {bcn_data['active']:,}  •  "
                    f"{BRIGHT_CYAN}Pending:{RESET} {bcn_data['pending']:,}  •  {BRIGHT_YELLOW}Exp ≤30d:{RESET} {bcn_data['expiring_30d']:,}  •  "
                    f"Filter: {BRIGHT_CYAN}{flbl}{RESET}" + (f"  Search: '{bcn_search}'" if bcn_search else "") + "\n"
                )
                print(f"{GRAY}{'ROW':>3}  {'CPID':<32}  {'ADDRESS':<34}  {'STATUS':<9}  {'AGE':>6}{RESET}")
                for idx, b in enumerate(matched[:24], 1):
                    st_t = f"Exp {b['days_left']:.0f}d" if b["expiring_soon"] else b["status_text"]
                    sc = BRIGHT_YELLOW if b["expiring_soon"] else (BRIGHT_CYAN if b["is_pending"] else (BRIGHT_GREEN if b["is_active"] else GRAY))
                    age_s = f"{b['age_days']:,.0f}d" if b.get("age_days") is not None else "-"
                    print(f"{GRAY}{idx:>3}{RESET}  {b['cpid']:<32}  {b['address'][:34]:<34}  {sc}{st_t[:9]:<9}{RESET}  {age_s:>6}")
                if len(matched) > 24:
                    print(f"{GRAY}... showing 24 of {len(matched):,} matching beacons (type `/ <query>` to filter){RESET}")
                print(f"\n{GRAY}Tip: type `i <row>` to inspect CPID, `f` to cycle status filter, `/ <text>` to search.{RESET}")

        elif tab == 6:
            if proto_data is None:
                _load_protocol(force=False)
            if not proto_data:
                print(f"{GRAY}Protocol rules unavailable.{RESET}")
            else:
                proto = proto_data.get("protocol") or {}
                nmrc = proto_data.get("network_mrc") or {}
                print(f"{BOLD}ON-CHAIN PROTOCOL DIRECTIVES (listprotocolentries — {proto.get('active_count', 0)} active){RESET}")
                for e in (proto.get("entries") or [])[:18]:
                    kc = GRAY if e["is_deleted"] else BRIGHT_CYAN
                    vc = GRAY if e["is_deleted"] else BRIGHT_GREEN
                    print(f"  {kc}{e['key']:<36}{RESET} {vc}{e['display_value'][:42]}{RESET}")
                    print(f"    {GRAY}{e['description']} ({e['status']}, {e['time_utc']}){RESET}")
                print(f"\n{BOLD}MRC PROTOCOL ECONOMICS{RESET}")
                print(f"  {GRAY}{'Protocol Formula:':<24}{RESET} Min 14d  •  Fee = 40% × (14 / days)  •  80% Foundation / 20% Staker")
                if nmrc.get("available"):
                    print(f"  {GRAY}{'MRCs Paid (7d):':<24}{RESET} {int(nmrc.get('total_mrcs_paid') or 0):,}  ({int(nmrc.get('total_mrcs_fee_boosted') or 0):,} boosted)")
                    print(f"  {GRAY}{'Claimed / Net (7d):':<24}{RESET} {float(nmrc.get('total_research_rewards') or 0.0):,.2f} / {BRIGHT_GREEN}{float(nmrc.get('total_net_paid') or 0.0):,.2f} {unit}{RESET}")
                    print(f"  {GRAY}{'Foundation / Staker:':<24}{RESET} {BRIGHT_YELLOW}{float(nmrc.get('total_foundation_fees') or 0.0):,.2f}{RESET} / {float(nmrc.get('total_staker_fees') or 0.0):,.2f} {unit}  (Avg {float(nmrc.get('avg_fee_pct') or 0.0):.2f}%)")
                else:
                    print(f"  {GRAY}{'7d Network MRC Stats:':<24}{RESET} On-demand only (type `n` to query last 7d without full V12 scan)")
                print(f"\n{GRAY}Tip: type `m` to open MRC Fee Calculator, `n` to load last 7d network MRC stats.{RESET}")

        else:
            lines = json.dumps(data.get("raw") or {}, indent=2, default=str).splitlines()
            for ln in lines[:45]:
                print(ln)
            if len(lines) > 45:
                print(f"{GRAY}... ({len(lines) - 45} more lines truncated){RESET}")

        extra_h = ""
        if tab == 2:
            extra_h = "  [v] Table/Chart" + ("  [m] Metric" if hist_chart_mode else "") + "  [c <r1> <r2>] Diff"
        elif tab == 3:
            extra_h = "  [s] Sort  [a] ▲/▼  [i <row>] Project & Calc"
        elif tab == 4:
            extra_h = "  [i <rank>] Inspect CPID  [m] Top 25/50"
        elif tab == 5:
            extra_h = "  [f] Filter  [/ <q>] Search  [i <row>] Inspect CPID"
        elif tab == 6:
            extra_h = "  [m] MRC Calculator  [n] Load 7d Net MRC"
        else:
            extra_h = "  [i <height>] Inspect SB"
        print(
            f"\n{GRAY}Commands: [1-7] Tabs{extra_h}  [w] Window ({lb} SBs)  [p] CPID  [r] Refresh  [Enter] Back{RESET}"
        )
        try:
            cmd = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            return ""
        notice = ""
        if not cmd or cmd.lower() == "q":
            return ""
        low = cmd.lower()
        if low in ("1", "2", "3", "4", "5", "6", "7"):
            tab = int(low)
            if tab == 5:
                _load_beacons(force=False)
            elif tab == 6:
                _load_protocol(force=False)
        elif low == "s" and tab == 3:
            proj_sort_idx = (proj_sort_idx + 1) % len(block_explorer.PROJECT_SORT_KEYS)
            sk, _sl = block_explorer.PROJECT_SORT_KEYS[proj_sort_idx]
            proj_sort_asc = sk in ("name", "status")
        elif low == "a" and tab == 3:
            proj_sort_asc = not proj_sort_asc
        elif low == "f" and tab == 5:
            bcn_filter_idx = (bcn_filter_idx + 1) % len(bcn_filters)
        elif (low == "/" or low.startswith("/")) and tab == 5:
            arg = cmd[1:].strip()
            if arg == "":
                try:
                    arg = input("Filter CPID or GRC address (blank to clear): ").strip()
                except (EOFError, KeyboardInterrupt):
                    continue
            bcn_search = arg
        elif low == "n" and tab == 6 and proto_data:
            from core import node_ops as _nops
            _clear_screen()
            print(f"{GRAY}Querying bounded 7-day network MRC stats...{RESET}")
            info7, lh7, err7 = _nops.fetch_recent_mrc_stats(node_cfg, cpid="*", lookback_days=7, timeout=20.0)
            if err7:
                notice = f"7d MRC stats failed: {err7}"
            else:
                proto_data["network_mrc"] = info7
                proto_data["network_mrc_low_height"] = lh7
        elif low == "v":
            tab = 2
            hist_chart_mode = not hist_chart_mode
        elif low == "m":
            if tab == 4:
                lb_show_all = not lb_show_all
            elif tab == 6:
                prompt_mrc_claim(node_cfg, summary=summary)
            else:
                tab = 2
                hist_chart_mode = True
                sb_metric_idx = (sb_metric_idx + 1) % len(sb_metrics)
        elif low == "w":
            lb_idx = (lb_idx + 1) % len(block_explorer.SB_LOOKBACK_CHOICES)
            _reload()
        elif low == "r":
            if tab == 5:
                _load_beacons(force=True)
            elif tab == 6:
                _load_protocol(force=True)
            else:
                _reload()
        elif low == "p":
            prompt_cpid_inspector(node_cfg, initial_cpid=(cpid if block_explorer._HEX32_RE.match(cpid) else ""), is_testnet=is_testnet, summary=summary)
        elif low.startswith("c ") and data:
            parts = cmd.split()
            rows = data.get("history") or []
            if len(parts) >= 3 and parts[1].isdigit() and parts[2].isdigit():
                ia, ib = int(parts[1]) - 1, int(parts[2]) - 1
                if 0 <= ia < len(rows) and 0 <= ib < len(rows) and ia != ib:
                    d = block_explorer.compare_superblock_rows(rows[ia], rows[ib])
                    bits = [f"Diff #{d['prev_height']:,} -> #{d['latest_height']:,}:"]
                    if d.get("interval_hours") is not None:
                        bits.append(f"Δt {d['interval_hours']:.1f}h ({d['interval_blocks']:,} blks)")
                    if d.get("beacons_delta") is not None:
                        bits.append(f"Beacons {d['beacons_delta']:+d}")
                    if d.get("cpids_delta") is not None:
                        bits.append(f"CPIDs {d['cpids_delta']:+d}")
                    if d.get("projects_delta") is not None:
                        bits.append(f"Projs {d['projects_delta']:+d}")
                    if d.get("user_mag_delta") is not None:
                        bits.append(f"Your Mag {d['user_mag_delta']:+.2f}")
                    custom_diff_line = "  •  ".join(bits)
                    tab = 2
                else:
                    notice = "Provide two distinct row numbers from the History table (e.g. c 1 8)."
            else:
                notice = "Usage: c <rowA> <rowB> (e.g. c 1 8)"
        elif low == "i" or low.startswith("i "):
            arg = cmd[2:].strip() if low.startswith("i ") else ""
            if tab == 3 and data:
                s_key, _s_lbl = block_explorer.PROJECT_SORT_KEYS[proj_sort_idx]
                projs = block_explorer.sort_projects(data.get("projects") or [], s_key, ascending=proj_sort_asc)
                idx = (int(arg) - 1) if arg.isdigit() else 0
                if 0 <= idx < len(projs):
                    prompt_project_inspector(
                        node_cfg,
                        project_row=projs[idx],
                        magnitude_unit=float(data.get("magnitude_unit") or 0.25),
                        is_testnet=is_testnet,
                    )
                else:
                    notice = f"Enter a project row number 1..{len(projs)}."
                continue
            if tab == 4 and data:
                top = (data.get("leaderboard") or {}).get("top_cpids") or []
                if block_explorer._HEX32_RE.match(arg):
                    prompt_cpid_inspector(node_cfg, initial_cpid=arg, is_testnet=is_testnet, summary=summary)
                else:
                    idx = (int(arg) - 1) if arg.isdigit() else 0
                    if 0 <= idx < len(top):
                        prompt_cpid_inspector(node_cfg, initial_cpid=top[idx]["cpid"], is_testnet=is_testnet, summary=summary)
                    else:
                        notice = f"Enter a rank 1..{len(top)} or a 32-char CPID."
                continue
            if tab == 5 and bcn_data:
                fk, _flbl = bcn_filters[bcn_filter_idx]
                q_s = bcn_search.strip().lower()
                matched = [
                    b for b in (bcn_data.get("beacons") or [])
                    if not (fk == "active" and not b["is_active"])
                    and not (fk == "pending" and not b["is_pending"])
                    and not (fk == "expiring" and not b["expiring_soon"])
                    and (not q_s or q_s in b["cpid"].lower() or q_s in b["address"].lower())
                ]
                idx = (int(arg) - 1) if arg.isdigit() else 0
                if 0 <= idx < len(matched):
                    prompt_cpid_inspector(node_cfg, initial_cpid=matched[idx]["cpid"], is_testnet=is_testnet, summary=summary)
                else:
                    notice = f"Enter a beacon row 1..{min(24, len(matched))}."
                continue

            target_h = None
            rows = (data or {}).get("history") or []
            if not arg:
                target_h = (data or {}).get("current_height")
            elif arg.isdigit():
                num = int(arg)
                if 1 <= num <= len(rows):
                    target_h = rows[num - 1]["height"]
                else:
                    target_h = num
            else:
                target_h = arg
            if target_h:
                prompt_block_explorer(node_cfg, initial_query=str(target_h), is_testnet=is_testnet, summary=summary)
            else:
                notice = "No superblock height to inspect."
        else:
            notice = "Use 1-7, w (window), i <row|rank|height>, s/a (sort), f / (beacons), m (MRC/metric), p (CPID), r (refresh), or Enter."

