"""Responsive Unicode box drawing and keyboard/mouse input reader for Gridcoin TUI."""

import os
import re
import select
import shutil
import sys

from cli.terminal_theme import RESET, paint_bg

MIN_BOX_WIDTH = 76
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def strip_ansi(text):
    return _ANSI_RE.sub("", str(text or ""))


def visible_len(text):
    return len(strip_ansi(text))


def truncate_ansi(text, max_width):
    """Truncate a string containing ANSI escapes to at most `max_width` visible characters."""
    if max_width <= 0:
        return ""
    s = str(text or "")
    if visible_len(s) <= max_width:
        return s
    out = []
    vis = 0
    i = 0
    n = len(s)
    target = max(1, max_width - 1) if max_width >= 2 else max_width
    while i < n and vis < target:
        if s[i] == "\x1b":
            m = _ANSI_RE.match(s, i)
            if m:
                out.append(m.group(0))
                i = m.end()
                continue
        out.append(s[i])
        vis += 1
        i += 1
    if max_width >= 2:
        out.append("…")
    out.append(RESET)
    return "".join(out)


def pad_ansi(text, width, align="left"):
    t = truncate_ansi(text, width)
    gap = max(0, width - visible_len(t))
    if align == "right":
        return (" " * gap) + t
    if align == "center":
        left = gap // 2
        return (" " * left) + t + (" " * (gap - left))
    return t + (" " * gap)


def get_terminal_size():
    sz = shutil.get_terminal_size(fallback=(100, 32))
    w = max(MIN_BOX_WIDTH, sz.columns - 1 if sz.columns > MIN_BOX_WIDTH else sz.columns)
    h = max(20, sz.lines - 1 if sz.lines > 20 else sz.lines)
    return w, h


def box_top(width, border_color="", bg_ansi=""):
    return paint_bg(f"{border_color}╭{'─' * (width - 2)}╮{RESET}", bg_ansi)


def box_sep(width, border_color="", bg_ansi=""):
    return paint_bg(f"{border_color}├{'─' * (width - 2)}┤{RESET}", bg_ansi)


def box_bottom(width, border_color="", bg_ansi=""):
    return paint_bg(f"{border_color}╰{'─' * (width - 2)}╯{RESET}", bg_ansi)


def box_row(content, width, border_color="", bg_ansi="", row_bg=""):
    inner = width - 4
    padded = pad_ansi(content, inner, align="left")
    if row_bg and bg_ansi:
        left_b = paint_bg(f"{border_color}│{RESET}", bg_ansi)
        mid = paint_bg(f" {padded} ", row_bg)
        right_b = paint_bg(f"{border_color}│{RESET}", bg_ansi)
        return f"{left_b}{mid}{right_b}"
    return paint_bg(f"{border_color}│{RESET} {padded} {border_color}│{RESET}", bg_ansi)


def read_key(timeout=0.15):
    """Read a key/escape sequence from stdin in raw mode; returns action token or None."""
    if not sys.stdin.isatty():
        return None
    fd = sys.stdin.fileno()
    r, _, _ = select.select([fd], [], [], timeout)
    if not r:
        return None
    ch = os.read(fd, 1)
    if not ch:
        return None

    if ch == b"\x03":
        return "QUIT"
    if ch in (b"\r", b"\n"):
        return "INSPECT"
    if ch == b"\x1b":
        # Collect rest of escape sequence if immediately available
        seq = b""
        while True:
            r2, _, _ = select.select([fd], [], [], 0.02)
            if not r2:
                break
            nxt = os.read(fd, 1)
            if not nxt:
                break
            seq += nxt
            if len(seq) >= 24 or (len(seq) >= 2 and seq[-1:] in (b"A", b"B", b"C", b"D", b"M", b"m", b"~", b"P")):
                break
        if seq == b"[A":
            return "ROW_UP"
        if seq == b"[B":
            return "ROW_DOWN"
        if seq == b"[D":
            return "PREV_NODE"
        if seq == b"[C":
            return "NEXT_NODE"
        if seq in (b"[15~",):
            return "REFRESH"
        if seq in (b"OP", b"[11~"):
            return "HELP"
        if seq.startswith(b"[<"):
            # SGR mouse wheel / click
            m = re.match(rb"^\[<(\d+);(\d+);(\d+)([Mm])$", seq)
            if m:
                btn = int(m.group(1))
                kind = m.group(4)
                if btn == 64:
                    return "ROW_UP"
                if btn == 65:
                    return "ROW_DOWN"
                if btn == 0 and kind == b"M":
                    return ("MOUSE_CLICK", int(m.group(2)), int(m.group(3)))
        return None

    try:
        c = ch.decode("utf-8", errors="ignore")
    except Exception:
        return None

    mapping = {
        "q": "QUIT",
        "Q": "QUIT",
        "1": "TAB_0",
        "2": "TAB_1",
        "3": "TAB_2",
        "4": "TAB_3",
        "5": "TAB_4",
        "6": "TAB_5",
        " ": "INSPECT",
        "o": "SORT_NEXT",
        "O": "SORT_REV",
        "j": "ROW_DOWN",
        "k": "ROW_UP",
        "v": "INSPECT",
        "V": "POLL_VOTE",
        "f": "POLL_TOGGLE_FINISHED",
        "F": "CONF_EDITOR",
        "r": "REFRESH",
        "R": "WALLET_RECEIVE",
        "t": "CYCLE_THEME",
        "T": "CYCLE_THEME",
        "l": "CYCLE_LOG_FILTER",
        "L": "CYCLE_LOG_FILTER",
        "/": "LOG_SEARCH",
        "s": "SETTINGS",
        "S": "WALLET_SEND",
        "u": "SSH_AUTH",
        "U": "WALLET_UNLOCK",
        "B": "WALLET_BEACON",
        "b": "PEER_BANNED",
        "K": "WALLET_BACKUP",
        "e": "EXPORT_TXS",
        "E": "EXPORT_TXS",
        "m": "MEMPOOL",
        "M": "MRC_CLAIM",
        "n": "NETWORK_HEALTH",
        "D": "SIDESTAKES",
        "a": "PEER_ADD",
        "A": "ADDRESS_BOOK",
        "c": "CHAIN_FEED",
        "C": "UTXO_HEALTH",
        "G": "STATISTICS",
        "g": "STATISTICS",
        "N": "CREATE_POLL",
        "P": "WALLET_SECURITY",
        "Y": "SIGN_VERIFY",
        "x": "PEER_DISCONNECT",
        "X": "PEER_BAN",
        "W": "STOP_DAEMON",
        ">": "RPC_CONSOLE",
        "i": "DAEMON_INFO",
        "I": "DAEMON_INFO",
        "h": "BLOCK_LOOKUP",
        "H": "BLOCK_LOOKUP",
        "#": "BLOCK_LOOKUP",
        "z": "SUPERBLOCK_ANALYSIS",
        "Z": "SUPERBLOCK_ANALYSIS",
        "?": "HELP",
        "[": "PREV_NODE",
        "]": "NEXT_NODE",
    }
    return mapping.get(c)
