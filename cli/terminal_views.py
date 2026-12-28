"""Responsive TUI dashboard renderer for Gridcoin Monitor (MIN_BOX_WIDTH = 76)."""

from cli.terminal_box import (
    MIN_BOX_WIDTH,
    box_bottom,
    box_row,
    box_sep,
    box_top,
    pad_ansi,
    truncate_ansi,
)
from cli.terminal_theme import BOLD, DIM, RESET, get_ansi_palette
from core import gridcoin_rpc, ssh_remote
from core.version import APP_VERSION

TABS = [
    ("blocks", "1: Blocks"),
    ("transactions", "2: Transactions"),
    ("peers", "3: Peers"),
]


def _transport_tag(node_cfg):
    host = (node_cfg.get("host") or "127.0.0.1").strip()
    port = node_cfg.get("rpc_port", 15715)
    if ssh_remote.is_local_host(host):
        return f"Local :{port}"
    if node_cfg.get("ssh_jump"):
        return f"SSH Jump->{host}:{port}"
    return f"SSH Tunnel->{host}:{port}"


def _render_wallet_section(node_cfg, snap, err_msg, auth_required, inner, pal):
    lines = []
    bc = pal["border"]
    tr = _transport_tag(node_cfg)
    if err_msg or not snap:
        lines.append(f"{BOLD}{pal['accent']}WALLET & NODE{RESET}  {pal['muted']}[{tr}]{RESET}  {pal['err']}OFFLINE{RESET}")
        lines.append(f"{pal['err']}{err_msg or 'Unable to connect to gridcoinresearchd'}{RESET}")
        if auth_required:
            lines.append(f"{pal['warn']}Press [u] to enter SSH passphrase/password in memory (or check ssh-agent).{RESET}")
        return lines

    s = snap["summary"]
    stk_c = pal["ok"] if s.get("staking") else pal["warn"]
    stk_t = "STAKING" if s.get("staking") else (s.get("staking_reason") or "IDLE")[:24]
    lk_st = s.get("lock_state", "locked")
    lk_c = pal["ok"] if lk_st in ("staking", "unlocked") else pal["warn"]
    subver = s.get("subversion") or "gridcoinresearchd"

    lines.append(
        f"{BOLD}{pal['accent']}WALLET & NODE{RESET}  {pal['muted']}[{tr} • {subver}]{RESET}  "
        f"{BOLD}{stk_c}● {stk_t}{RESET}  {lk_c}Lock:{s.get('lock_label', '-')}{RESET}"
    )

    unconf_tot = float(s.get("unconfirmed", 0.0)) + float(s.get("immature", 0.0))
    row1 = (
        f"{BOLD}Total:{RESET} {pal['text']}{gridcoin_rpc.fmt_grc(s.get('total', 0.0), 4)} GRC{RESET}  "
        f"{pal['muted']}Avail:{RESET} {gridcoin_rpc.fmt_grc(s.get('balance', 0.0), 2)}  "
        f"{pal['muted']}Stake:{RESET} {gridcoin_rpc.fmt_grc(s.get('stake', 0.0), 2)}  "
        f"{pal['muted']}Unconf:{RESET} {gridcoin_rpc.fmt_grc(unconf_tot, 2)}  "
        f"{pal['muted']}Pending POR:{RESET} {gridcoin_rpc.fmt_grc(s.get('pending_reward', 0.0), 2)}"
    )
    lines.append(row1)

    exp = s.get("expected_time")
    exp_s = gridcoin_rpc.fmt_duration(exp) if exp and float(exp) > 0 else "N/A"
    cpid = s.get("cpid") or "INVESTOR"
    cpid_s = cpid if len(cpid) <= 14 else (cpid[:8] + "…" + cpid[-4:])
    b_st = s.get("beacon_status") or "None"
    row2 = (
        f"{pal['muted']}Block:{RESET} {pal['accent']}{s.get('blocks', 0):,}{RESET}  "
        f"{pal['muted']}Peers:{RESET} {s.get('connections', 0)}  "
        f"{pal['muted']}Diff:{RESET} {float(s.get('difficulty') or 0.0):.4f}  "
        f"{pal['muted']}Est:{RESET} {exp_s}  "
        f"{pal['muted']}CPID:{RESET} {cpid_s}  "
        f"{pal['muted']}Mag:{RESET} {float(s.get('magnitude') or 0.0):.1f}  "
        f"{pal['muted']}Beacon:{RESET} {b_st}"
    )
    lines.append(row2)

    if s.get("syncing") or s.get("sync_pct", 100.0) < 99.95:
        pct = float(s.get("sync_pct") or 0.0)
        bar_w = max(12, min(30, inner - 42))
        filled = int(round(bar_w * pct / 100.0))
        bar = "█" * filled + "░" * (bar_w - filled)
        lines.append(
            f"{pal['warn']}Syncing {pct:.2f}% [{bar}] {s.get('blocks', 0):,}/{s.get('headers', 0):,}{RESET}"
        )
    if s.get("warnings"):
        lines.append(f"{pal['warn']}Notice: {s['warnings']}{RESET}")
    return lines


