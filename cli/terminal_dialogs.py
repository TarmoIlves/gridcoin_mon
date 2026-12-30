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


def show_detail_inspector(title, item, cfg=None, is_testnet=False):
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
    if cfg is not None and tx_addr:
        existing = next((e for e in address_book.list_contacts(cfg) if e["address"] == tx_addr), None)
        act_lbl = "Edit contact in Address Book" if existing else "Save address to Address Book"
        try:
            cmd = input(f"\n{GRAY}[a] {act_lbl} ({tx_addr})  |  [Enter] Return: {RESET}").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return ""
        if cmd == "a":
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
            names = list(PRESET_THEMES.keys())
            cur = cfg.get("theme", {}).get("preset", "Xed Cobalt")
            nxt = names[(names.index(cur) + 1) % len(names)] if cur in names else names[0]
            cfg["theme"] = {"preset": nxt, **PRESET_THEMES[nxt]}
            changed = True
        elif low == "w":
            if _prompt_alert_settings(cfg):
                changed = True

    if changed:
        config_manager.save_config(cfg)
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
    """Inspect `getmrcinfo`, run optional dry-run, and submit confirmed `createmrcrequest`."""
    from core import node_ops

    is_test = bool((summary or {}).get("is_testnet")) or (node_cfg or {}).get("network") == "testnet"
    unit = "tGRC" if is_test else "GRC"
    _clear_screen()
    tag = f" {BRIGHT_YELLOW}[TESTNET]{RESET}" if is_test else ""
    print(f"{BOLD}{BRIGHT_CYAN}MANUAL REWARD CLAIM (MRC) — {node_cfg.get('name', 'Node')}{RESET}{tag}\n")
    info, err = node_ops.get_mrc_info(node_cfg)
    if err:
        print(f"{BRIGHT_YELLOW}getmrcinfo note: {err}{RESET}\n")
    else:
        pend = float((summary or {}).get("pending_reward") or 0.0)
        print(f"Wallet Pending Research : {pend:,.4f} {unit}")
        print(f"MRC Queue Requests      : {info.get('queue_count', 0)}")
        print(f"Calculated Min Fee      : {float(info.get('min_fee') or 0.0):,.4f} {unit}")
        if info.get("raw") is not None:
            print(f"\n{GRAY}{json.dumps(info['raw'], indent=2, default=str)[:900]}{RESET}\n")

    try:
        choice = input("[d] Dry-run estimate  |  [c] Submit MRC claim  |  [Enter] Return: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return ""
    if choice not in ("d", "c"):
        return ""

    try:
        fee_raw = input(f"Optional custom fee ({unit}, blank = auto minimum): ").strip()
    except (EOFError, KeyboardInterrupt):
        return ""
    fee = fee_raw if fee_raw else None

    if choice == "c":
        try:
            ans = input("Broadcast createmrcrequest to network now? [y/N]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return ""
        if ans not in ("y", "yes"):
            return ""

    ok, res = node_ops.create_mrc_request(node_cfg, fee=fee, dry_run=(choice == "d"))
    c = BRIGHT_GREEN if ok else BRIGHT_RED
    out_s = json.dumps(res, indent=2, default=str) if isinstance(res, (dict, list)) else str(res)
    print(f"\n{c}{out_s}{RESET}")
    try:
        input("\nPress Enter to return...")
    except (EOFError, KeyboardInterrupt):
        pass
    return "MRC request submitted" if (ok and choice == "c") else ""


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

