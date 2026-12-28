"""ANSI terminal styling helpers for Gridcoin Monitor TUI."""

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


def get_ansi_palette(cfg):
    th = resolve_theme(cfg)
    if supports_truecolor():
        ar, ag, ab = hex_to_rgb(th["accent_hex"], (0, 215, 255))
        accent = f"\033[38;2;{ar};{ag};{ab}m"
        br, bg, bb = hex_to_rgb(th["bg_hex"], (0, 27, 51))
        alt_bg = f"\033[48;2;{min(255, br + 12)};{min(255, bg + 14)};{min(255, bb + 18)}m"
    else:
        accent = BRIGHT_CYAN
        alt_bg = ""
    return {
        "accent": accent,
        "border": accent,
        "alt_bg": alt_bg,
        "ok": BRIGHT_GREEN,
        "warn": BRIGHT_YELLOW,
        "err": BRIGHT_RED,
        "muted": GRAY,
        "text": BRIGHT_WHITE,
    }
