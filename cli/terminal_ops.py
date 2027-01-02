"""Interactive cooked-mode TUI operations dialogs (MRC, Side-Staking, Polls, Peers, RPC Console, Daemon Info, Conf Editor, Charts)."""

import getpass
import json

from cli.terminal_theme import BOLD, BRIGHT_CYAN, BRIGHT_GREEN, BRIGHT_RED, BRIGHT_YELLOW, GRAY, RESET
from core import config_manager, gridcoin_rpc


def _clear_screen():
    print("\033[2J\033[H", end="", flush=True)


def prompt_poll_vote(node_cfg, poll, summary):
    """Display live poll results (`getpollresults`), quorum progress & allow casting a vote (`votebyid`)."""
    from core import poll_utils

    _clear_screen()
    print(f"{BOLD}{BRIGHT_CYAN}POLL RESULTS & VOTING{RESET}\n")
    print(f"{BOLD}{poll.get('title', '(untitled)')}{RESET}")
    if poll.get("question"):
        print(f"Question : {poll['question']}")
    cd_s, cd_det, cd_sev = poll_utils.format_poll_countdown(
        poll.get("expiration_ts", 0.0), expired=bool(poll.get("expired"))
    )
    cd_col = BRIGHT_RED if cd_sev == "err" else (BRIGHT_YELLOW if cd_sev == "warn" else GRAY)
    print(
        f"{GRAY}Type: {poll.get('poll_type', '-')} | Mode: {poll.get('response_type', '-')} | {RESET}"
        f"{cd_col}{cd_det}{RESET} {GRAY}({poll.get('expiration', '-')}){RESET}\n"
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
        validated = res.get("poll_results_validated")
        avw_s = f" | AVW: {float(avw):.1f}%" if avw is not None else ""
        v_info = poll_utils.detect_poll_voted(node_cfg, poll.get("id"), results=res)
        v_badge = f"  {BRIGHT_GREEN}[✓ Already Voted]{RESET}" if v_info["voted"] else ""
        print(
            f"Status: {'Finished' if expired else BRIGHT_GREEN + 'Active' + RESET} | "
            f"Votes: {res.get('votes', 0)}{avw_s} | Leading: {res.get('top_choice') or '-'}{v_badge}"
        )
        q_info = poll_utils.assess_poll_quorum(poll.get("poll_type", ""), avw, validated=validated, expired=expired)
        q_fill = int(round(float(q_info["progress_fraction"]) * 20))
        q_bar = "█" * q_fill + "░" * (20 - q_fill)
        qc = BRIGHT_GREEN if q_info["severity"] == "ok" else (BRIGHT_RED if q_info["severity"] == "err" else (BRIGHT_YELLOW if q_info["severity"] == "warn" else GRAY))
        print(f"Quorum: {qc}[{q_bar}] {q_info['status_label']}{RESET}\n")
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
                f"Research: {BRIGHT_YELLOW}+{earn['total_por_grc']:,.2f}{RESET})  |  "
                f"Stakes: {earn['total_stakes']}  |  Avg/d: +{earn['avg_per_day']:,.2f}"
            )
            if proj.get("is_cruncher"):
                lt_s = f"  |  Lifetime Research: {proj['lifetime_research_paid']:,.1f} {unit}" if proj.get("lifetime_research_paid", 0) > 0 else ""
                print(
                    f"Est. Research: {BRIGHT_YELLOW}+{proj['expected_daily_grc']:,.2f} {unit}/d{RESET} "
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
                    f"Est. Research: {BRIGHT_GREEN}+{pd['total_daily_grc']:,.2f} {unit}/d{RESET} (+{pd['total_monthly_grc']:,.1f}/mo)\n"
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
