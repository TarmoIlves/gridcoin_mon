"""Compact cooked-mode TUI Mempool & Pending MRC / Transaction Inspector."""

import shutil

from cli.terminal_explorer import _show_decoded_tx_tui
from cli.terminal_theme import BOLD, BRIGHT_CYAN, BRIGHT_GREEN, BRIGHT_RED, BRIGHT_YELLOW, GRAY, RESET
from core import block_explorer, mempool


def _clear_screen():
    print("\033[2J\033[H", end="", flush=True)


def _fmt_kb(num_bytes):
    b = max(0, int(num_bytes or 0))
    if b < 1024:
        return f"{b} B"
    if b < 1024 * 1024:
        return f"{b / 1024.0:.1f} KB"
    return f"{b / (1024.0 * 1024.0):.2f} MB"


def format_mempool_table(snap, filter_mode="all", query="", is_testnet=False, max_width=100):
    """Render a compact, width-safe plain/ANSI TUI table for mempool entries."""
    unit = "tGRC" if is_testnet else "GRC"
    w = max(76, int(max_width or 76))
    entries = (snap or {}).get("entries") or []
    shown = mempool.filter_mempool_entries(entries, filter_mode, query)
    flbl = dict(mempool.FILTER_MODES).get(filter_mode, "All")

    lines = [
        f"{BOLD}{BRIGHT_CYAN}MEMPOOL & PENDING MRC{' [TESTNET]' if is_testnet else ''}{RESET}",
        (
            f"  TXs: {BOLD}{snap['total_count']}{RESET}  │  "
            f"MRC: {BRIGHT_YELLOW if snap['mrc_count'] else GRAY}{snap['mrc_count']}{RESET}  │  "
            f"Contracts: {BRIGHT_CYAN}{snap['contract_count']}{RESET}  │  "
            f"Size: {_fmt_kb(snap['total_bytes'])}  │  "
            f"Fees: {snap['total_fee_grc']:,.4f} {unit}  │  "
            f"Filter: {BOLD}{flbl}{RESET}"
            + (f"  Query: {query!r}" if query else "")
        ),
        "",
    ]

    if not shown:
        msg = (
            "Mempool is currently empty — all transactions are confirmed."
            if not entries
            else "No unconfirmed transactions match the current filter."
        )
        lines.append(f"  {GRAY}{msg}{RESET}")
        return lines, shown

    # Columns fit cleanly inside >=76 columns
    # "#  AGE     TYPE     AMOUNT      FEE      TXID          DETAILS"
    fixed_w = 4 + 8 + 10 + 11 + 9 + 14
    det_w = max(14, w - fixed_w - 4)
    lines.append(
        f"{GRAY}  {'#':>2}  {'AGE':<7} {'TYPE':<9} {'AMOUNT':>10} {'FEE':>8}  {'TXID':<13} {'DETAILS'[:det_w]}{RESET}"
    )
    lines.append(f"{GRAY}  {'─' * min(w - 4, fixed_w + det_w)}{RESET}")

    for idx, item in enumerate(shown[:25], 1):
        cat = ("*" if item["is_mine"] else "") + item["category"]
        if item["is_mrc"]:
            ccol = BRIGHT_YELLOW
        elif item["is_mine"]:
            ccol = BRIGHT_GREEN
        elif item["is_contract"]:
            ccol = BRIGHT_CYAN
        else:
            ccol = GRAY
        amt_s = f"{item['amount_grc']:,.2f}" if item["amount_grc"] > 0 else "-"
        fee_s = f"{item['fee_grc']:,.4f}" if item["fee_grc"] > 0 else "-"
        tx_s = item["txid"][:12] + "…"
        det = (item["summary"] or "")[:det_w]
        lines.append(
            f"  {BRIGHT_CYAN}{idx:>2}{RESET}  {GRAY}{item['age_str']:<7}{RESET} "
            f"{ccol}{cat:<9}{RESET} {amt_s:>10} {GRAY}{fee_s:>8}{RESET}  {tx_s:<13} {det}"
        )
    if len(shown) > 25:
        lines.append(f"  {GRAY}… showing first 25 of {len(shown)} matching transactions{RESET}")
    return lines, shown[:25]


def prompt_mempool(node_cfg, is_testnet=False):
    """Interactive cooked-mode Mempool & Pending MRC inspector for Terminal TUI."""
    filter_keys = [k for k, _ in mempool.FILTER_MODES]
    f_idx = 0
    query = ""
    snap, err = mempool.fetch_mempool(node_cfg)

    while True:
        _clear_screen()
        cols = shutil.get_terminal_size((100, 32)).columns
        if err or snap is None:
            print(f"{BOLD}{BRIGHT_CYAN}MEMPOOL & PENDING MRC{RESET}\n")
            print(f"  {BRIGHT_RED}Failed to load mempool: {err or 'unknown error'}{RESET}\n")
            cmd = input(f"{GRAY}[r] Retry  [Enter] Return: {RESET}").strip().lower()
            if cmd == "r":
                snap, err = mempool.fetch_mempool(node_cfg)
                continue
            return ""

        lines, shown = format_mempool_table(
            snap,
            filter_mode=filter_keys[f_idx],
            query=query,
            is_testnet=is_testnet,
            max_width=cols,
        )
        print("\n".join(lines))
        print()
        try:
            cmd = input(
                f"{GRAY}[1-{len(shown)}] Inspect  [f] Filter  [/] Search  [r] Refresh  [Enter] Return: {RESET}"
                if shown
                else f"{GRAY}[f] Filter  [/] Search  [r] Refresh  [Enter] Return: {RESET}"
            ).strip()
        except (EOFError, KeyboardInterrupt):
            return ""

        if not cmd or cmd.lower() == "q":
            return ""
        if cmd.lower() == "r":
            snap, err = mempool.fetch_mempool(node_cfg)
            continue
        if cmd.lower() == "f":
            f_idx = (f_idx + 1) % len(filter_keys)
            continue
        if cmd == "/":
            try:
                query = input(f"Search text (blank to clear) [{query}]: ").strip()
            except (EOFError, KeyboardInterrupt):
                pass
            continue
        if cmd.isdigit():
            n = int(cmd)
            if 1 <= n <= len(shown):
                item = shown[n - 1]
                tx_sum = item.get("decoded_summary")
                if not tx_sum:
                    tx_sum, derr = block_explorer.fetch_decoded_tx(node_cfg, item["txid"])
                    if derr or not tx_sum:
                        print(f"\n  {BRIGHT_RED}Could not decode TX: {derr or 'not found'}{RESET}")
                        try:
                            input(f"  {GRAY}Press Enter...{RESET}")
                        except (EOFError, KeyboardInterrupt):
                            pass
                        continue
                _show_decoded_tx_tui(node_cfg, tx_sum, is_testnet=is_testnet)
                continue
    return ""
