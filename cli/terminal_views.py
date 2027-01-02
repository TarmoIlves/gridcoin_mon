"""Responsive TUI dashboard renderer for Gridcoin Monitor (matching boinc-watch aesthetic, MIN_BOX_WIDTH = 76)."""

from cli.terminal_box import (
    MIN_BOX_WIDTH,
    box_bottom,
    box_row,
    box_sep,
    box_top,
    pad_ansi,
    truncate_ansi,
    visible_len,
)
from cli.terminal_theme import BOLD, CYAN, GRAY, GREEN, RED, RESET, WHITE, YELLOW, get_ansi_palette
from core import address_book, alerts, earnings, fleet_poller, gridcoin_rpc, ssh_remote
from core.version import APP_VERSION

TABS = [
    ("blocks", "1: Blocks"),
    ("transactions", "2: Txs"),
    ("peers", "3: Peers"),
    ("research", "4: Research"),
    ("polls", "5: Polls"),
    ("fleet", "6: Fleet"),
]


def _transport_tag(node_cfg):
    host = (node_cfg.get("host") or "127.0.0.1").strip()
    port = node_cfg.get("rpc_port", 15715)
    if ssh_remote.is_local_host(host):
        return f"Local :{port}"
    if node_cfg.get("ssh_jump"):
        return f"SSH Jump -> {host}:{port}"
    return f"SSH Tunnel -> {host}:{port}"


def _fmt_compact_grc(val):
    try:
        v = float(val or 0.0)
    except (TypeError, ValueError):
        return "0"
    if abs(v) >= 1_000_000:
        return f"{v / 1_000_000:.2f}M"
    if abs(v) >= 10_000:
        return f"{v / 1_000:.1f}k"
    return f"{v:,.2f}"


