"""Interactive cooked-mode TUI wallet dialogs (Unlock, Send, Receive/QR, UTXO/Coin Control, Beacon, Security)."""

import getpass
import json

from cli.terminal_theme import BOLD, BRIGHT_CYAN, BRIGHT_GREEN, BRIGHT_RED, BRIGHT_YELLOW, GRAY, RESET
from core import config_manager, gridcoin_rpc, wallet_actions


def _clear_screen():
    print("\033[2J\033[H", end="", flush=True)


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


def _show_staking_what_if_tui(node_cfg, summary=None, utxos=None, is_testnet=False):
    """Compact cooked-mode PoS Staking 'What-If' Planner for Terminal TUI."""
    from core import staking_calc

    unit = "tGRC" if is_testnet else "GRC"
    ctx, _ = staking_calc.fetch_staking_context(node_cfg, summary=summary)
    bal = ctx.get("wallet_grc") or float((summary or {}).get("total") or 10000.0)
    net_w = ctx.get("net_staking_grc") or 120_000_000.0
    cbr = ctx.get("block_reward_grc") or staking_calc.DEFAULT_BLOCK_REWARD_GRC
    slices = max(1, len(utxos or []))

    while True:
        _clear_screen()
        res = staking_calc.calculate_staking_what_if(bal, net_w, cbr, slices)
        print(f"{BOLD}{BRIGHT_CYAN}STAKING WHAT-IF & SPLIT PLANNER{' [TESTNET]' if is_testnet else ''}{RESET}\n")
        print(
            f"  Balance: {BOLD}{res['balance_grc']:,.2f} {unit}{RESET}  |  "
            f"Net Weight: {res['net_staking_grc']:,.0f} {unit}  |  "
            f"CBR: {res['block_reward_grc']:.4f} {unit} ({ctx.get('cbr_source', 'default')})"
        )
        print(
            f"  Expected Stake: {BOLD}{BRIGHT_GREEN}{res['eta_str']}{RESET}  |  "
            f"Freq: {res['stakes_per_month']:.2f}/mo ({res['stakes_per_year']:.1f}/yr)  |  "
            f"PoS APY: {BRIGHT_YELLOW}{res['pos_apy_pct']:.2f}%{RESET} (+{res['annual_pos_grc']:,.1f} {unit}/yr)"
        )
        print(
            f"  16h Cooldown: {res['cooldown_pct']:.1f}% per stake ({res['utxo_count']} × ~{res['avg_slice_grc']:,.0f} {unit})\n"
        )
        print(f"  {GRAY}{'TARGET CADENCE':<20} {'BALANCE NEEDED':>18}   STATUS{RESET}")
        print(f"  {GRAY}{'─' * 66}{RESET}")
        for r in res["cadence_rows"]:
            st = (
                f"{BRIGHT_GREEN}✓ Met{RESET}"
                if r["met"]
                else f"{GRAY}+{r['delta_grc']:,.0f} {unit} needed{RESET}"
            )
            print(f"  {r['label']:<20} {r['needed_grc']:>14,.0f} {unit:<3}   {st}")
        print(f"\n{GRAY}[b] Set Balance  |  [n] Set Slices  |  [l] Fill Live  |  [Enter] Return{RESET}")
        try:
            cmd = input("> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return
        if not cmd:
            return
        if cmd == "b":
            try:
                v = float(input(f"What-If Balance ({unit}): ").strip().replace(",", "."))
                if v >= 0:
                    bal = v
            except (ValueError, EOFError, KeyboardInterrupt):
                pass
        elif cmd == "n":
            try:
                v = int(input("UTXO slices (1-100): ").strip())
                if 1 <= v <= 100:
                    slices = v
            except (ValueError, EOFError, KeyboardInterrupt):
                pass
        elif cmd == "l":
            bal = ctx.get("wallet_grc") or bal
            slices = max(1, len(utxos or []))


def render_address_balance_map(data, unit="GRC", show_zero=False):
    """Build compact printable ANSI lines for Wallet Address Balance Map (pure function)."""
    if not isinstance(data, dict):
        return [f"{BRIGHT_RED}Address balance map unavailable.{RESET}"]
    lines = [
        f"  {GRAY}Total Balance:{RESET} {BRIGHT_CYAN}{float(data.get('total_grc') or 0):,.4f} {unit}{RESET}  |  "
        f"{GRAY}Funded:{RESET} {BRIGHT_GREEN}{int(data.get('funded_addresses') or 0)}{RESET}/{int(data.get('total_addresses') or 0)}  |  "
        f"{GRAY}Clusters:{RESET} {int(data.get('group_count') or 0)}  |  "
        f"{GRAY}UTXOs:{RESET} {int(data.get('total_utxos') or 0)}"
    ]
    rows = [r for r in (data.get("rows") or []) if show_zero or r["balance"] > 0 or r["utxo_count"] > 0]
    lines.append("")
    if not rows:
        lines.append(f"  {GRAY}No funded addresses found.{RESET}")
        return lines
    lines.append(f"{GRAY}{'GRP':>3} {'ADDRESS':<34} {'LABEL':<14} {'UTXO':>4} {'BALANCE':>12} {'%':>5}{RESET}")
    for r in rows[:24]:
        role = r["label"] or ("Change" if r["is_change"] else "-")
        if r["is_beacon"]:
            role = f"*{role}"
        bc = BRIGHT_GREEN if r["balance"] > 0 else GRAY
        ac = BRIGHT_CYAN if r["is_beacon"] else RESET
        lines.append(
            f"{GRAY}G{r['group_id']:<2}{RESET} {ac}{r['address'][:34]:<34}{RESET} "
            f"{GRAY}{role[:14]:<14}{RESET} {r['utxo_count']:>4} {bc}{r['balance']:>12,.2f}{RESET} "
            f"{GRAY}{r['share_pct']:>4.1f}%{RESET}"
        )
    if len(rows) > 24:
        lines.append(f"{GRAY}... ({len(rows) - 24} more addresses){RESET}")
    return lines


def _prompt_address_map(node_cfg, utxos, summary=None, cfg=None):
    """Interactive cooked-mode Wallet Address Balance Map (`listaddressgroupings`)."""
    from core import address_book, address_map

    is_test = bool((summary or {}).get("is_testnet")) or (node_cfg or {}).get("network") == "testnet"
    unit = "tGRC" if is_test else "GRC"
    show_zero = False
    ab_map = {c["address"]: c["label"] for c in address_book.list_contacts(cfg or {})}
    b_addr = str((summary or {}).get("beacon_address") or "")
    data, err = address_map.fetch_address_balance_map(node_cfg, utxos=utxos, address_book_map=ab_map, beacon_addr=b_addr)

    while True:
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}ADDRESS BALANCE MAP (listaddressgroupings) — {node_cfg.get('name', 'Node')}{RESET}\n")
        if err or not data:
            print(f"{BRIGHT_RED}{err or 'Could not load address groupings.'}{RESET}")
        else:
            for ln in render_address_balance_map(data, unit=unit, show_zero=show_zero):
                print(ln)
        z_lbl = "Hide 0-bal" if show_zero else "Show 0-bal"
        print(f"\n{GRAY}[z] {z_lbl}  |  [r] Reload  |  [Enter] Return{RESET}")
        try:
            cmd = input("> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return
        if not cmd:
            return
        if cmd == "z":
            show_zero = not show_zero
        elif cmd == "r":
            data, err = address_map.fetch_address_balance_map(node_cfg, utxos=None, address_book_map=ab_map, beacon_addr=b_addr)


def prompt_utxo_health(node_cfg, summary=None, cfg=None):
    """UTXO Health inspector + Consolidation + Safe Split + Staking What-If + Coin Control + Send Many."""
    from core import address_book, coin_control, staking_calc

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
        print(f"{GRAY}Buckets: {b_line}{RESET}")
        strat = staking_calc.recommend_utxo_strategy(utxos)
        print(f"{BRIGHT_YELLOW if 'Recommended' in strat['status'] else BRIGHT_GREEN}Advisor ({strat['status']}): {strat['advice']}{RESET}\n")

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

        print(f"\n{GRAY}[c] Consolidate  |  [p] Split UTXO  |  [w] Staking What-If  |  [a] Address Map  |  [s] Coin Control  |  [m] Send Many  |  [Enter] Return{RESET}")
        try:
            cmd = input("> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return ""
        if not cmd:
            return ""

        if cmd == "a":
            _prompt_address_map(node_cfg, utxos, summary=summary, cfg=cfg)
            continue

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

        elif cmd == "w":
            _show_staking_what_if_tui(node_cfg, summary=summary, utxos=utxos, is_testnet=is_test)

        elif cmd == "p":
            try:
                pick = input("Enter UTXO #(s) to split (e.g. 1): ").strip()
                if not pick:
                    continue
                chosen = [shown[i] for i in _parse_index_list(pick, len(shown)) if shown[i]["spendable"]]
                if not chosen:
                    continue
                n_raw = input(f"Split into how many equal slices (2-{coin_control.MAX_SPLIT_OUTPUTS})? ").strip()
                plan, perr = coin_control.plan_utxo_split(chosen, n_raw)
                if perr or not plan:
                    print(f"{BRIGHT_YELLOW}{perr}{RESET}")
                    input("Press Enter...")
                    continue
                ans = input(
                    f"Split {plan['input_total_grc']:,.6f} {unit} into {plan['num_slices']} × ~{plan['slice_grc']:,.4f} {unit} "
                    f"(fee {plan['fee_grc']:.4f}, {plan['cooldown_pct_per_stake']:.1f}% cooldown/stake)? Type YES: "
                ).strip()
            except (EOFError, KeyboardInterrupt):
                return ""
            if ans != "YES":
                continue
            ok, res = coin_control.split_utxo(node_cfg, chosen, plan["num_slices"])
            print(f"\n{BRIGHT_GREEN if ok else BRIGHT_RED}{'Split! TxID: ' + res if ok else res}{RESET}")
            try:
                input("Press Enter...")
            except (EOFError, KeyboardInterrupt):
                return f"Split into {plan['num_slices']} UTXOs" if ok else ""
            if ok:
                return f"Split into {plan['num_slices']} UTXOs"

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
