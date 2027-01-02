"""Compact Terminal TUI On-Chain Contract Activity Feed & Supply Telemetry."""

import json

from cli.terminal_theme import (
    BOLD,
    BRIGHT_CYAN,
    BRIGHT_GREEN,
    BRIGHT_RED,
    BRIGHT_YELLOW,
    GRAY,
    RESET,
)
from core import chain_feed


def _clear_screen():
    print("\033[2J\033[H", end="", flush=True)


def _ascii_bar(pct, width=18, color=BRIGHT_CYAN):
    filled = int(round((max(0.0, min(100.0, float(pct or 0.0))) / 100.0) * width))
    return f"{color}{'█' * filled}{RESET}{GRAY}{'░' * (width - filled)}{RESET}"


def _fmt_supply(val, unit="GRC"):
    v = float(val or 0.0)
    if v >= 1_000_000_000:
        return f"{v / 1_000_000_000.0:.2f}B {unit}"
    if v >= 1_000_000:
        return f"{v / 1_000_000.0:.2f}M {unit}"
    if v >= 1_000:
        return f"{v / 1_000.0:.1f}k {unit}"
    return f"{v:,.2f} {unit}"


def render_chain_feed(data, tab=1, filter_cat="all", unit="GRC", max_width=78):
    """Build printable ANSI lines for Contract Feed & Supply Telemetry (pure function)."""
    if not isinstance(data, dict):
        return [f"{BRIGHT_RED}Chain activity & supply telemetry unavailable.{RESET}"]

    lines = []
    s = data.get("supply") or {}
    cnts = data.get("counts_by_type") or {}
    sp = s.get("avg_spacing_sec")
    sp_s = f"{sp:.1f}s (target 90s)" if sp is not None else "N/A"
    inf_s = f"{s['annual_inflation_pct']:.2f}%/yr" if s.get("annual_inflation_pct") is not None else "-"

    lines.append(
        f"  {GRAY}Supply:{RESET} {BRIGHT_CYAN}{_fmt_supply(s.get('moneysupply'), unit)}{RESET} ({inf_s})  "
        f"{GRAY}24h Mint:{RESET} {BRIGHT_GREEN}+{_fmt_supply(s.get('total_mint_24h'), unit)}{RESET} "
        f"({s.get('pos_share_pct', 0.0):.0f}% PoS / {s.get('research_share_pct', 0.0):.0f}% Res)"
    )
    lines.append(
        f"  {GRAY}Spacing:{RESET} {sp_s}  "
        f"{GRAY}Events:{RESET} {int(cnts.get('all') or 0)} "
        f"(MRC:{int(cnts.get('mrc') or 0)} Bcn:{int(cnts.get('beacon') or 0)} "
        f"Gov:{int(cnts.get('governance') or 0)} Proto:{int(cnts.get('protocol') or 0)})"
    )

    if tab == 1:
        events = data.get("events") or []
        matched = [ev for ev in events if filter_cat == "all" or ev["category"] == filter_cat]
        flbl = next((lbl for k, lbl in chain_feed.FEED_CATEGORIES if k == filter_cat), filter_cat)
        lines.append("")
        lines.append(
            f"{BOLD}ON-CHAIN CONTRACT FEED{RESET}  "
            f"{GRAY}(Filter: {flbl} • {len(matched)} events in {int(data.get('blocks_scanned') or 0)} blks){RESET}"
        )
        if not matched:
            lines.append(f"  {GRAY}No matching contract events in window — press [w] to scan 200 or 400 blocks.{RESET}")
        else:
            lines.append(f"{GRAY}{'ROW':>3} {'HEIGHT':>9} {'TIME (UTC)':<16} {'TYPE':<10} {'SUMMARY'}{RESET}")
            col_map = {
                "mrc": BRIGHT_GREEN,
                "beacon": BRIGHT_CYAN,
                "governance": BRIGHT_YELLOW,
                "protocol": BRIGHT_YELLOW,
                "superblock": BRIGHT_CYAN,
            }
            sum_w = max(24, int(max_width) - 44)
            for idx, ev in enumerate(matched[:22], 1):
                tc = col_map.get(ev["category"], GRAY)
                t_short = (ev.get("time_str") or "-")[5:21] if len(ev.get("time_str") or "") >= 19 else (ev.get("time_str") or "-")
                lines.append(
                    f"{GRAY}{idx:>3}{RESET} {ev['height']:>9,} {GRAY}{t_short[:16]:<16}{RESET} "
                    f"{tc}{ev['type_label'][:10]:<10}{RESET} {ev['summary'][:sum_w]}"
                )
            if len(matched) > 22:
                lines.append(f"{GRAY}... ({len(matched) - 22} older events omitted){RESET}")
            lines.append(f"\n{GRAY}Tip: type `i <row>` to inspect Tx/Block, `f` to cycle category filter.{RESET}")

    elif tab == 2:
        lines.append("")
        lines.append(
            f"{BOLD}24H EMISSION SPLIT (getblockstats — {int(s.get('blocks_sample') or 0)} blks / "
            f"{float(s.get('time_span_hours') or 0.0):.1f}h){RESET}"
        )
        lines.append(
            f"  {'Research (BOINC)':<17} {_ascii_bar(s.get('research_share_pct', 0), 18, BRIGHT_GREEN)} "
            f"{float(s.get('research_share_pct') or 0):5.1f}%  {float(s.get('research_24h') or 0):>10,.1f} {unit}/d"
        )
        lines.append(
            f"  {'PoS (CBR)':<17} {_ascii_bar(s.get('pos_share_pct', 0), 18, BRIGHT_CYAN)} "
            f"{float(s.get('pos_share_pct') or 0):5.1f}%  {float(s.get('pos_cbr_24h') or 0):>10,.1f} {unit}/d"
        )

        lines.append("")
        lines.append(f"{BOLD}SUPPLY & CHAIN TELEMETRY{RESET}")
        lines.append(f"  {GRAY}{'Money Supply:':<22}{RESET} {BRIGHT_CYAN}{float(s.get('moneysupply') or 0):,.2f} {unit}{RESET}  (Annualized: {inf_s})")
        lines.append(f"  {GRAY}{'24h Mint / Fees:':<22}{RESET} {BRIGHT_GREEN}+{float(s.get('total_mint_24h') or 0):,.2f}{RESET} / {float(s.get('fees_24h') or 0):,.4f} {unit}")
        lines.append(
            f"  {GRAY}{'Block Spacing:':<22}{RESET} {sp_s}  •  "
            f"{float(s.get('blocks_per_day') or 0):.0f} blks/day"
        )
        lines.append(
            f"  {GRAY}{'Block Composition:':<22}{RESET} {float(s.get('research_block_pct') or 0):.1f}% research  •  "
            f"{float(s.get('empty_block_pct') or 0):.1f}% empty  •  {float(s.get('avg_block_size_kb') or 0):.2f} KB avg"
        )
        lines.append(
            f"  {GRAY}{'PoS Difficulty:':<22}{RESET} min {float(s.get('min_pos_diff') or 0):.3f} / "
            f"avg {float(s.get('avg_pos_diff') or 0):.3f} / max {float(s.get('max_pos_diff') or 0):.3f}"
        )

        stakers = s.get("top_stakers") or []
        if stakers:
            lines.append("")
            lines.append(
                f"{BOLD}TOP STAKING CPIDS (24H){RESET}  "
                f"{GRAY}(Investor/Non-Cruncher: {float(s.get('noncruncher_pct') or 0):.1f}%){RESET}"
            )
            for st in stakers[:6]:
                cid = "Investor/Non-Cruncher" if st["is_noncruncher"] else (st["cpid"][:12] + ".." + st["cpid"][-4:])
                lines.append(
                    f"  {cid:<22} {_ascii_bar(st['pct'], 14, BRIGHT_CYAN)} {st['pct']:5.1f}%  {GRAY}(~{st['est_blocks']} blks){RESET}"
                )

    else:
        raw_lines = json.dumps(data.get("raw") or {}, indent=2, default=str).splitlines()
        lines.append("")
        lines.extend(raw_lines[:42])
        if len(raw_lines) > 42:
            lines.append(f"{GRAY}... ({len(raw_lines) - 42} more lines truncated){RESET}")

    return lines