def _render_wallet_section(node_cfg, snap, err_msg, auth_required, inner, pal):
    """Render structured, column-aligned Wallet, Staking & Research rows matching boinc-watch."""
    sep = f" {GRAY}│{RESET} "
    tr = _transport_tag(node_cfg)
    if err_msg or not snap:
        l1 = (
            f"{BOLD}{pal['accent']}◈ NODE{RESET}     "
            f"{WHITE}Transport:{RESET} {CYAN}{tr}{RESET}{sep}{BOLD}{pal['err']}OFFLINE{RESET}"
        )
        l2 = f"  {pal['err']}{truncate_ansi(err_msg or 'Unable to connect to gridcoinresearchd', inner - 2)}{RESET}"
        out = [l1, l2]
        if auth_required:
            out.append(f"  {pal['warn']}Press [u] to enter SSH passphrase/password in memory (or verify ssh-agent).{RESET}")
        return out

    s = snap["summary"]
    col_tag = 11
    c1 = 22 if inner >= 100 else 21
    c2 = 20 if inner >= 100 else 17
    c3 = 18 if inner >= 100 else 16
    show_c4 = inner >= (col_tag + c1 + c2 + c3 + 9 + 20)
    show_c5 = inner >= (col_tag + c1 + c2 + c3 + 12 + 23 + 15)
    c4 = 23 if show_c5 else (max(20, inner - (col_tag + c1 + c2 + c3 + 9)) if show_c4 else 0)
    c5 = max(14, inner - (col_tag + c1 + c2 + c3 + c4 + 12)) if show_c5 else 0

    def _kv(label, lwidth, value):
        return f"{WHITE}{label:<{lwidth}}{RESET} {value}"

    def _row(tag_str, cols):
        parts = [pad_ansi(tag_str, col_tag)]
        if show_c5:
            widths = [c1, c2, c3, c4, c5]
        elif show_c4:
            widths = [c1, c2, c3, c4]
        else:
            widths = [c1, c2, max(16, inner - col_tag - c1 - c2 - 6)]
        for text, w in zip(cols, widths):
            parts.append(pad_ansi(text, w))
        return parts[0] + sep.join(parts[1:])

    # Row 1: WALLET (Balances)
    is_test = bool(s.get("is_testnet")) or (node_cfg or {}).get("network") == "testnet"
    unit = "tGRC" if is_test else "GRC"
    unconf_tot = float(s.get("unconfirmed", 0.0)) + float(s.get("immature", 0.0))
    pending = float(s.get("pending_reward", 0.0))
    pend_col = pal["ok"] if pending > 0 else GRAY
    w_cols = [
        _kv("TOTAL:", 6, f"{BOLD}{pal['text']}{gridcoin_rpc.fmt_grc(s.get('total', 0.0), 2)} {unit}{RESET}"),
        _kv("AVAIL:", 6, f"{CYAN}{gridcoin_rpc.fmt_grc(s.get('balance', 0.0), 2)}{RESET}"),
        _kv("STAKE:", 7, f"{YELLOW}{gridcoin_rpc.fmt_grc(s.get('stake', 0.0), 2)}{RESET}"),
    ]
    if show_c4:
        w_cols.append(_kv("PENDING:", 8, f"{BOLD}{pend_col}{gridcoin_rpc.fmt_grc(pending, 2)} {unit}{RESET}"))
    if show_c5:
        u_col = YELLOW if unconf_tot > 0 else GRAY
        w_cols.append(_kv("UNCONF:", 7, f"{u_col}{gridcoin_rpc.fmt_grc(unconf_tot, 2)}{RESET}"))

    # Row 2: STAKING & LOCK
    stk_ok = bool(s.get("staking"))
    stk_badge = (
        f"{BOLD}{pal['ok']}● ACTIVE{RESET}"
        if stk_ok
        else f"{BOLD}{pal['warn']}○ {truncate_ansi(s.get('staking_reason') or 'IDLE', 11)}{RESET}"
    )
    lk_st = s.get("lock_state", "locked")
    lk_col = pal["ok"] if lk_st in ("staking", "unlocked") else (pal["warn"] if lk_st == "locked" else pal["err"])
    lk_lbl = s.get("lock_label", "-")
    exp = s.get("expected_time")
    exp_s = gridcoin_rpc.fmt_duration(exp) if exp and float(exp) > 0 else "N/A"
    w_str = f"{_fmt_compact_grc(s.get('weight'))}/{_fmt_compact_grc(s.get('net_weight'))}"
    s_cols = [
        _kv("STATE:", 6, stk_badge),
        _kv("LOCK:", 6, f"{BOLD}{lk_col}{lk_lbl}{RESET}"),
        _kv("EST:", 7, f"{CYAN}{exp_s}{RESET}"),
    ]
    if show_c4:
        s_cols.append(_kv("WEIGHT:", 8, f"{GRAY}{w_str}{RESET}"))
    if show_c5:
        s_cols.append(_kv("DIFF:", 7, f"{CYAN}{float(s.get('difficulty') or 0.0):.2f}{RESET}"))

    # Row 3: RESEARCH & CHAIN
    cpid = s.get("cpid") or "INVESTOR"
    cpid_s = cpid if len(cpid) <= 13 else (cpid[:7] + "…" + cpid[-4:])
    mag = float(s.get("magnitude") or 0.0)
    b_st = s.get("beacon_status") or "None"
    b_col = pal["ok"] if b_st.lower() == "active" else (GRAY if b_st.lower() == "investor" else pal["warn"])
    p_cols = [
        _kv("BLOCK:", 6, f"{BOLD}{pal['accent']}{s.get('blocks', 0):,}{RESET}"),
        _kv("MAG:", 6, f"{BOLD}{pal['ok'] if mag > 0 else GRAY}{mag:.2f}{RESET}"),
        _kv("BEACON:", 7, f"{b_col}{b_st}{RESET}"),
    ]
    if show_c4:
        p_cols.append(_kv("CPID:", 8, f"{CYAN}{cpid_s}{RESET}"))
    if show_c5:
        p_cols.append(_kv("PEERS:", 7, f"{CYAN}{s.get('connections', 0)}{RESET}"))

    out = [
        _row(f"{BOLD}{pal['accent']}◈ WALLET{RESET}", w_cols),
        _row(f"{BOLD}{GREEN}◈ STAKING{RESET}", s_cols),
        _row(f"{BOLD}{CYAN}◈ RESEARCH{RESET}", p_cols),
    ]

    # Optional sync progress or daemon notice
    if s.get("syncing") or s.get("sync_pct", 100.0) < 99.95:
        pct = float(s.get("sync_pct") or 0.0)
        bar_w = max(14, min(32, inner - 44))
        filled = int(round(bar_w * pct / 100.0))
        bar = "█" * filled + "─" * (bar_w - filled)
        out.append(
            f"{BOLD}{YELLOW}◈ SYNC{RESET}     {GREEN}{bar}{RESET} {BOLD}{YELLOW}{pct:5.2f}%{RESET}  "
            f"{GRAY}({s.get('blocks', 0):,} / {s.get('headers', 0):,} blocks){RESET}"
        )
    if s.get("warnings"):
        out.append(f"{BOLD}{YELLOW}◈ NOTICE{RESET}   {YELLOW}{truncate_ansi(s['warnings'], inner - 12)}{RESET}")

    # Compact wallet action bar matching boinc-watch button style
    lk_btn = "U: Lock" if lk_st in ("staking", "unlocked") else "U: Unlock"
    act_bar = (
        f"{BOLD}{CYAN}[ {lk_btn} ]{RESET} "
        f"{BOLD}{CYAN}[ R: Receive ]{RESET} "
        f"{BOLD}{CYAN}[ S: Send ]{RESET} "
        f"{BOLD}{CYAN}[ B: Beacon ]{RESET} "
        f"{BOLD}{CYAN}[ K: Backup ]{RESET} "
        f"{BOLD}{CYAN}[ >: RPC ]{RESET} "
        f"{BOLD}{CYAN}[ i: Daemon ]{RESET} "
        f"{BOLD}{CYAN}[ G: Charts ]{RESET}"
    )
    out.append(truncate_ansi(act_bar, inner))
    return out