def _render_blocks_table(blocks, sel_idx, max_rows, inner, pal):
    show_hash = inner >= 96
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

    hdr = "  " + " ".join(pad_ansi(f"{pal['muted']}{t}{RESET}", w, al) for t, w, al in cols)
    out = [hdr]
    if not blocks:
        out.append(f"  {pal['muted']}No blocks loaded yet.{RESET}")
        return out

    sel = max(0, min(sel_idx, len(blocks) - 1))
    start = max(0, sel - max_rows + 1) if sel >= max_rows else 0
    window = blocks[start:start + max_rows]

    for i, b in enumerate(window):
        real_i = start + i
        is_sel = real_i == sel
        ptr = f"{pal['accent']}▸{RESET} " if is_sel else "  "
        btype = b.get("type") or "PoS"
        tc = pal["accent"] if b.get("is_superblock") else (pal["ok"] if btype == "PoS+POR" else pal["muted"])
        mint = float(b.get("mint") or 0.0)
        vals = [
            f"{pal['accent']}{b.get('height', 0):,}{RESET}",
            f"{pal['muted']}{gridcoin_rpc.fmt_age(b.get('time'))}{RESET}",
            f"{tc}{btype}{RESET}",
            str(b.get("tx_count", 0)),
            f"{float(b.get('difficulty') or 0.0):.3f}",
            f"{pal['ok']}{mint:,.2f}{RESET}" if mint > 0 else f"{pal['muted']}-{RESET}",
        ]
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
        out.append(line)
    return out


def _render_txs_table(txs, sel_idx, max_rows, inner, pal):
    cols = [
        ("TIME", 19, "left"),
        ("TYPE", 9, "left"),
        ("AMOUNT", 13, "right"),
        ("CONF", 6, "right"),
    ]
    fixed = sum(w for _, w, _ in cols) + 2 + len(cols)
    rem = max(16, inner - fixed)
    cols.append(("ADDRESS / LABEL", rem, "left"))

    hdr = "  " + " ".join(pad_ansi(f"{pal['muted']}{t}{RESET}", w, al) for t, w, al in cols)
    out = [hdr]
    if not txs:
        out.append(f"  {pal['muted']}No recent transactions.{RESET}")
        return out

    sel = max(0, min(sel_idx, len(txs) - 1))
    start = max(0, sel - max_rows + 1) if sel >= max_rows else 0
    for i, tx in enumerate(txs[start:start + max_rows]):
        real_i = start + i
        is_sel = real_i == sel
        ptr = f"{pal['accent']}▸{RESET} " if is_sel else "  "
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
        out.append(line)
    return out


