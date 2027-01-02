"""Interactive cooked-mode TUI on-chain explorer dialogs (Block/Tx, CPID, BOINC Project & Superblock Analysis)."""

import json

from cli.terminal_ops import prompt_mrc_claim
from cli.terminal_theme import BOLD, BRIGHT_CYAN, BRIGHT_GREEN, BRIGHT_RED, BRIGHT_YELLOW, GRAY, RESET
from core import gridcoin_rpc


def _clear_screen():
    print("\033[2J\033[H", end="", flush=True)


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
    tab = 1  # 1=Overview, 2=History, 3=Projects, 4=Leaderboard, 5=Beacons, 6=Protocol, 7=Raw JSON, 8=Δ Delta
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
    delta_data = None
    delta_sort_idx = 0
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

    def _load_delta(force=False):
        nonlocal delta_data, notice
        if not force and delta_data is not None:
            return
        from core import superblock_delta

        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}SUPERBLOCK DAILY DELTA (WHAT CHANGED SINCE YESTERDAY?){RESET}\n")
        print(f"{GRAY}Loading latest two superblock contracts (`superblocks 2 true`)...{RESET}")
        res, err = superblock_delta.fetch_superblock_delta(node_cfg, cpid=cpid, lookback=2, timeout=18.0)
        if err or not res:
            notice = err or "Superblock delta unavailable."
        else:
            delta_data = res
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
            for i, nm in (
                (1, "Overview"),
                (2, "History"),
                (3, "Projects"),
                (4, "Leaderboard"),
                (5, "Beacons"),
                (6, "Protocol"),
                (7, "JSON"),
                (8, "Δ Delta"),
            )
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
                print(f"  {GRAY}Tip: press [8] or [d] for full per-project Δ Daily Delta (competition & greylist shifts).{RESET}")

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

        elif tab == 8:
            if delta_data is None:
                _load_delta(force=False)
            if not delta_data:
                print(f"{GRAY}Superblock delta unavailable.{RESET}")
            else:
                from cli import terminal_delta
                from cli.terminal_box import get_terminal_size
                from core import superblock_delta

                d_key = superblock_delta.DELTA_SORT_KEYS[delta_sort_idx][0]
                tw, _th = get_terminal_size()
                for ln in terminal_delta.render_superblock_delta(delta_data, unit=unit, sort_key=d_key, max_width=max(76, tw)):
                    print(ln)
                print(f"\n{GRAY}Tip: type `s` to cycle sort order, `i <row>` to inspect project, `r` to reload.{RESET}")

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
        elif tab == 8:
            extra_h = "  [s] Sort  [i <row>] Inspect Project"
        else:
            extra_h = "  [d] Δ Delta  [i <height>] Inspect SB"
        print(
            f"\n{GRAY}Commands: [1-8] Tabs{extra_h}  [w] Window ({lb} SBs)  [p] CPID  [r] Refresh  [Enter] Back{RESET}"
        )
        try:
            cmd = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            return ""
        notice = ""
        if not cmd or cmd.lower() == "q":
            return ""
        low = cmd.lower()
        if low in ("1", "2", "3", "4", "5", "6", "7", "8"):
            tab = int(low)
            if tab == 5:
                _load_beacons(force=False)
            elif tab == 6:
                _load_protocol(force=False)
            elif tab == 8:
                _load_delta(force=False)
        elif low == "d":
            tab = 8
            _load_delta(force=False)
        elif low == "s" and tab == 3:
            proj_sort_idx = (proj_sort_idx + 1) % len(block_explorer.PROJECT_SORT_KEYS)
            sk, _sl = block_explorer.PROJECT_SORT_KEYS[proj_sort_idx]
            proj_sort_asc = sk in ("name", "status")
        elif low == "s" and tab == 8:
            from core import superblock_delta

            delta_sort_idx = (delta_sort_idx + 1) % len(superblock_delta.DELTA_SORT_KEYS)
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
            elif tab == 8:
                _load_delta(force=True)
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

            if tab == 8 and delta_data:
                from core import superblock_delta

                d_key = superblock_delta.DELTA_SORT_KEYS[delta_sort_idx][0]
                p_rows = superblock_delta.sort_project_deltas(
                    delta_data.get("project_deltas") or [], d_key, ascending=(d_key == "name")
                )
                idx = (int(arg) - 1) if arg.isdigit() else 0
                if 0 <= idx < len(p_rows):
                    prompt_project_inspector(
                        node_cfg,
                        project_name=p_rows[idx]["name"],
                        magnitude_unit=float(delta_data.get("magnitude_unit") or 0.25),
                        is_testnet=is_testnet,
                    )
                else:
                    notice = f"Enter a project row number 1..{min(22, len(p_rows))}."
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
            notice = "Use 1-8, d (Δ Delta), w (window), i <row|rank|height>, s/a (sort), f / (beacons), m (MRC/metric), p (CPID), r (refresh), or Enter."