def _render_blocks_table(blocks, sel_idx, max_rows, inner, pal, is_testnet=False):
    show_txs_diff = True
    if is_testnet:
        # On testnet, BOTH ORG (claim.organization) and CLIENT (claim.client_version) are mandatory
        show_txs_diff = inner >= 94
        show_cpid = inner >= 112
        show_hash = inner >= 128
        cols = [
            ("HEIGHT", 9, "right"),
            ("AGE", 7, "left"),
            ("TYPE", 8 if show_txs_diff else 7, "left"),
        ]
        if show_txs_diff:
            cols.append(("TXS", 3, "right"))
            cols.append(("DIFF", 8, "right"))
        cols.append(("MINT", 8 if show_txs_diff else 7, "right"))

        fixed_pre = sum(w for _, w, _ in cols) + 2 + len(cols)
        if show_cpid and show_hash:
            avail_oc = max(28, inner - fixed_pre - 14 - 16 - 4)
            org_w = min(22, max(14, avail_oc // 2))
            cli_w = min(18, max(12, avail_oc - org_w))
            cols.append(("ORG", org_w, "left"))
            cols.append(("CLIENT", cli_w, "left"))
            cols.append(("CPID/MAG", 14, "left"))
            fixed_all = sum(w for _, w, _ in cols) + 2 + len(cols)
            cols.append(("HASH", max(12, inner - fixed_all), "left"))
        elif show_cpid:
            avail_oc = max(28, inner - fixed_pre - 14 - 3)
            org_w = min(24, max(14, avail_oc // 2))
            cli_w = min(18, max(12, avail_oc - org_w))
            cols.append(("ORG", org_w, "left"))
            cols.append(("CLIENT", cli_w, "left"))
            fixed_all = sum(w for _, w, _ in cols) + 2 + len(cols)
            cols.append(("CPID/MAG", max(12, inner - fixed_all), "left"))
        else:
            avail_oc = max(24, inner - fixed_pre - 1)
            org_w = max(12, avail_oc // 2)
            cli_w = max(12, avail_oc - org_w)
            cols.append(("ORG", org_w, "left"))
            cols.append(("CLIENT", cli_w, "left"))
    else:
        show_hash = inner >= 98
        show_cpid = inner >= 84
        cols = [
            ("HEIGHT", 10, "right"),
            ("AGE", 9, "left"),
            ("TYPE", 10, "left"),
            ("TXS", 4, "right"),
            ("DIFF", 9, "right"),
            ("MINT", 10, "right"),
        ]
        if show_cpid:
            cols.append(("CPID/MAG", 15, "left"))
        fixed = sum(w for _, w, _ in cols) + 2 + len(cols)
        if show_hash:
            cols.append(("HASH", max(14, inner - fixed), "left"))

    sub = truncate_ansi(
        f"  {BOLD}{CYAN}[h/#: Lookup Block]{RESET}  {BOLD}{CYAN}[Z: Superblock Analysis]{RESET}  "
        f"{GRAY}[Enter: Inspect]{RESET}",
        inner,
    )
    hdr = "  " + " ".join(pad_ansi(f"{BOLD}{pal['muted']}{t}{RESET}", w, al) for t, w, al in cols)
    out = [(sub, ""), (hdr, "")]
    if not blocks:
        out.append((f"  {pal['muted']}No blocks loaded yet.{RESET}", ""))
        return out

    data_budget = max(1, max_rows - 1)
    sel = max(0, min(sel_idx, len(blocks) - 1))
    start = max(0, sel - data_budget + 1) if sel >= data_budget else 0
    window = blocks[start:start + data_budget]

    for i, b in enumerate(window):
        real_i = start + i
        is_sel = real_i == sel
        ptr = f"{BOLD}{pal['accent']}▸{RESET} " if is_sel else "  "
        btype = b.get("type") or "PoS"
        tc = pal["accent"] if b.get("is_superblock") else (pal["ok"] if btype == "PoS+Res" else pal["muted"])
        mint = float(b.get("mint") or 0.0)
        vals = [
            f"{pal['accent']}{b.get('height', 0):,}{RESET}",
            f"{pal['muted']}{gridcoin_rpc.fmt_age(b.get('time'))}{RESET}",
            f"{tc}{btype}{RESET}",
        ]
        if show_txs_diff:
            vals.append(str(b.get("tx_count", 0)))
            vals.append(f"{float(b.get('difficulty') or 0.0):.3f}")
        vals.append(f"{pal['ok']}{mint:,.2f}{RESET}" if mint > 0 else f"{pal['muted']}-{RESET}")
        if is_testnet:
            org = b.get("organization") or "-"
            cver = b.get("client_version") or "-"
            vals.append(f"{CYAN}{org}{RESET}" if org != "-" else f"{pal['muted']}-{RESET}")
            vals.append(f"{GREEN}{cver}{RESET}" if cver != "-" else f"{pal['muted']}-{RESET}")
        if show_cpid:
            cp = b.get("cpid") or "-"
            mg = float(b.get("magnitude") or 0.0)
            cp_s = f"{cp[:8]}({mg:.0f})" if cp not in ("-", "Investor") and mg > 0 else cp
            vals.append(cp_s)
        if show_hash:
            vals.append(f"{pal['muted']}{b.get('hash_short') or '-'}{RESET}")

        line = ptr + " ".join(pad_ansi(v, w, al) for v, (_, w, al) in zip(vals, cols))
        if is_sel:
            line = f"{BOLD}{line}{RESET}"
        row_bg = pal["alt_bg"] if (i % 2 == 1) else ""
        out.append((line, row_bg))
    return out


def _render_txs_table(txs, sel_idx, max_rows, inner, pal, earnings_summary=None, is_testnet=False):
    unit = "tGRC" if is_testnet else "GRC"
    summary = earnings_summary if isinstance(earnings_summary, dict) and earnings_summary else earnings.summarize_transactions(txs)
    earn_txt = earnings.format_earnings_bar(summary, unit=unit, compact=(inner < 104))
    sub = truncate_ansi(
        f"  {BOLD}{CYAN}[e: Export]{RESET}  {pal['accent']}{earn_txt}{RESET}",
        inner,
    )

    cols = [
        ("TIME", 19, "left"),
        ("TYPE", 9, "left"),
        (f"AMT({unit})", 13, "right"),
        ("CONF", 6, "right"),
    ]
    fixed = sum(w for _, w, _ in cols) + 2 + len(cols)
    rem = max(16, inner - fixed)
    cols.append(("ADDRESS / LABEL", rem, "left"))

    hdr = "  " + " ".join(pad_ansi(f"{BOLD}{pal['muted']}{t}{RESET}", w, al) for t, w, al in cols)
    out = [(sub, ""), (hdr, "")]
    if not txs:
        out.append((f"  {pal['muted']}No recent transactions.{RESET}", ""))
        return out

    data_budget = max(1, max_rows - 1)
    sel = max(0, min(sel_idx, len(txs) - 1))
    start = max(0, sel - data_budget + 1) if sel >= data_budget else 0
    for i, tx in enumerate(txs[start:start + data_budget]):
        real_i = start + i
        is_sel = real_i == sel
        ptr = f"{BOLD}{pal['accent']}▸{RESET} " if is_sel else "  "
        kind = tx.get("type") or "Tx"
        amt = float(tx.get("amount") or 0.0)
        kc = pal["ok"] if kind in ("Staked", "Received") else (pal["warn"] if kind == "Immature" else pal["err"])
        ac = pal["ok"] if amt > 0 else (pal["err"] if amt < 0 else pal["muted"])
        sign = "+" if amt > 0 else ""
        addr = tx.get("label") or tx.get("address") or tx.get("txid_short") or "-"
        vals = [
            f"{pal['muted']}{gridcoin_rpc.fmt_timestamp(tx.get('time'))}{RESET}",
            f"{kc}{kind}{RESET}",
            f"{ac}{sign}{amt:,.4f}{RESET}",
            str(tx.get("confirmations", 0)),
            addr,
        ]
        line = ptr + " ".join(pad_ansi(v, w, al) for v, (_, w, al) in zip(vals, cols))
        if is_sel:
            line = f"{BOLD}{line}{RESET}"
        row_bg = pal["alt_bg"] if (i % 2 == 1) else ""
        out.append((line, row_bg))
    return out


def _render_peers_table(peers, sel_idx, max_rows, inner, pal):
    in_c = sum(1 for p in (peers or []) if p.get("inbound"))
    out_c = len(peers or []) - in_c
    sub = truncate_ansi(
        f"  {BOLD}{CYAN}[a: Add]{RESET} {BOLD}{CYAN}[x: Disc]{RESET} "
        f"{BOLD}{CYAN}[X: Ban]{RESET} {BOLD}{CYAN}[b: Banned]{RESET}  "
        f"{GRAY}({len(peers or [])} peers: {in_c} in / {out_c} out){RESET}",
        inner,
    )
    cols = [
        ("ADDRESS", 22, "left"),
        ("DIR", 3, "left"),
        ("PING", 8, "right"),
        ("SYNCED", 9, "right"),
    ]
    fixed = sum(w for _, w, _ in cols) + 2 + len(cols)
    rem = max(16, inner - fixed)
    cols.append(("CLIENT / SUBVERSION", rem, "left"))

    hdr = "  " + " ".join(pad_ansi(f"{BOLD}{pal['muted']}{t}{RESET}", w, al) for t, w, al in cols)
    out = [(sub, ""), (hdr, "")]
    if not peers:
        out.append((f"  {pal['muted']}No connected peers.{RESET}", ""))
        return out

    data_budget = max(1, max_rows - 1)
    sel = max(0, min(sel_idx, len(peers) - 1))
    start = max(0, sel - data_budget + 1) if sel >= data_budget else 0
    for i, p in enumerate(peers[start:start + data_budget]):
        real_i = start + i
        is_sel = real_i == sel
        ptr = f"{BOLD}{pal['accent']}▸{RESET} " if is_sel else "  "
        ping = p.get("ping_ms")
        if ping is None:
            ping_s = f"{pal['muted']}-{RESET}"
        else:
            pc = pal["ok"] if ping < 120 else (pal["warn"] if ping < 300 else pal["err"])
            ping_s = f"{pc}{ping:.0f}ms{RESET}"
        vals = [
            p.get("addr") or "-",
            f"{pal['accent']}{p.get('direction', 'Out')}{RESET}",
            ping_s,
            f"{p.get('synced_blocks', 0):,}",
            p.get("subver") or "-",
        ]
        line = ptr + " ".join(pad_ansi(v, w, al) for v, (_, w, al) in zip(vals, cols))
        if is_sel:
            line = f"{BOLD}{line}{RESET}"
        row_bg = pal["alt_bg"] if (i % 2 == 1) else ""
        out.append((line, row_bg))
    return out


def _render_research_table(research, sel_idx, max_rows, inner, pal):
    r = research if isinstance(research, dict) else {}
    sb = r.get("superblock") or {}
    ss_cnt = len(r.get("sidestakes") or [])
    ss_lbl = f"D: Side-Stakes({ss_cnt})" if ss_cnt else "D: Side-Stakes"
    sb_line = truncate_ansi(
        f"  {BOLD}{CYAN}[Z: Superblocks]{RESET} {BOLD}{CYAN}[M: MRC]{RESET} {BOLD}{CYAN}[{ss_lbl}]{RESET}  "
        f"{GRAY}SB:{RESET} {CYAN}#{sb.get('height', 0):,}{RESET} "
        f"{GRAY}({sb.get('age_str', 'N/A')}){RESET}  "
        f"{GRAY}Mag:{RESET} {BOLD}{pal['accent']}{float(r.get('total_magnitude') or 0.0):.2f}{RESET}",
        inner,
    )

    show_url = inner >= 104
    cols = [
        ("PROJECT", 20, "left"),
        ("STATUS", 15, "left"),
        ("YOUR RAC", 11, "right"),
        ("MAG", 8, "right"),
        ("SHARE", 7, "right"),
    ]
    fixed = sum(w for _, w, _ in cols) + 2 + len(cols)
    if show_url:
        cols.append(("URL", max(14, inner - fixed), "left"))

    hdr = "  " + " ".join(pad_ansi(f"{BOLD}{pal['muted']}{t}{RESET}", w, al) for t, w, al in cols)
    out = [(sb_line, ""), (hdr, "")]
    projs = r.get("projects") or []
    if not projs:
        out.append((f"  {pal['muted']}No research projects loaded yet.{RESET}", ""))
        return out

    data_budget = max(1, max_rows - 1)
    sel = max(0, min(sel_idx, len(projs) - 1))
    start = max(0, sel - data_budget + 1) if sel >= data_budget else 0
    for i, p in enumerate(projs[start:start + data_budget]):
        real_i = start + i
        is_sel = real_i == sel
        ptr = f"{BOLD}{pal['accent']}▸{RESET} " if is_sel else "  "
        st = p.get("status") or "Active"
        st_low = st.lower()
        sc = pal["warn"] if "grey" in st_low else (pal["err"] if "remov" in st_low else pal["ok"])
        rac = float(p.get("rac") or 0.0)
        mag = float(p.get("magnitude") or 0.0)
        share = float(p.get("share_pct") or 0.0)
        vals = [
            f"{pal['accent']}{p.get('display_name') or p.get('name') or '-'}{RESET}" if mag > 0 else (p.get("display_name") or p.get("name") or "-"),
            f"{sc}{st}{RESET}",
            f"{pal['ok']}{rac:,.1f}{RESET}" if rac > 0 else f"{pal['muted']}-{RESET}",
            f"{pal['accent']}{mag:.2f}{RESET}" if mag > 0 else f"{pal['muted']}-{RESET}",
            f"{pal['muted']}{share:.1f}%{RESET}" if share > 0 else f"{pal['muted']}-{RESET}",
        ]
        if show_url:
            vals.append(f"{pal['muted']}{p.get('url') or '-'}{RESET}")
        line = ptr + " ".join(pad_ansi(v, w, al) for v, (_, w, al) in zip(vals, cols))
        if is_sel:
            line = f"{BOLD}{line}{RESET}"
        out.append((line, pal["alt_bg"] if (i % 2 == 1) else ""))
    return out


def _render_polls_table(polls, sel_idx, max_rows, inner, pal, show_finished=False):
    mode_lbl = "Active + Finished" if show_finished else "Active Only"
    sub = truncate_ansi(
        f"  {BOLD}{CYAN}[ f: {mode_lbl} ]{RESET}  "
        f"{BOLD}{CYAN}[ V: Vote / Results ]{RESET}  "
        f"{BOLD}{CYAN}[ N: New Poll ]{RESET}  "
        f"{GRAY}({len(polls)} poll(s)){RESET}",
        inner,
    )
    cols = [
        ("RESULT", 18 if inner >= 92 else 14, "left"),
        ("VOTES", 5, "right"),
        ("TIME LEFT", 12, "left"),
    ]
    fixed = sum(w for _, w, _ in cols) + 2 + len(cols) + 1
    title_w = max(20, inner - fixed)
    all_cols = [("TITLE", title_w, "left")] + cols

    hdr = "  " + " ".join(pad_ansi(f"{BOLD}{pal['muted']}{t}{RESET}", w, al) for t, w, al in all_cols)
    out = [(sub, ""), (hdr, "")]
    if not polls:
        out.append((f"  {pal['muted']}No polls found (press [f] to toggle finished polls).{RESET}", ""))
        return out

    data_budget = max(1, max_rows - 1)
    sel = max(0, min(sel_idx, len(polls) - 1))
    start = max(0, sel - data_budget + 1) if sel >= data_budget else 0
    for i, p in enumerate(polls[start:start + data_budget]):
        real_i = start + i
        is_sel = real_i == sel
        ptr = f"{BOLD}{pal['accent']}▸{RESET} " if is_sel else "  "
        expired = bool(p.get("expired"))
        res_s = p.get("result_summary") or ("Finished" if expired else "Active")
        if p.get("voted"):
            res_s = f"✓ {res_s}"
        if expired:
            rc = pal["warn"] if p.get("validated") is False else (pal["ok"] if p.get("top_choice") else pal["muted"])
        else:
            rc = pal["ok"] if p.get("voted") else pal["accent"]
        tc = pal["muted"] if expired else pal["accent"]
        cd_s = p.get("countdown_short") or (p.get("expiration") or "-")[:10]
        cd_sev = p.get("countdown_severity") or "muted"
        cc = pal["err"] if cd_sev == "err" else (pal["warn"] if cd_sev == "warn" else pal["muted"])
        vals = [
            f"{tc}{p.get('title') or '-'}{RESET}",
            f"{rc}{res_s}{RESET}",
            str(p.get("votes", 0)),
            f"{cc}{cd_s[:12]}{RESET}",
        ]
        line = ptr + " ".join(pad_ansi(v, w, al) for v, (_, w, al) in zip(vals, all_cols))
        if is_sel:
            line = f"{BOLD}{line}{RESET}"
        out.append((line, pal["alt_bg"] if (i % 2 == 1) else ""))
    return out


def _render_fleet_table(fleet_data, sel_idx, max_rows, inner, pal, sort_key="config", sort_rev=False):
    """Render multi-node Fleet Overview with separate Mainnet (GRC) / Testnet (tGRC) summary."""
    rows = []
    agg = (fleet_data or {}).get("aggregate") or {}
    entries = fleet_poller.sort_fleet_entries(
        (fleet_data or {}).get("entries") or [], sort_key=sort_key, reverse=sort_rev
    )
    sort_lbl = dict(fleet_poller.FLEET_SORT_MODES).get(sort_key, "Order")
    arr = "▼" if sort_rev else "▲"

    # Fleet aggregate summary row
    sum_parts = [f"On:{agg.get('online_nodes', 0)}/{agg.get('total_nodes', 0)}", f"Stk:{agg.get('staking_nodes', 0)}"]
    if agg.get("mainnet_count", 0) > 0:
        sum_parts.append(f"Main:{_fmt_compact_grc(agg.get('mainnet_grc', 0.0))} GRC")
    if agg.get("testnet_count", 0) > 0:
        sum_parts.append(f"Test:{_fmt_compact_grc(agg.get('testnet_grc', 0.0))} tGRC")
    if agg.get("alert_nodes", 0) > 0:
        sum_parts.append(f"{pal['err']}Alrt:{agg.get('alert_nodes', 0)}{RESET}")
    sum_line = (
        f"{BOLD}{pal['accent']}{'  '.join(sum_parts)}{RESET}  "
        f"{GRAY}[o/O:{sort_lbl}{arr} Enter:Open]{RESET}"
    )
    rows.append((truncate_ansi(sum_line, inner), ""))

    show_mag = inner >= 86
    show_peers = inner >= 96
    w_net = 4
    w_st = 9
    w_blk = 9
    w_pr = 5 if show_peers else 0
    w_bal = 14
    w_mag = 6 if show_mag else 0
    w_al = 5
    fixed = 2 + w_net + w_st + w_blk + w_bal + w_al + (w_pr + 1 if show_peers else 0) + (w_mag + 1 if show_mag else 0) + 5
    w_name = max(12, inner - fixed)

    hdr_cols = [
        f"  {pad_ansi('NODE', w_name)}",
        pad_ansi("NET", w_net),
        pad_ansi("STATUS", w_st),
        pad_ansi("BLOCKS", w_blk, "right"),
    ]
    if show_peers:
        hdr_cols.append(pad_ansi("PEERS", w_pr, "right"))
    hdr_cols.append(pad_ansi("BALANCE", w_bal, "right"))
    if show_mag:
        hdr_cols.append(pad_ansi("MAG", w_mag, "right"))
    hdr_cols.append(pad_ansi("ALRT", w_al, "right"))
    rows.append((f"{GRAY}{' '.join(hdr_cols)}{RESET}", ""))

    if not entries:
        msg = "Polling configured nodes..." if fleet_data is None else "No nodes configured."
        rows.append((f"  {GRAY}{msg}{RESET}", ""))
        return rows

    data_rows = max(1, max_rows - 1)
    start = 0
    if sel_idx >= data_rows:
        start = min(sel_idx - data_rows + 1, max(0, len(entries) - data_rows))
    visible = entries[start:start + data_rows]

    for i, item in enumerate(visible):
        real_idx = start + i
        is_sel = real_idx == sel_idx
        mark = f"{BOLD}{pal['accent']}▸{RESET} " if is_sel else "  "
        online = bool(item.get("online"))
        is_test = bool(item.get("is_testnet"))
        unit = item.get("unit") or ("tGRC" if is_test else "GRC")

        nc = pal["accent"] if is_sel else (pal["text"] if online else pal["err"])
        net_s = f"{YELLOW}TEST{RESET}" if is_test else f"{GRAY}MAIN{RESET}"
        st_c = pal["ok"] if item.get("status_key") == "staking" else (pal["err"] if not online else pal["warn"])
        st_s = f"{st_c}{str(item.get('status_label', 'Offline'))[:w_st]}{RESET}"
        blk_s = f"{item.get('blocks', 0):,}" if online else "-"
        pr_s = str(item.get("connections", 0)) if online else "-"
        bal_s = f"{_fmt_compact_grc(item.get('total', 0.0))} {unit}" if online else "-"
        mag_s = f"{item.get('magnitude', 0.0):.1f}" if online else "-"
        al_c = pal["err"] if item.get("has_critical") else (pal["warn"] if item.get("has_warn") else pal["ok"])
        al_s = f"{al_c}{item.get('alert_badge', 'OK')}{RESET}"

        cols = [
            f"{mark}{nc}{pad_ansi(str(item.get('name', 'Node')), w_name)}{RESET}",
            pad_ansi(net_s, w_net),
            pad_ansi(st_s, w_st),
            pad_ansi(blk_s, w_blk, "right"),
        ]
        if show_peers:
            cols.append(pad_ansi(pr_s, w_pr, "right"))
        cols.append(pad_ansi(bal_s, w_bal, "right"))
        if show_mag:
            cols.append(pad_ansi(mag_s, w_mag, "right"))
        cols.append(pad_ansi(al_s, w_al, "right"))
        rbg = pal["alt_bg"] if (i % 2 == 1 and not is_sel) else ""
        rows.append((truncate_ansi(" ".join(cols), inner), rbg))
    return rows


def build_dashboard(
    cfg,
    node_idx,
    active_tab_idx,
    sel_idx,
    snap,
    err_msg="",
    auth_required=False,
    log_filter="all",
    log_query="",
    polls_show_finished=False,
    daemon_update_info=None,
    safety_alerts=None,
    fleet_data=None,
    fleet_sort_key="config",
    fleet_sort_rev=False,
    status_toast="",
    term_width=100,
    term_height=32,
):
    """Render full TUI frame bounded strictly to (term_width, term_height) in boinc-watch style."""
    w = max(MIN_BOX_WIDTH, int(term_width))
    h = max(20, int(term_height))
    inner = w - 4
    pal = get_ansi_palette(cfg)
    bc = pal["border"]
    bg = pal["bg"]

    nodes = cfg.get("nodes") or [{"name": "Localhost", "host": "127.0.0.1"}]
    n_idx = max(0, min(node_idx, len(nodes) - 1))
    node = nodes[n_idx]

    lines = [box_top(w, bc, bg)]

    # Header bar
    summary = (snap or {}).get("summary") or {}
    subver = summary.get("subversion") or ""
    up_s = summary.get("uptime_str") or ""
    is_test = bool(summary.get("is_testnet")) or node.get("network") == "testnet"
    test_tag = f" {BOLD}{YELLOW}[TESTNET]{RESET}" if is_test else ""
    if subver and up_s and inner >= 100:
        sub_txt = f"  {GRAY}({subver} • Up {up_s}){RESET}"
    elif subver:
        sub_txt = f"  {GRAY}({subver}){RESET}"
    else:
        sub_txt = ""
    left_hdr = f"{BOLD}{pal['accent']}⬢ GRIDCOIN MONITOR{RESET} {GRAY}v{APP_VERSION}{RESET}{test_tag}{sub_txt}"
    if status_toast:
        left_hdr += f"  {BOLD}{pal['ok']}[{status_toast}]{RESET}"
    node_badge = f"{BOLD}{WHITE}{node.get('name', 'Node')}{RESET} {GRAY}[{n_idx + 1}/{len(nodes)}]{RESET}"
    gap = max(1, inner - visible_len(left_hdr) - visible_len(node_badge))
    lines.append(box_row(truncate_ansi(left_hdr, max(20, inner - visible_len(node_badge) - 1)) + (" " * gap) + node_badge, w, bc, bg))

    # Compact shortcuts sub-line
    hints = f"{GRAY}[1-6]Tabs [↑↓]Sel [Enter]Info/Open [i]Daemon [G]Charts [>]RPC [←→]Node [s]Settings [t]Theme [?]Help [q]Quit{RESET}"
    lines.append(box_row(truncate_ansi(hints, inner), w, bc, bg))

    # Optional Daemon Update Notice line (Leisure / MANDATORY)
    if isinstance(daemon_update_info, dict) and daemon_update_info.get("update_available"):
        is_mand = daemon_update_info.get("status") == "mandatory_update"
        u_col = f"{BOLD}{pal['err']}" if is_mand else f"{BOLD}{pal['accent']}"
        u_pfx = "! " if is_mand else "^ "
        u_line = f"{u_col}{truncate_ansi(u_pfx + (daemon_update_info.get('summary_line') or '') + '  (press i)', inner)}{RESET}"
        lines.append(box_row(u_line, w, bc, bg))

    # Optional Wallet Safety & Operational Alert line
    vis_alerts = [a for a in (safety_alerts or []) if a.get("id") != "mandatory_upgrade"]
    al_banner = alerts.format_alert_banner(vis_alerts)
    if al_banner:
        a_col = (
            f"{BOLD}{pal['err']}" if al_banner["severity"] == "critical"
            else (f"{BOLD}{pal['warn']}" if al_banner["severity"] == "warn" else f"{BOLD}{pal['accent']}")
        )
        hint_sfx = "  [U:Lock]" if al_banner.get("action") == "lock_wallet" else ""
        a_txt = al_banner["text"].replace("⚠", "!").replace("ℹ", "i") + hint_sfx
        lines.append(box_row(f"{a_col}{truncate_ansi(a_txt, inner)}{RESET}", w, bc, bg))

    lines.append(box_sep(w, bc, bg))

    # Top: Structured Wallet / Staking / Research section
    wallet_lines = _render_wallet_section(node, snap, err_msg, auth_required, inner, pal)
    for wl in wallet_lines:
        lines.append(box_row(wl, w, bc, bg))
    lines.append(box_sep(w, bc, bg))

    # Tab bar
    tab_parts = []
    for t_i, (_tkey, tlabel) in enumerate(TABS):
        if t_i == active_tab_idx:
            tab_parts.append(f"{BOLD}{pal['accent']}[{tlabel}]{RESET}")
        else:
            tab_parts.append(f"{GRAY} {tlabel} {RESET}")
    lines.append(box_row("  ".join(tab_parts), w, bc, bg))

    # Strict vertical budget so total rendered lines NEVER exceed term_height
    cfg_log_lines = max(0, int(cfg.get("log_lines", 8)))
    avail_body = max(3, h - len(lines) - 1)  # -1 for bottom border
    tab_key = TABS[active_tab_idx][0]
    min_table_total = 4 if tab_key in ("fleet", "transactions", "research") else 3
    show_log = cfg_log_lines > 0 and avail_body >= (min_table_total + 3)
    if show_log:
        max_log_fit = max(1, avail_body - min_table_total - 2)
        log_rows = min(cfg_log_lines, max_log_fit, max(3, h // 3))
        log_overhead = 2 + log_rows
    else:
        log_rows = 0
        log_overhead = 0
    table_max_rows = max(1, avail_body - log_overhead - 1)
    if tab_key == "blocks":
        t_rows = _render_blocks_table(
            (snap or {}).get("blocks", []), sel_idx, table_max_rows, inner, pal, is_testnet=is_test
        )
    elif tab_key == "transactions":
        enriched_txs = address_book.enrich_transactions_with_labels(
            (snap or {}).get("transactions", []), cfg
        )
        t_rows = _render_txs_table(
            enriched_txs,
            sel_idx,
            table_max_rows,
            inner,
            pal,
            earnings_summary=(snap or {}).get("earnings"),
            is_testnet=is_test,
        )
    elif tab_key == "peers":
        t_rows = _render_peers_table((snap or {}).get("peers", []), sel_idx, table_max_rows, inner, pal)
    elif tab_key == "research":
        t_rows = _render_research_table((snap or {}).get("research", {}), sel_idx, table_max_rows, inner, pal)
    elif tab_key == "polls":
        t_rows = _render_polls_table(
            (snap or {}).get("polls", []), sel_idx, table_max_rows, inner, pal, show_finished=polls_show_finished
        )
    else:
        t_rows = _render_fleet_table(
            fleet_data, sel_idx, table_max_rows, inner, pal, sort_key=fleet_sort_key, sort_rev=fleet_sort_rev
        )

    shown_rows = t_rows[:table_max_rows + 1]
    for txt, rbg in shown_rows:
        lines.append(box_row(txt, w, bc, bg, row_bg=rbg))

    for _ in range(max(0, (table_max_rows + 1) - len(shown_rows))):
        lines.append(box_row("", w, bc, bg))

    # Bottom: debug.log panel matching boinc-watch EVENT LOG header
    if show_log:
        lines.append(box_sep(w, bc, bg))
        all_logs = (snap or {}).get("log_entries", [])
        shown_logs = gridcoin_rpc.filter_log_entries(all_logs, log_filter, log_query)
        flt_lbl = gridcoin_rpc.LOG_FILTER_LABELS.get(log_filter, "All")
        flt_col = CYAN if log_filter == "all" else (YELLOW if log_filter == "warn_err" else RED)
        s_col = YELLOW if log_query else CYAN
        s_btn = f'[ /: "{log_query[:10]}" ]' if log_query else "[ /: Search ]"
        log_err = (snap or {}).get("log_error", "")
        cnt = f"({log_err})" if (log_err and not all_logs) else f"({len(shown_logs)}/{len(all_logs)})"
        log_hdr = (
            f"{BOLD}{WHITE}DEBUG.LOG  {RESET}"
            f"{BOLD}{flt_col}[ l: {flt_lbl} ]{RESET}  "
            f"{BOLD}{s_col}{s_btn}{RESET}  "
            f"{GRAY}{cnt}{RESET}"
        )
        lines.append(box_row(log_hdr, w, bc, bg))

        tail = shown_logs[-log_rows:]
        if not tail:
            lines.append(box_row(f"{GRAY}{log_err or 'No debug.log entries.'}{RESET}", w, bc, bg))
            for _ in range(max(0, log_rows - 1)):
                lines.append(box_row("", w, bc, bg))
        else:
            for e in tail:
                sev = e.get("severity", "info")
                sc = {"error": pal["err"], "warn": pal["warn"], "ok": pal["ok"]}.get(sev, pal["text"])
                tag = {"error": "[ERR]", "warn": "[WRN]", "ok": "[OK ]"}.get(sev, "[INF]")
                ts = e.get("time") or ""
                ts_short = ts[11:19] if len(ts) >= 19 else ts
                row_txt = f"{GRAY}{ts_short}{RESET} {sc}{tag} {e.get('body', '')}{RESET}"
                lines.append(box_row(truncate_ansi(row_txt, inner), w, bc, bg))
            for _ in range(max(0, log_rows - len(tail))):
                lines.append(box_row("", w, bc, bg))

    lines.append(box_bottom(w, bc, bg))
    return "\n".join(lines)
