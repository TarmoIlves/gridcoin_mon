"""Compact Terminal TUI Network Client Version, Consensus & Orphan Monitor."""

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
from core import network_health


def _clear_screen():
    print("\033[2J\033[H", end="", flush=True)


def _ascii_bar(pct, width=18):
    filled = int(round((max(0.0, min(100.0, float(pct or 0.0))) / 100.0) * width))
    return f"{BRIGHT_CYAN}{'█' * filled}{RESET}{GRAY}{'░' * (width - filled)}{RESET}"


def render_network_health(data, tab=1, unit="GRC", max_width=78):
    """Build printable ANSI lines for the Network Health & Consensus Monitor (pure function)."""
    if not isinstance(data, dict):
        return [f"{BRIGHT_RED}Network health data unavailable.{RESET}"]

    lines = []
    sev = data.get("overall_severity", "muted")
    sc = BRIGHT_GREEN if sev == "ok" else (BRIGHT_RED if sev == "err" else (BRIGHT_YELLOW if sev == "warn" else GRAY))
    avg_s = f"{data['avg_block_sec']:.1f}s" if data.get("avg_block_sec") is not None else "-"

    lines.append(
        f"  {GRAY}Status:{RESET} {sc}{data.get('overall_status', '-')}{RESET}  "
        f"{GRAY}Tip:{RESET} #{int(data.get('tip_height') or 0):,}  "
        f"{GRAY}Spacing:{RESET} {avg_s}/blk  "
        f"{GRAY}Local:{RESET} {BRIGHT_CYAN}{data.get('local_version', '-')}{RESET}"
    )
    c_sev = data.get("consensus_severity", "muted")
    cc = BRIGHT_GREEN if c_sev == "ok" else (BRIGHT_RED if c_sev == "err" else (BRIGHT_YELLOW if c_sev == "warn" else GRAY))
    o_cnt = int(data.get("wallet_orphan_count") or 0)
    tot_st = o_cnt + int(data.get("wallet_confirmed_stakes") or 0)
    lines.append(
        f"  {GRAY}Peers:{RESET} {int(data.get('peers_total') or 0)} "
        f"({int(data.get('peers_outbound') or 0)} out/{int(data.get('peers_inbound') or 0)} in, "
        f"{int(data.get('peers_ahead') or 0)} ahead)  "
        f"{GRAY}Consensus:{RESET} {cc}{data.get('consensus_health', '-')}{RESET}  "
        f"{GRAY}Wallet Orphans:{RESET} {o_cnt}/{tot_st}"
    )

    if data.get("warnings"):
        lines.append(f"  {BRIGHT_RED}⚠ WARNING:{RESET} {BRIGHT_YELLOW}{str(data['warnings'])[:max_width - 14]}{RESET}")

    if tab == 1:
        lines.append("")
        lines.append(f"{BOLD}BLOCK VERSION SIGNALING (HARD-FORK READINESS){RESET}  {GRAY}{data.get('readiness_label', '')}{RESET}")
        for r in (data.get("block_versions") or [])[:6]:
            lines.append(f"  {r['label']:<16} {_ascii_bar(r['pct'], 18)}  {r['pct']:5.1f}%  {GRAY}({r['count']:,} blks){RESET}")

        lines.append("")
        src = data.get("staker_source", "versionreport")
        lines.append(
            f"{BOLD}STAKER CLIENT VERSIONS{RESET}  "
            f"{GRAY}({src}: {int(data.get('staker_sample_size') or 0):,} blks • * = local){RESET}"
        )
        for r in (data.get("staker_versions") or [])[:8]:
            nm = (("*" if r.get("is_local") else " ") + str(r["label"]))[:18]
            nc = BRIGHT_CYAN if r.get("is_local") else RESET
            lines.append(f" {nc}{nm:<18}{RESET} {_ascii_bar(r['pct'], 16)} {r['pct']:5.1f}% {GRAY}({r['count']:>4} blks){RESET}")

        lines.append("")
        lines.append(f"{BOLD}CONNECTED PEER VERSIONS{RESET}  {GRAY}(getpeerinfo subver){RESET}")
        pvers = data.get("peer_versions") or []
        if not pvers:
            lines.append(f"  {GRAY}No connected peers.{RESET}")
        for r in pvers[:8]:
            nm = (("*" if r.get("is_local") else " ") + str(r["label"]))[:18]
            nc = BRIGHT_CYAN if r.get("is_local") else RESET
            lines.append(f" {nc}{nm:<18}{RESET} {_ascii_bar(r['pct'], 16)} {r['pct']:5.1f}% {GRAY}({r['count']:>3} peers){RESET}")

    elif tab == 2:
        cp = data.get("checkpoint") or {}
        lines.append("")
        lines.append(f"{BOLD}HARDENED SYNC CHECKPOINT (getcheckpoint){RESET}")
        if not cp.get("available"):
            lines.append(f"  {GRAY}Checkpoint data unavailable.{RESET}")
        else:
            ab = f" (+{cp['blocks_above']:,} blks above)" if cp.get("blocks_above") is not None else ""
            lines.append(f"  {GRAY}Height:{RESET} {BRIGHT_GREEN}#{cp['height']:,}{RESET}{GRAY}{ab}  •  {cp.get('timestamp', '-')}{RESET}")
            lines.append(f"  {GRAY}Hash:  {RESET} {BRIGHT_CYAN}{cp.get('hash', '-')}{RESET}")

        pcons = data.get("peer_consensus") or []
        lines.append("")
        lines.append(f"{BOLD}PEER HEIGHT CONSENSUS (Tip #{int(data.get('tip_height') or 0):,}){RESET}")
        if not pcons:
            lines.append(f"  {GRAY}No connected peers.{RESET}")
        else:
            lines.append(f"{GRAY}{'PEER':<22} {'DIR':<3} {'CLIENT':<12} {'HEIGHT':>10} {'Δ TIP':>7} {'STATUS'}{RESET}")
            for p in pcons[:16]:
                pc = BRIGHT_GREEN if p["severity"] == "ok" else (BRIGHT_RED if p["severity"] == "err" else (BRIGHT_YELLOW if p["severity"] == "warn" else GRAY))
                dh = p.get("delta_blocks")
                dh_s = f"{dh:+,}" if dh is not None else "-"
                hs = f"{p['height']:,}" if p["height"] > 0 else "-"
                lines.append(
                    f"{p['addr'][:22]:<22} {GRAY}{p['direction']:<3}{RESET} {p['version'][:12]:<12} "
                    f"{hs:>10} {pc}{dh_s:>7} {p['status']}{RESET}"
                )
            if len(pcons) > 16:
                lines.append(f"{GRAY}... ({len(pcons) - 16} more peers){RESET}")

        orphs = data.get("wallet_orphan_stakes") or []
        lines.append("")
        lines.append(
            f"{BOLD}WALLET ORPHAN STAKES{RESET}  "
            f"{GRAY}({o_cnt} orphan / {tot_st} stakes, {float(data.get('wallet_orphan_rate_pct') or 0.0):.1f}% • last 100 txs){RESET}"
        )
        if not orphs:
            lines.append(f"  {BRIGHT_GREEN}No orphaned stakes in last 100 wallet transactions.{RESET}")
        else:
            for o in orphs[:6]:
                lines.append(
                    f"  {o['time_str']:<19}  {BRIGHT_YELLOW}{o['category']:<8}{RESET}  "
                    f"{o['amount']:>10,.4f} {unit}  {BRIGHT_RED}conf {o['confirmations']}{RESET}"
                )

    else:
        raw_lines = json.dumps(data.get("raw") or {}, indent=2, default=str).splitlines()
        lines.append("")
        lines.extend(raw_lines[:42])
        if len(raw_lines) > 42:
            lines.append(f"{GRAY}... ({len(raw_lines) - 42} more lines truncated){RESET}")

    return lines


