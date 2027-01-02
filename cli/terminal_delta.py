"""Compact Terminal TUI renderer for Superblock Delta ("What Changed Since Yesterday?").

Designed for 76–120 column terminals (`MIN_BOX_WIDTH = 76`) and embedded as
Tab 8 (`[8: Δ Delta]` / shortcut `d`) inside `prompt_superblock_analysis`.
"""

import textwrap

from cli.terminal_theme import (
    BOLD,
    BRIGHT_CYAN,
    BRIGHT_GREEN,
    BRIGHT_RED,
    BRIGHT_YELLOW,
    GRAY,
    RESET,
)
from core import superblock_delta


def _fmt_signed(val, is_float=False, suffix=""):
    if val is None:
        return f"{GRAY}-{RESET}"
    if is_float:
        if val > 0.005:
            return f"{BRIGHT_GREEN}+{val:,.2f}{suffix}{RESET}"
        if val < -0.005:
            return f"{BRIGHT_RED}{val:,.2f}{suffix}{RESET}"
        return f"{GRAY}0.00{suffix}{RESET}"
    iv = int(val)
    if iv > 0:
        return f"{BRIGHT_GREEN}+{iv:,}{suffix}{RESET}"
    if iv < 0:
        return f"{BRIGHT_RED}{iv:,}{suffix}{RESET}"
    return f"{GRAY}0{suffix}{RESET}"


def _fmt_comp(pct, width=9):
    """Format `RAC / 1 Mag` competition Δ% (negative = easier to earn = green)."""
    if pct is None:
        return f"{GRAY}{'-':>{width}}{RESET}"
    raw = f"{pct:+.1f}%"
    if pct < -0.05:
        return f"{BRIGHT_GREEN}{raw:>{width}}{RESET}"
    if pct > 5.0:
        return f"{BRIGHT_RED}{raw:>{width}}{RESET}"
    if pct > 0.05:
        return f"{BRIGHT_YELLOW}{raw:>{width}}{RESET}"
    return f"{GRAY}{raw:>{width}}{RESET}"