def _render_peers_table(peers, sel_idx, max_rows, inner, pal):
    cols = [
        ("ADDRESS", 22, "left"),
        ("DIR", 3, "left"),
        ("PING", 8, "right"),
        ("SYNCED", 9, "right"),
    ]
    fixed = sum(w for _, w, _ in cols) + 2 + len(cols)
    rem = max(16, inner - fixed)
    cols.append(("CLIENT / SUBVERSION", rem, "left"))

    hdr = "  " + " ".join(pad_ansi(f"{pal['muted']}{t}{RESET}", w, al) for t, w, al in cols)
    out = [hdr]
    if not peers:
        out.append(f"  {pal['muted']}No connected peers.{RESET}")
        return out

    sel = max(0, min(sel_idx, len(peers) - 1))
    start = max(0, sel - max_rows + 1) if sel >= max_rows else 0
    for i, p in enumerate(peers[start:start + max_rows]):
        real_i = start + i
        is_sel = real_i == sel
        ptr = f"{pal['accent']}▸{RESET} " if is_sel else "  "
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
        out.append(line)
    return out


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
    status_toast="",
    term_width=100,
    term_height=32,
):
    """Render full TUI frame as a single string cleanly bounded to (term_width, term_height)."""
    w = max(MIN_BOX_WIDTH, int(term_width))
    h = max(20, int(term_height))
    inner = w - 4
    pal = get_ansi_palette(cfg)
    bc = pal["border"]

    nodes = cfg.get("nodes") or [{"name": "Localhost", "host": "127.0.0.1"}]
    n_idx = max(0, min(node_idx, len(nodes) - 1))
    node = nodes[n_idx]

    lines = [box_top(w, bc)]

    # Header bar
    left_hdr = f"{BOLD}{pal['accent']}⚡ GRIDCOIN MONITOR{RESET} {pal['muted']}v{APP_VERSION}{RESET}"
    if status_toast:
        left_hdr += f"  {pal['ok']}[{status_toast}]{RESET}"
    node_badge = f"{BOLD}{node.get('name', 'Node')}{RESET} {pal['muted']}[{n_idx + 1}/{len(nodes)}]{RESET}"
    gap = max(1, inner - len(gridcoin_rpc.redact_secrets("")) - (len(f"⚡ GRIDCOIN MONITOR v{APP_VERSION}") + (len(status_toast) + 4 if status_toast else 0)) - len(f"{node.get('name', 'Node')} [{n_idx + 1}/{len(nodes)}]"))
    header_line = left_hdr + (" " * max(1, gap)) + node_badge
    lines.append(box_row(header_line, w, bc))

    # Compact shortcuts sub-line (never wraps on 76+ cols)
    hints = f"{pal['muted']}[1-3]Tabs [↑↓]Sel [Enter]Inspect [←→]Node [l]LogFlt [/]Search [s]Prefs [t]Theme [r]Ref [?]Help [q]Quit{RESET}"
    lines.append(box_row(hints, w, bc))
    lines.append(box_sep(w, bc))

    # Top: Wallet & Node summary
    wallet_lines = _render_wallet_section(node, snap, err_msg, auth_required, inner, pal)
    for wl in wallet_lines:
        lines.append(box_row(wl, w, bc))
    lines.append(box_sep(w, bc))

    # Tab bar
    tab_parts = []
    for t_i, (_tkey, tlabel) in enumerate(TABS):
        if t_i == active_tab_idx:
            tab_parts.append(f"{BOLD}{pal['accent']}[{tlabel}]{RESET}")
        else:
            tab_parts.append(f"{pal['muted']} {tlabel} {RESET}")
    lines.append(box_row("  ".join(tab_parts), w, bc))

    # Calculate vertical budget for center table vs bottom debug.log
    cfg_log_lines = max(0, int(cfg.get("log_lines", 8)))
    show_log = cfg_log_lines > 0
    log_rows = min(cfg_log_lines, max(3, h // 3)) if show_log else 0
    log_overhead = (2 + log_rows) if show_log else 0  # sep + log hdr + rows
    used_rows = len(lines) + 1 + log_overhead  # +1 for bottom border
    table_max_rows = max(4, h - used_rows - 1)  # -1 for table header row

    tab_key = TABS[active_tab_idx][0]
    if tab_key == "blocks":
        t_lines = _render_blocks_table((snap or {}).get("blocks", []), sel_idx, table_max_rows, inner, pal)
    elif tab_key == "transactions":
        t_lines = _render_txs_table((snap or {}).get("transactions", []), sel_idx, table_max_rows, inner, pal)
    else:
        t_lines = _render_peers_table((snap or {}).get("peers", []), sel_idx, table_max_rows, inner, pal)

    for tl in t_lines[:table_max_rows + 1]:
        lines.append(box_row(tl, w, bc))

    # Pad remaining table lines so bottom debug.log stays anchored smoothly
    pad_needed = (table_max_rows + 1) - len(t_lines[:table_max_rows + 1])
    for _ in range(max(0, pad_needed)):
        lines.append(box_row("", w, bc))

    # Bottom: debug.log panel
    if show_log:
        lines.append(box_sep(w, bc))
        all_logs = (snap or {}).get("log_entries", [])
        shown_logs = gridcoin_rpc.filter_log_entries(all_logs, log_filter, log_query)
        flt_lbl = gridcoin_rpc.LOG_FILTER_LABELS.get(log_filter, "All")
        q_lbl = f"  search='{log_query}'" if log_query else ""
        log_err = (snap or {}).get("log_error", "")
        meta = f"({log_err})" if (log_err and not all_logs) else f"{len(shown_logs)}/{len(all_logs)} • {flt_lbl}{q_lbl}"
        lines.append(box_row(f"{BOLD}{pal['accent']}DEBUG.LOG{RESET}  {pal['muted']}{meta}{RESET}", w, bc))

        tail = shown_logs[-log_rows:]
        if not tail:
            lines.append(box_row(f"{pal['muted']}{log_err or 'No debug.log entries.'}{RESET}", w, bc))
            for _ in range(max(0, log_rows - 1)):
                lines.append(box_row("", w, bc))
        else:
            for e in tail:
                sev = e.get("severity", "info")
                sc = {"error": pal["err"], "warn": pal["warn"], "ok": pal["ok"]}.get(sev, pal["text"])
                tag = {"error": "[ERR]", "warn": "[WRN]", "ok": "[OK ]"}.get(sev, "[INF]")
                ts = e.get("time") or ""
                ts_short = ts[11:19] if len(ts) >= 19 else ts
                row_txt = f"{pal['muted']}{ts_short}{RESET} {sc}{tag} {e.get('body', '')}{RESET}"
                lines.append(box_row(truncate_ansi(row_txt, inner), w, bc))
            for _ in range(max(0, log_rows - len(tail))):
                lines.append(box_row("", w, bc))

    lines.append(box_bottom(w, bc))
    return "\n".join(lines)