def prompt_chain_feed(node_cfg, is_testnet=False, summary=None):
    """Interactive cooked-mode On-Chain Contract Activity Feed & Supply Telemetry."""
    from cli.terminal_box import get_terminal_size
    from cli.terminal_explorer import prompt_block_explorer

    win_idx = 0  # default 100 blocks
    tab = 1  # 1=Contract Feed, 2=Supply & 24h Emission, 3=JSON
    cat_idx = 0
    data = None
    notice = ""
    unit = "tGRC" if is_testnet else "GRC"
    net_tag = f" {BRIGHT_YELLOW}[TESTNET]{RESET}" if is_testnet else ""

    def _reload():
        nonlocal data, notice
        win = chain_feed.FEED_WINDOW_CHOICES[win_idx]
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}ON-CHAIN CONTRACT FEED & SUPPLY TELEMETRY{RESET}{net_tag}\n")
        print(f"{GRAY}Querying 24h block stats & scanning last {win} blocks for contracts...{RESET}")
        res, err = chain_feed.fetch_chain_feed(node_cfg, window=win, timeout=20.0)
        if err or not res:
            notice = err or "Failed to load chain feed."
            data = None
        else:
            data = res
            notice = ""

    _reload()
    while True:
        _clear_screen()
        win = chain_feed.FEED_WINDOW_CHOICES[win_idx]
        cat_key, cat_lbl = chain_feed.FEED_CATEGORIES[cat_idx]
        tabs_bar = "  ".join(
            f"{BOLD}{BRIGHT_CYAN}[{i}: {nm}]{RESET}" if i == tab else f"{GRAY}[{i}: {nm}]{RESET}"
            for i, nm in ((1, "Contract Feed"), (2, "Supply & 24h Emission"), (3, "Raw JSON"))
        )
        print(f"{BOLD}{BRIGHT_CYAN}CHAIN ACTIVITY & SUPPLY TELEMETRY{RESET}{net_tag}  {GRAY}(Window: {win} blocks){RESET}")
        print(f"{tabs_bar}\n")
        if notice:
            print(f"{BRIGHT_YELLOW}{notice}{RESET}\n")

        if not data:
            print(f"{BRIGHT_RED}No chain feed data available.{RESET}")
        else:
            tw, _th = get_terminal_size()
            for ln in render_chain_feed(data, tab=tab, filter_cat=cat_key, unit=unit, max_width=max(76, tw)):
                print(ln)

        extra = f"  [f] Filter ({cat_lbl})  [i <row>] Inspect" if tab == 1 else ""
        print(f"\n{GRAY}Commands: [1-3] Tabs{extra}  [w] Window ({win} blks)  [r] Refresh  [Enter] Back{RESET}")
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
        elif low == "f" and tab == 1:
            cat_idx = (cat_idx + 1) % len(chain_feed.FEED_CATEGORIES)
        elif low == "w":
            win_idx = (win_idx + 1) % len(chain_feed.FEED_WINDOW_CHOICES)
            _reload()
        elif low == "r":
            _reload()
        elif (low == "i" or low.startswith("i ")) and tab == 1 and data:
            arg = cmd[2:].strip() if low.startswith("i ") else ""
            matched = [ev for ev in (data.get("events") or []) if cat_key == "all" or ev["category"] == cat_key]
            idx = (int(arg) - 1) if arg.isdigit() else 0
            if 0 <= idx < len(matched):
                ev = matched[idx]
                target = ev["txid"] or ev["block_hash"] or str(ev["height"])
                prompt_block_explorer(node_cfg, initial_query=target, is_testnet=is_testnet, summary=summary)
            else:
                notice = f"Enter an event row number 1..{min(22, len(matched))}."
        else:
            notice = "Use 1-3 (tabs), f (filter), w (100/200/400 blks), i <row> (inspect), r (refresh), or Enter."