def render_superblock_delta(delta_data, unit="GRC", sort_key="comp_abs", max_width=78):
    """Build printable ANSI lines for the Superblock Delta view (pure function)."""
    if not isinstance(delta_data, dict) or not delta_data.get("available"):
        return [f"{BRIGHT_RED}Superblock delta unavailable (need at least 2 superblocks).{RESET}"]

    lines = []
    lat = delta_data["latest"]
    prv = delta_data["prev"]
    user = delta_data.get("user") or {}
    iv_s = f"{delta_data['interval_hours']:.1f}h" if delta_data.get("interval_hours") is not None else "-"
    blk_s = f"{delta_data['interval_blocks']:,} blks" if delta_data.get("interval_blocks") is not None else ""
    sort_lbl = next((lbl for k, lbl in superblock_delta.DELTA_SORT_KEYS if k == sort_key), sort_key)

    lines.append(
        f"{BOLD}SUPERBLOCK DELTA:{RESET} {BRIGHT_CYAN}#{prv['height']:,} -> #{lat['height']:,}{RESET}  "
        f"{GRAY}({iv_s}, {blk_s}){RESET}"
    )
    lines.append(
        f"  {GRAY}Active Projs:{RESET} {prv['active_projects']}->{lat['active_projects']} "
        f"({_fmt_signed(delta_data.get('active_projects_delta'))})  "
        f"{GRAY}Pool:{RESET} {lat['project_mag_pool']:,.0f} ({delta_data.get('pool_delta_pct', 0.0):+.1f}%)  "
        f"{GRAY}Beacons:{RESET} {_fmt_signed(delta_data.get('beacons_delta'))}  "
        f"{GRAY}CPIDs:{RESET} {_fmt_signed(delta_data.get('cpids_delta'))}"
    )

    # 1. Status Transitions
    st_changes = delta_data.get("status_changes") or []
    lines.append("")
    lines.append(f"{BOLD}WHITELIST / GREYLIST TRANSITIONS ({len(st_changes)}){RESET}")
    if not st_changes:
        lines.append(f"  {BRIGHT_GREEN}No whitelist/greylist transitions between these two superblocks.{RESET}")
    else:
        for sc in st_changes[:8]:
            col = BRIGHT_GREEN if sc["severity"] == "ok" else (BRIGHT_RED if sc["severity"] == "err" else BRIGHT_YELLOW)
            det = f"  {GRAY}({sc['detail']}){RESET}" if sc.get("detail") else ""
            lines.append(f"  • {BRIGHT_CYAN}{sc['display_name'][:22]:<22}{RESET} {col}{sc['label']}{RESET}{det}")

    # 2. User CPID Daily Impact
    lines.append("")
    lines.append(f"{BOLD}WHY DID MY MAGNITUDE CHANGE?{RESET}")
    expl = str(user.get("explanation") or "-")
    for wln in textwrap.wrap(expl, width=max(60, min(96, int(max_width) - 2))):
        lines.append(f"  {wln}")

    u_projs = user.get("projects") or []
    if u_projs:
        lines.append(
            f"  {GRAY}{'PROJECT':<21} {'YOUR MAG':>8} {unit + '/D':>8} {'COMP Δ%':>9} {'EST ΔMAG':>9}{RESET}"
        )
        for p in u_projs[:8]:
            c_str = _fmt_comp(p.get("pct_rac_per_1_mag"), width=9)
            em_val = p.get("est_comp_mag_delta")
            if em_val is None:
                em_str = f"{GRAY}{'-':>9}{RESET}"
            else:
                ec = BRIGHT_GREEN if em_val > 0.005 else (BRIGHT_RED if em_val < -0.005 else GRAY)
                em_str = f"{ec}{em_val:+9.2f}{RESET}"
            lines.append(
                f"  {BRIGHT_CYAN}{p['display_name'][:21]:<21}{RESET} {p['user_mag']:>8.2f} "
                f"{p['user_grc_day']:>8.2f} {c_str} {em_str}"
            )

    # 3. Project Competition Shifts
    lines.append("")
    p_rows = superblock_delta.sort_project_deltas(
        delta_data.get("project_deltas") or [], sort_key, ascending=(sort_key == "name")
    )
    lines.append(
        f"{BOLD}PROJECT COMPETITION SHIFTS{RESET}  "
        f"{GRAY}(Sort: {sort_lbl}  •  negative Δ% = easier to earn){RESET}"
    )
    if not delta_data.get("has_contracts") or not p_rows:
        lines.append(f"  {GRAY}Contract project breakdown unavailable for these superblocks.{RESET}")
    else:
        lines.append(
            f"{GRAY}{'ROW':>3} {'PROJECT':<20} {'STATUS':<11} {'RAC Δ%':>8} {'RAC/1MAG':>11} {'COMP Δ%':>9}{RESET}"
        )
        for idx, p in enumerate(p_rows[:22], 1):
            is_u = float(p.get("user_mag") or 0.0) > 0
            nm = (("*" if is_u else "") + p["display_name"])[:20]
            nc = BRIGHT_CYAN if is_u else RESET
            if p["status_changed"]:
                st = f"{p['status_prev'][:4]}->{p['status_now'][:5]}"
                sc = BRIGHT_GREEN if p["status_now"] == "Active" else BRIGHT_YELLOW
            else:
                st = p["status_now"][:11]
                sc = BRIGHT_GREEN if st == "Active" else BRIGHT_YELLOW
            rp = p.get("pct_total_rac")
            rp_s = f"{rp:+7.1f}%" if rp is not None else f"{'-':>8}"
            r1m = p.get("rac_per_1_mag_now") or 0.0
            r1m_s = f"{r1m:>11,.0f}" if r1m > 0 else f"{'-':>11}"
            lines.append(
                f"{GRAY}{idx:>3}{RESET} {nc}{nm:<20}{RESET} {sc}{st:<11}{RESET} "
                f"{rp_s:>8} {r1m_s} {_fmt_comp(p.get('pct_rac_per_1_mag'), width=9)}"
            )
        if len(p_rows) > 22:
            lines.append(f"{GRAY}... ({len(p_rows) - 22} more projects){RESET}")

    # 4. Top Network CPID Movers (compact)
    gainers = (delta_data.get("top_gainers") or [])[:4]
    losers = (delta_data.get("top_losers") or [])[:4]
    if gainers or losers:
        lines.append("")
        lines.append(f"{BOLD}TOP CPID MOVERS (Δ MAG){RESET}")
        if gainers:
            g_bits = [
                f"{'*' if m.get('is_user') else ''}{m['cpid'][:8]}.. {BRIGHT_GREEN}{m['delta_mag']:+.1f}{RESET}"
                for m in gainers
            ]
            lines.append(f"  {GRAY}Gainers:{RESET} " + "  |  ".join(g_bits))
        if losers:
            l_bits = [
                f"{'*' if m.get('is_user') else ''}{m['cpid'][:8]}.. {BRIGHT_RED}{m['delta_mag']:+.1f}{RESET}"
                for m in losers
            ]
            lines.append(f"  {GRAY}Losers: {RESET} " + "  |  ".join(l_bits))

    return lines
