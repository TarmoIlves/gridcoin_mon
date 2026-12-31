"""ANSI terminal styling helpers for Gridcoin Monitor TUI (matching boinc-watch aesthetic)."""

import os
from core.themes import hex_to_rgb, resolve_theme

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"

RED = "\033[31m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
BLUE = "\033[34m"
MAGENTA = "\033[35m"
CYAN = "\033[36m"
WHITE = "\033[37m"
BRIGHT_RED = "\033[91m"
BRIGHT_GREEN = "\033[92m"
BRIGHT_YELLOW = "\033[93m"
BRIGHT_CYAN = "\033[96m"
BRIGHT_WHITE = "\033[97m"
GRAY = "\033[90m"


def supports_truecolor():
    ct = (os.environ.get("COLORTERM") or "").lower()
    term = (os.environ.get("TERM") or "").lower()
    return ("truecolor" in ct) or ("24bit" in ct) or ("256color" in term and term != "linux")


def paint_bg(text, bg_ansi):
    """Apply background color across a string containing nested RESET escapes."""
    if not bg_ansi:
        return text
    return f"{bg_ansi}{text.replace(RESET, RESET + bg_ansi)}{RESET}"


def get_ansi_palette(cfg):
    th = resolve_theme(cfg)
    if supports_truecolor():
        ar, ag, ab = hex_to_rgb(th["accent_hex"], (176, 140, 255))
        accent = f"\033[38;2;{ar};{ag};{ab}m"
        br, bg, bb = hex_to_rgb(th["bg_hex"], (22, 13, 41))
        bg_ansi = f"\033[48;2;{br};{bg};{bb}m"
        alt_bg = f"\033[48;2;{min(255, br + 10)};{min(255, bg + 12)};{min(255, bb + 16)}m"
    else:
        accent = BRIGHT_CYAN
        bg_ansi = ""
        alt_bg = ""
    return {
        "accent": accent,
        "border": GRAY,
        "bg": bg_ansi,
        "alt_bg": alt_bg,
        "ok": BRIGHT_GREEN,
        "warn": BRIGHT_YELLOW,
        "err": BRIGHT_RED,
        "muted": GRAY,
        "text": BRIGHT_WHITE,
    }