def prompt_network_health(node_cfg, is_testnet=False, summary=None):
    """Interactive cooked-mode Network Health, Client Adoption & Consensus Monitor."""
    from cli.terminal_box import get_terminal_size
    from cli.terminal_explorer import prompt_block_explorer

    win_idx = 0  # default 100 blocks
    tab = 1  # 1=Adoption, 2=Consensus & Orphans, 3=JSON
    data = None
    notice = ""
    unit = "tGRC" if is_testnet else "GRC"
    net_tag = f" {BRIGHT_YELLOW}[TESTNET]{RESET}" if is_testnet else ""

    def _reload():
        nonlocal data, notice
        win = network_health.BLOCK_WINDOW_CHOICES[win_idx]
        _clear_screen()
        print(f"{BOLD}{BRIGHT_CYAN}NETWORK HEALTH, CLIENT ADOPTION & CONSENSUS{RESET}{net_tag}\n")
        print(f"{GRAY}Querying versionreport ({win} blks), peers, checkpoint & headers...{RESET}")
        res, err = network_health.fetch_network_health(node_cfg, window=win, timeout=18.0)
        if err or not res:
            notice = err or "Failed to load network health."
            data = None
        else:
            data = res
            notice = ""

    _reload()
    while True:
        _clear_screen()
        win = network_health.BLOCK_WINDOW_CHOICES[win_idx]
        tabs_bar = "  ".join(
            f"{BOLD}{BRIGHT_CYAN}[{i}: {nm}]{RESET}" if i == tab else f"{GRAY}[{i}: {nm}]{RESET}"
            for i, nm in ((1, "Adoption & Readiness"), (2, "Consensus & Orphans"), (3, "Raw JSON"))
        )
        print(f"{BOLD}{BRIGHT_CYAN}NETWORK HEALTH & CONSENSUS{RESET}{net_tag}  {GRAY}(Window: {win} blocks){RESET}")
        print(f"{tabs_bar}\n")
        if notice:
            print(f"{BRIGHT_YELLOW}{notice}{RESET}\n")

        if not data:
            print(f"{BRIGHT_RED}No network health data available.{RESET}")
        else:
            tw, _th = get_terminal_size()
            for ln in render_network_health(data, tab=tab, unit=unit, max_width=max(76, tw)):
                print(ln)

        extra = "  [i] Inspect Checkpoint" if tab == 2 else ""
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
        elif low == "w":
            win_idx = (win_idx + 1) % len(network_health.BLOCK_WINDOW_CHOICES)
            _reload()
        elif low == "r":
            _reload()
        elif low == "i" and tab == 2 and data:
            cp = data.get("checkpoint") or {}
            if cp.get("hash"):
                prompt_block_explorer(node_cfg, initial_query=cp["hash"], is_testnet=is_testnet, summary=summary)
            else:
                notice = "Checkpoint hash unavailable."
        else:
            notice = "Use 1-3 (tabs), w (100/200/500/1000 blocks), i (inspect checkpoint), r (refresh), or Enter."
