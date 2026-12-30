"""btop-style Terminal TUI Statistics & Analytics engine (100% Python stdlib).

Features:
  - 2x4 Unicode Braille canvas (U+2800..U+28FF) with smooth area fill & mirror graphs
  - 24-bit RGB vertical color gradients (auto-degrades to 16-color + block chars on TERM=linux)
  - 1/8-precision vertical stacked sub-block bar charts (PoS vs POR, Mature vs Immature UTXOs)
  - Flicker-free in-place raw-mode rendering with one-key & SGR mouse navigation
  - Background async on-chain RPC loading + 3s live Net Traffic auto-sampling
"""

import math
import os
import re
import select
import sys
import threading
import time

from cli.terminal_box import (
    MIN_BOX_WIDTH,
    box_bottom,
    box_row,
    get_terminal_size,
    pad_ansi,
    truncate_ansi,
    visible_len,
)
from cli.terminal_theme import (
    BOLD,
    BRIGHT_CYAN,
    BRIGHT_GREEN,
    BRIGHT_RED,
    BRIGHT_WHITE,
    BRIGHT_YELLOW,
    CYAN,
    GRAY,
    GREEN,
    MAGENTA,
    RESET,
    YELLOW,
    get_ansi_palette,
    paint_bg,
    supports_truecolor,
)
from core import analytics, gridcoin_rpc

# Braille dot bitmasks indexed by [dy][dx] for dy in 0..3, dx in 0..1
_BRAILLE_BITS = (
    (0x01, 0x08),
    (0x02, 0x10),
    (0x04, 0x20),
    (0x40, 0x80),
)

_VBAR_BLOCKS = " ▁▂▃▄▅▆▇█"
_HBAR_BLOCKS = " ▏▎▍▌▋▊▉█"

# 3-stop RGB vertical gradients (bottom -> mid -> top) matching btop aesthetic
_GRADIENTS = {
    "cyan": ((14, 92, 148), (0, 188, 238), (135, 248, 255)),
    "purple": ((72, 34, 134), (156, 86, 238), (226, 174, 255)),
    "green": ((14, 108, 66), (36, 206, 118), (152, 255, 190)),
    "amber": ((142, 74, 16), (238, 168, 32), (255, 230, 128)),
    "coral": ((136, 44, 78), (228, 96, 140), (255, 182, 204)),
}

_ANSI16_FALLBACK = {
    "cyan": (CYAN, BRIGHT_CYAN),
    "purple": (MAGENTA, BRIGHT_WHITE),
    "green": (GREEN, BRIGHT_GREEN),
    "amber": (YELLOW, BRIGHT_YELLOW),
    "coral": (MAGENTA, BRIGHT_YELLOW),
}

_CHART_TABS = (
    ("1", "Earnings"),
    ("2", "Staking"),
    ("3", "UTXOs"),
    ("4", "Trends"),
    ("5", "Projects/Net"),
)

_TIMEFRAMES = (
    ("7d", "7d"),
    ("30d", "30d"),
    ("90d", "90d"),
    ("all", "All"),
)

_TREND_DEFS = (
    ("cpid_magnitude", "CPID Magnitude (Superblocks)", "cyan"),
    ("difficulty", "Network Difficulty (On-Chain)", "amber"),
    ("magnitude_unit", "Magnitude Unit (GRC/Mag/d)", "green"),
    ("active_beacons", "Active Beacons (Superblocks)", "purple"),
)


def is_linux_console():
    return (os.environ.get("TERM") or "").strip().lower() == "linux"


def supports_braille():
    """Return True when terminal supports 2x4 Unicode Braille plots (False on Linux tty1 console)."""
    return not is_linux_console()


def _fmt_axis_num(val):
    v = float(val or 0.0)
    av = abs(v)
    if av >= 1_000_000:
        return f"{v / 1_000_000:.1f}M"
    if av >= 10_000:
        return f"{v / 1_000:.1f}k"
    if av >= 1000:
        return f"{v / 1_000:.2f}k"
    if av >= 100:
        return f"{v:.0f}"
    if av >= 10:
        return f"{v:.1f}"
    if av >= 1:
        return f"{v:.2f}"
    if av == 0:
        return "0"
    return f"{v:.3f}"


def _lerp_rgb(c0, c1, t):
    tt = max(0.0, min(1.0, float(t)))
    return (
        int(round(c0[0] + (c1[0] - c0[0]) * tt)),
        int(round(c0[1] + (c1[1] - c0[1]) * tt)),
        int(round(c0[2] + (c1[2] - c0[2]) * tt)),
    )


def _gradient_fg(name, frac, truecolor=True):
    """Return ANSI foreground escape at height fraction `frac` in [0.0=bottom, 1.0=top]."""
    t = max(0.0, min(1.0, float(frac)))
    if not truecolor:
        lo, hi = _ANSI16_FALLBACK.get(name, (CYAN, BRIGHT_CYAN))
        return hi if t >= 0.55 else lo
    c0, c1, c2 = _GRADIENTS.get(name, _GRADIENTS["cyan"])
    if t < 0.5:
        r, g, b = _lerp_rgb(c0, c1, t * 2.0)
    else:
        r, g, b = _lerp_rgb(c1, c2, (t - 0.5) * 2.0)
    return f"\033[38;2;{r};{g};{b}m"


def _resample_linear(values, target_len):
    """Linearly resample numeric series to exact length `target_len`."""
    n = len(values)
    if target_len <= 0 or n == 0:
        return []
    if n == 1:
        return [float(values[0])] * target_len
    if target_len == 1:
        return [float(values[-1])]
    out = []
    scale = (n - 1) / float(target_len - 1)
    for i in range(target_len):
        pos = i * scale
        lo = int(math.floor(pos))
        hi = min(n - 1, lo + 1)
        frac = pos - lo
        v = float(values[lo]) * (1.0 - frac) + float(values[hi]) * frac
        out.append(v)
    return out


def _resample_buckets(values, target_len):
    """Downsample/stretch bar values into `target_len` slots preserving peaks."""
    n = len(values)
    if target_len <= 0 or n == 0:
        return []
    if n == target_len:
        return [float(v) for v in values]
    if n > target_len:
        step = n / float(target_len)
        out = []
        for i in range(target_len):
            a = int(i * step)
            b = max(a + 1, int((i + 1) * step))
            out.append(sum(float(v) for v in values[a:b]) / max(1, b - a))
        return out
    return [float(v) for v in values]


def titled_box_top(width, left_title="", right_title="", border_color="", bg_ansi="", accent_color=""):
    """btop-style top border: ╭─ Title ──────────── Right ─╮ strictly bounded to `width`."""
    inner = max(4, width - 2)
    lt = f" {left_title} " if left_title else ""
    rt = f" {right_title} " if right_title else ""
    lt_v = visible_len(lt)
    rt_v = visible_len(rt)

    if lt_v + rt_v + 4 > inner:
        avail_r = max(0, inner - lt_v - 4)
        rt = truncate_ansi(rt, avail_r) if avail_r >= 4 else ""
        rt_v = visible_len(rt)
    if lt_v + rt_v + 4 > inner:
        avail_l = max(2, inner - rt_v - 4)
        lt = truncate_ansi(lt, avail_l)
        lt_v = visible_len(lt)

    rem = max(0, inner - lt_v - rt_v - 2)
    left_dash = "─"
    mid_dash = "─" * rem
    right_dash = "─"
    line = (
        f"{border_color}╭{left_dash}{RESET}"
        f"{accent_color}{lt}{RESET}"
        f"{border_color}{mid_dash}{RESET}"
        f"{rt}"
        f"{border_color}{right_dash}╮{RESET}"
    )
    return paint_bg(line, bg_ansi)


# ---------------------------------------------------------------------------
# Braille 2x4 Canvas & btop Chart Primitives
# ---------------------------------------------------------------------------

class BrailleCanvas:
    """Pure-stdlib 2x4 Braille pixel canvas (width*2 x height*4 sub-pixels)."""

    def __init__(self, cols, rows):
        self.cols = max(1, int(cols))
        self.rows = max(1, int(rows))
        self.px_w = self.cols * 2
        self.px_h = self.rows * 4
        self._grid = [[0] * self.cols for _ in range(self.rows)]

    def set_px(self, x, y):
        if 0 <= x < self.px_w and 0 <= y < self.px_h:
            self._grid[y // 4][x // 2] |= _BRAILLE_BITS[y % 4][x % 2]

    def fill_column_up(self, x, height_px):
        """Fill vertical column from bottom upward by `height_px` sub-pixels."""
        h = max(0, min(self.px_h, int(height_px)))
        if h <= 0 or not (0 <= x < self.px_w):
            return
        y_start = self.px_h - h
        for y in range(y_start, self.px_h):
            self._grid[y // 4][x // 2] |= _BRAILLE_BITS[y % 4][x % 2]

    def fill_column_down(self, x, height_px):
        """Fill vertical column from top downward by `height_px` sub-pixels (mirror TX)."""
        h = max(0, min(self.px_h, int(height_px)))
        if h <= 0 or not (0 <= x < self.px_w):
            return
        for y in range(0, h):
            self._grid[y // 4][x // 2] |= _BRAILLE_BITS[y % 4][x % 2]

    def render_rows(self, gradient="cyan", truecolor=True, inverted=False, grid_char=" "):
        """Render canvas into `self.rows` ANSI-colored Unicode strings."""
        lines = []
        for r in range(self.rows):
            if self.rows <= 1:
                frac = 0.85
            elif inverted:
                # Top row = 0.0 (near zero axis), bottom row = 1.0 (peak TX)
                frac = r / float(self.rows - 1)
            else:
                # Top row = 1.0 (peak), bottom row = 0.0 (baseline)
                frac = (self.rows - 1 - r) / float(self.rows - 1)
            fg = _gradient_fg(gradient, frac, truecolor=truecolor)
            chars = []
            for mask in self._grid[r]:
                if mask:
                    chars.append(chr(0x2800 | mask))
                else:
                    chars.append(grid_char)
            lines.append(f"{fg}{''.join(chars)}{RESET}")
        return lines


def _format_x_axis_line(labels, plot_w, y_pad):
    """Build cleanly spaced X-axis label row aligned under `plot_w`."""
    if not labels or plot_w < 8:
        return " " * (y_pad + plot_w)
    buf = [" "] * plot_w
    n = len(labels)
    # Pick 2 to 6 evenly spaced labels depending on plot width
    max_ticks = max(2, min(6, plot_w // 12))
    if n <= max_ticks:
        idxs = list(range(n))
    else:
        idxs = [int(round(i * (n - 1) / float(max_ticks - 1))) for i in range(max_ticks)]
        idxs = sorted(set(idxs))

    for idx in idxs:
        lbl = str(labels[idx])[:8]
        center = int(round((idx / float(max(1, n - 1))) * (plot_w - 1)))
        start = max(0, min(plot_w - len(lbl), center - len(lbl) // 2))
        # Avoid colliding with already placed text
        if any(buf[p] != " " for p in range(max(0, start - 1), min(plot_w, start + len(lbl) + 1))):
            continue
        for j, ch in enumerate(lbl):
            buf[start + j] = ch
    return f"{GRAY}{' ' * y_pad}{''.join(buf)}{RESET}"


def render_area_chart(
    values,
    labels,
    width,
    height,
    gradient="cyan",
    use_braille=True,
    truecolor=True,
    unit_suffix="",
    zoom_y=False,
):
    """Render a btop-style Y/X-axis filled area graph (Braille 2x4 or tty1 block fallback)."""
    plot_h = max(3, int(height) - 1)
    y_w = 8  # e.g. " 12.5k ┤" -> 8 chars + "┤"
    y_pad = y_w + 2
    plot_w = max(12, int(width) - y_pad)

    vals = [max(0.0, float(v or 0.0)) for v in (values or [])]
    if not vals:
        mid = plot_h // 2
        out = []
        for r in range(plot_h + 1):
            msg = "(no data in selected timeframe)" if r == mid else ""
            out.append(pad_ansi(f"{GRAY}{msg}{RESET}", width, align="center"))
        return out

    hi = max(vals)
    lo = min(vals)
    if zoom_y and hi > 0:
        span = hi - lo
        if span < 1e-6:
            pad = max(1.0, abs(hi) * 0.12)
            min_y = max(0.0, lo - pad)
            max_y = hi + pad
        else:
            min_y = max(0.0, lo - span * 0.15)
            max_y = hi + span * 0.15
    else:
        # Use slight headroom so peak doesn't slam flat against top border
        max_y = hi * 1.08 if hi > 0 else 1.0
        min_y = 0.0

    if use_braille:
        cv = BrailleCanvas(plot_w, plot_h)
        sampled = _resample_linear(vals, cv.px_w)
        for sx, v in enumerate(sampled):
            norm = (v - min_y) / max(1e-9, max_y - min_y)
            px_h = int(round(norm * cv.px_h))
            if v > 0 and px_h == 0:
                px_h = 1
            cv.fill_column_up(sx, px_h)
        body_rows = cv.render_rows(gradient=gradient, truecolor=truecolor, inverted=False, grid_char=" ")
    else:
        # Clean tty1 fallback using 1/8 vertical sub-blocks
        sampled = _resample_linear(vals, plot_w)
        body_rows = []
        for r in range(plot_h):
            row_from_bottom = plot_h - 1 - r
            frac = row_from_bottom / float(max(1, plot_h - 1))
            fg = _gradient_fg(gradient, frac, truecolor=truecolor)
            chars = []
            for v in sampled:
                norm = (v - min_y) / max(1e-9, max_y - min_y)
                total_eighths = int(round(norm * plot_h * 8))
                rem = total_eighths - row_from_bottom * 8
                if rem >= 8:
                    chars.append("█")
                elif rem > 0:
                    chars.append(_VBAR_BLOCKS[rem])
                else:
                    chars.append(" ")
            body_rows.append(f"{fg}{''.join(chars)}{RESET}")

    lines = []
    for r in range(plot_h):
        if r == 0:
            ylbl = _fmt_axis_num(max_y) + unit_suffix
        elif r == plot_h - 1:
            ylbl = _fmt_axis_num(min_y) + unit_suffix
        elif r == plot_h // 2 and plot_h >= 4:
            ylbl = _fmt_axis_num((max_y + min_y) / 2.0) + unit_suffix
        else:
            ylbl = ""
        axis = f"{GRAY}{ylbl[:y_w]:>{y_w}} ┤{RESET}" if ylbl else f"{GRAY}{' ' * y_w} │{RESET}"
        lines.append(truncate_ansi(axis + body_rows[r], width))

    lines.append(truncate_ansi(_format_x_axis_line(labels, plot_w, y_pad), width))
    return lines


def render_vertical_stacked_bars(
    labels,
    bottom_vals,
    top_vals=None,
    width=72,
    height=8,
    bottom_grad="cyan",
    top_grad="amber",
    truecolor=True,
    show_counts=False,
):
    """Render vertical 1/8-precision stacked sub-block bar chart with Y/X axes."""
    plot_h = max(3, int(height) - 1)
    y_w = 7
    y_pad = y_w + 2
    plot_w = max(12, int(width) - y_pad)

    bvals = [max(0.0, float(v or 0.0)) for v in (bottom_vals or [])]
    tvals = [max(0.0, float(v or 0.0)) for v in (top_vals or [0.0] * len(bvals))]
    if len(tvals) < len(bvals):
        tvals.extend([0.0] * (len(bvals) - len(tvals)))

    if not bvals:
        mid = plot_h // 2
        return [
            pad_ansi(f"{GRAY}{'(no data in selected timeframe)' if r == mid else ''}{RESET}", width, align="center")
            for r in range(plot_h + 1)
        ]

    n = len(bvals)
    # Decide bar count, width, and gap to fill `plot_w` evenly
    if n <= plot_w // 2:
        slot_w = max(2, plot_w // n)
        bar_w = max(1, min(10, slot_w - 1 if slot_w >= 3 else slot_w))
        use_b = bvals
        use_t = tvals
        use_lbls = list(labels or [])
    else:
        slots = max(8, plot_w)
        slot_w = 1
        bar_w = 1
        use_b = _resample_buckets(bvals, slots)
        use_t = _resample_buckets(tvals, slots)
        use_lbls = list(labels or [])

    totals = [use_b[i] + use_t[i] for i in range(len(use_b))]
    max_y = max(totals, default=0.0)
    max_y = max_y * 1.12 if max_y > 0 else 1.0

    used_w = len(use_b) * slot_w
    left_pad = max(0, (plot_w - used_w) // 2) if n <= 10 else 0

    lines = []
    for r in range(plot_h):
        row_from_bottom = plot_h - 1 - r
        frac = row_from_bottom / float(max(1, plot_h - 1))
        b_fg = _gradient_fg(bottom_grad, frac, truecolor=truecolor)
        t_fg = _gradient_fg(top_grad, frac, truecolor=truecolor)

        if r == 0:
            ylbl = _fmt_axis_num(max_y)
        elif r == plot_h - 1:
            ylbl = "0"
        elif r == plot_h // 2 and plot_h >= 4:
            ylbl = _fmt_axis_num(max_y / 2.0)
        else:
            ylbl = ""
        axis = f"{GRAY}{ylbl[:y_w]:>{y_w}} ┤{RESET}" if ylbl else f"{GRAY}{' ' * y_w} │{RESET}"

        segs = [" " * left_pad]
        for i in range(len(use_b)):
            bv = use_b[i]
            tv = use_t[i]
            tot = bv + tv
            b_eighths = int(round((bv / max_y) * plot_h * 8))
            t_eighths = int(round((tot / max_y) * plot_h * 8))
            if bv > 0 and b_eighths == 0:
                b_eighths = 1
            if tv > 0 and t_eighths <= b_eighths:
                t_eighths = min(plot_h * 8, b_eighths + 1)

            row_lo = row_from_bottom * 8
            row_hi = row_lo + 8
            pad_l = (slot_w - bar_w) // 2
            pad_r = slot_w - bar_w - pad_l

            if show_counts and tot > 0 and row_lo >= t_eighths and (row_lo - t_eighths) < 8:
                # Print numeric count directly above bar
                ctext = str(int(round(tot))) if abs(tot - round(tot)) < 0.05 else _fmt_axis_num(tot)
                segs.append(f"{BRIGHT_WHITE}{ctext[:slot_w]:^{slot_w}}{RESET}")
                continue

            if t_eighths <= row_lo:
                segs.append(" " * slot_w)
            elif b_eighths >= row_hi:
                segs.append(f"{' ' * pad_l}{b_fg}{'█' * bar_w}{RESET}{' ' * pad_r}")
            elif b_eighths > row_lo:
                if t_eighths > b_eighths:
                    # Transition row containing top of bottom stack + top stack
                    rem = min(8, t_eighths - row_lo)
                    ch = _VBAR_BLOCKS[rem]
                    segs.append(f"{' ' * pad_l}{t_fg}{ch * bar_w}{RESET}{' ' * pad_r}")
                else:
                    rem = min(8, b_eighths - row_lo)
                    ch = _VBAR_BLOCKS[rem]
                    segs.append(f"{' ' * pad_l}{b_fg}{ch * bar_w}{RESET}{' ' * pad_r}")
            else:
                rem = min(8, t_eighths - row_lo)
                ch = _VBAR_BLOCKS[rem]
                segs.append(f"{' ' * pad_l}{t_fg}{ch * bar_w}{RESET}{' ' * pad_r}")

        lines.append(truncate_ansi(axis + "".join(segs), width))

    # X labels
    if n <= 10 and use_lbls:
        x_segs = [" " * y_pad, " " * left_pad]
        for i in range(len(use_b)):
            lbl = str(use_lbls[i]) if i < len(use_lbls) else ""
            x_segs.append(f"{GRAY}{lbl[:slot_w]:^{slot_w}}{RESET}")
        lines.append(truncate_ansi("".join(x_segs), width))
    else:
        lines.append(truncate_ansi(_format_x_axis_line(use_lbls, plot_w, y_pad), width))
    return lines


def render_mirror_traffic(samples, width, height, use_braille=True, truecolor=True):
    """Render classic btop mirror network graph: RX grows UP, 0 axis middle, TX grows DOWN."""
    avail_h = max(5, int(height))
    top_h = max(2, (avail_h - 1) // 2)
    bot_h = max(2, avail_h - 1 - top_h)
    y_w = 9
    y_pad = y_w + 2
    plot_w = max(12, int(width) - y_pad)

    s_list = list(samples or [])
    rx_vals = [max(0.0, float(s.get("rx_kbs") or 0.0)) for s in s_list]
    tx_vals = [max(0.0, float(s.get("tx_kbs") or 0.0)) for s in s_list]

    if len(s_list) < 2:
        out = []
        mid = avail_h // 2
        for r in range(avail_h):
            if r == mid:
                msg = "Sampling live network throughput (auto-updates every 3s)..."
                out.append(pad_ansi(f"{GRAY}{msg}{RESET}", width, align="center"))
            else:
                out.append(" " * width)
        return out

    max_rx = max(max(rx_vals, default=0.0), 0.5) * 1.15
    max_tx = max(max(tx_vals, default=0.0), 0.5) * 1.15

    if use_braille:
        rx_cv = BrailleCanvas(plot_w, top_h)
        tx_cv = BrailleCanvas(plot_w, bot_h)
        rx_s = _resample_linear(rx_vals, rx_cv.px_w)
        tx_s = _resample_linear(tx_vals, tx_cv.px_w)
        for sx, v in enumerate(rx_s):
            h_px = int(round((v / max_rx) * rx_cv.px_h))
            if v > 0 and h_px == 0:
                h_px = 1
            rx_cv.fill_column_up(sx, h_px)
        for sx, v in enumerate(tx_s):
            h_px = int(round((v / max_tx) * tx_cv.px_h))
            if v > 0 and h_px == 0:
                h_px = 1
            tx_cv.fill_column_down(sx, h_px)
        rx_rows = rx_cv.render_rows(gradient="cyan", truecolor=truecolor, inverted=False)
        tx_rows = tx_cv.render_rows(gradient="amber", truecolor=truecolor, inverted=True)
    else:
        rx_s = _resample_linear(rx_vals, plot_w)
        tx_s = _resample_linear(tx_vals, plot_w)
        rx_rows = []
        for r in range(top_h):
            rfb = top_h - 1 - r
            fg = _gradient_fg("cyan", rfb / float(max(1, top_h - 1)), truecolor=truecolor)
            ch = [
                "█" if (v / max_rx) * top_h >= rfb + 0.75 else ("▄" if (v / max_rx) * top_h > rfb + 0.2 else " ")
                for v in rx_s
            ]
            rx_rows.append(f"{fg}{''.join(ch)}{RESET}")
        tx_rows = []
        for r in range(bot_h):
            fg = _gradient_fg("amber", r / float(max(1, bot_h - 1)), truecolor=truecolor)
            ch = [
                "█" if (v / max_tx) * bot_h >= r + 0.75 else ("▀" if (v / max_tx) * bot_h > r + 0.2 else " ")
                for v in tx_s
            ]
            tx_rows.append(f"{fg}{''.join(ch)}{RESET}")

    lines = []
    for r in range(top_h):
        ylbl = f"↓{_fmt_axis_num(max_rx)}K" if r == 0 else ""
        axis = f"{BRIGHT_CYAN}{ylbl[:y_w]:>{y_w}}{RESET} {GRAY}┤{RESET}" if ylbl else f"{GRAY}{' ' * y_w} │{RESET}"
        lines.append(truncate_ansi(axis + rx_rows[r], width))

    lines.append(truncate_ansi(f"{GRAY}{'0 KB/s':>{y_w}} ┼{'─' * plot_w}{RESET}", width))

    for r in range(bot_h):
        ylbl = f"↑{_fmt_axis_num(max_tx)}K" if r == bot_h - 1 else ""
        axis = f"{BRIGHT_YELLOW}{ylbl[:y_w]:>{y_w}}{RESET} {GRAY}┤{RESET}" if ylbl else f"{GRAY}{' ' * y_w} │{RESET}"
        lines.append(truncate_ansi(axis + tx_rows[r], width))

    return lines


def render_project_bars(proj_data, unit, width, max_rows, truecolor=True):
    """Render colorful high-resolution horizontal BOINC project breakdown bars."""
    rows = (proj_data or {}).get("projects") or []
    if not rows:
        return [pad_ansi(f"{GRAY}No active BOINC project magnitude reported by daemon (`explainmagnitude`).{RESET}", width, align="center")]

    shown = rows[:max(1, int(max_rows))]
    max_mag = max((r["magnitude"] for r in shown), default=0.1) or 0.1
    grads = ("cyan", "green", "purple", "amber", "coral")

    name_w = min(18, max(8, max(len(r["project"]) for r in shown)))
    stat_strs = [f"{r['magnitude']:>6.1f} ({r['share_pct']:>4.1f}%) +{r['est_daily_grc']:.2f} {unit}/d" for r in shown]
    stat_w = max(len(s) for s in stat_strs)
    bar_w = max(8, int(width) - name_w - stat_w - 5)

    out = []
    for idx, (r, st) in enumerate(zip(shown, stat_strs)):
        frac = max(0.0, min(1.0, r["magnitude"] / max_mag))
        eighths = int(round(frac * bar_w * 8))
        full = eighths // 8
        rem = eighths % 8
        bar_filled = "█" * full + (_HBAR_BLOCKS[rem] if rem and full < bar_w else "")
        bar_empty = "░" * max(0, bar_w - len(bar_filled))
        fg = _gradient_fg(grads[idx % len(grads)], 0.72, truecolor=truecolor)
        line = (
            f"{BRIGHT_WHITE}{r['project'][:name_w]:<{name_w}}{RESET} "
            f"{fg}{bar_filled}{RESET}{GRAY}{bar_empty}{RESET} "
            f"{BRIGHT_CYAN}{st:>{stat_w}}{RESET}"
        )
        out.append(truncate_ansi(line, width))
    return out


# ---------------------------------------------------------------------------
# Full-Screen btop Dashboard Frame Builder (pure function, easily unit-tested)
# ---------------------------------------------------------------------------

def build_charts_frame(
    node_cfg,
    cfg,
    bundle,
    state,
    width=None,
    height=None,
    use_braille=None,
    truecolor=None,
):
    """Build complete btop-style TUI statistics screen + mouse click hitboxes.

    Returns (lines, hitboxes) where hitboxes is a list of (row_1based, x1, x2, action_tuple).
    """
    tw, th = get_terminal_size()
    w = max(MIN_BOX_WIDTH, int(width if width is not None else tw))
    h = max(20, int(height if height is not None else th))
    tc = supports_truecolor() if truecolor is None else bool(truecolor)
    braille = (not is_linux_console()) if use_braille is None else bool(use_braille)

    pal = get_ansi_palette(cfg or {})
    acc = pal["accent"]
    brd = pal["border"]
    bg = pal["bg"]
    inner = w - 4

    node_name = (node_cfg or {}).get("name") or (node_cfg or {}).get("host") or "Node"
    is_test = bool((bundle or {}).get("is_testnet")) or (node_cfg or {}).get("network") == "testnet"
    view = str(state.get("view") or "1")
    tf = str(state.get("tf") or "30d")
    trend_idx = int(state.get("trend_idx") or 0) % len(_TREND_DEFS)
    tab5_mode = str(state.get("tab5_mode") or "projects")
    earn_split = bool(state.get("earn_split", True))
    loading = bool(state.get("loading", False))
    err = str(state.get("err") or "")

    lines = []
    hitboxes = []  # (row_1based, col_start_1based, col_end_1based, action)

    # Top header frame (Row 1..3)
    tag = f" {BRIGHT_YELLOW}[TESTNET]{RESET}" if is_test else ""
    mode_tag = f"{BRIGHT_CYAN}Braille 2×4{RESET}" if braille else f"{GRAY}Blocks (tty){RESET}"
    title_l = f"{BOLD}ON-CHAIN ANALYTICS — {node_name}{RESET}{tag}"
    title_r = f"{mode_tag}  {GRAY}│{RESET}  {BRIGHT_WHITE}{tf.upper()}{RESET}"
    lines.append(titled_box_top(w, title_l, title_r, border_color=brd, bg_ansi=bg, accent_color=acc))

    # Row 2: Tabs + Timeframe pills with exact mouse hitboxes
    tab_parts = []
    col_cursor = 3  # 1-based: "│ " takes 2 cols
    for k, lbl in _CHART_TABS:
        tok = f"[{k}:{lbl}]" if view == k else f" {k}:{lbl} "
        styled = f"{BOLD}{acc}{tok}{RESET}" if view == k else f"{GRAY}{tok}{RESET}"
        hitboxes.append((2, col_cursor, col_cursor + len(tok) - 1, ("VIEW", k)))
        tab_parts.append(styled)
        col_cursor += len(tok) + 1

    left_tabs = " ".join(tab_parts)
    tf_parts = []
    tf_raw_lens = []
    for key, lbl in _TIMEFRAMES:
        tok = f"[{lbl}]" if tf == key else f" {lbl} "
        styled = f"{BOLD}{BRIGHT_YELLOW}{tok}{RESET}" if tf == key else f"{GRAY}{tok}{RESET}"
        tf_parts.append((key, tok, styled))
        tf_raw_lens.append(len(tok))

    right_tfs = "".join(p[2] for p in tf_parts)
    right_vis = sum(tf_raw_lens)
    left_vis = visible_len(left_tabs)
    gap = max(1, inner - left_vis - right_vis)
    tf_start = 3 + left_vis + gap
    for key, tok, _ in tf_parts:
        hitboxes.append((2, tf_start, tf_start + len(tok) - 1, ("TF", key)))
        tf_start += len(tok)

    lines.append(box_row(f"{left_tabs}{' ' * gap}{right_tfs}", w, border_color=brd, bg_ansi=bg))
    lines.append(box_bottom(w, border_color=brd, bg_ansi=bg))

    # Reserve 1 bottom footer line; remaining height goes to chart panels
    body_budget = max(12, h - 4)

    if err and not bundle:
        lines.append(titled_box_top(w, f"{BRIGHT_RED}Error{RESET}", "", border_color=brd, bg_ansi=bg))
        for r in range(body_budget - 2):
            msg = f"{BRIGHT_RED}{err}{RESET}" if r == 1 else (f"{GRAY}Press [r] to retry or [q]/[Esc] to return.{RESET}" if r == 3 else "")
            lines.append(box_row(msg, w, border_color=brd, bg_ansi=bg))
        lines.append(box_bottom(w, border_color=brd, bg_ansi=bg))
    elif loading and not bundle:
        lines.append(titled_box_top(w, f"{acc}Querying On-Chain RPCs{RESET}", "", border_color=brd, bg_ansi=bg))
        mid = max(1, (body_budget - 2) // 2)
        for r in range(body_budget - 2):
            msg = f"{BRIGHT_CYAN}Loading blocks, superblocks & wallet analytics ({tf.upper()})...{RESET}" if r == mid else ""
            lines.append(box_row(pad_ansi(msg, inner, align="center"), w, border_color=brd, bg_ansi=bg))
        lines.append(box_bottom(w, border_color=brd, bg_ansi=bg))
    else:
        days = analytics.TIMEFRAME_DAYS.get(tf)
        unit = bundle["unit"]
        b_rew = bundle.get("block_rewards") or {}
        proj = bundle.get("projections") or {}
        loading_badge = f"{BRIGHT_YELLOW}⟳ updating...{RESET}" if loading else ""

        if view == "1":
            earn = analytics.build_earnings_series(bundle["txs"], days=days, block_rewards=b_rew)
            kpi1 = (
                f"Total: {BRIGHT_GREEN}+{earn['total_grc']:,.2f} {unit}{RESET}  "
                f"PoS: {BRIGHT_CYAN}+{earn['total_pos_grc']:,.2f}{RESET}  "
                f"POR: {BRIGHT_YELLOW}+{earn['total_por_grc']:,.2f}{RESET}  "
                f"Stakes: {BRIGHT_WHITE}{earn['total_stakes']}{RESET}  "
                f"Avg/d: +{earn['avg_per_day']:,.2f}"
            )
            kpi2 = ""
            if proj.get("is_cruncher"):
                lt = f"  │  Lifetime POR: {BRIGHT_WHITE}{proj['lifetime_research_paid']:,.1f} {unit}{RESET}" if proj.get("lifetime_research_paid", 0) > 0 else ""
                kpi2 = (
                    f"Est. POR: {BRIGHT_YELLOW}+{proj['expected_daily_grc']:,.2f} {unit}/d{RESET} "
                    f"(+{proj['expected_monthly_grc']:,.1f}/mo){lt}"
                )

            can_split = earn_split and body_budget >= 20
            if can_split:
                top_box_h = (body_budget // 2) + (1 if kpi2 else 0)
                bot_box_h = body_budget - top_box_h
                top_chart_h = max(4, top_box_h - (4 if kpi2 else 3))
                bot_chart_h = max(4, bot_box_h - 2)

                r_leg = loading_badge or f"{BRIGHT_CYAN}■ PoS{RESET}  {BRIGHT_YELLOW}■ POR{RESET}"
                lines.append(titled_box_top(w, f"{BOLD}1: Earnings ({earn['granularity']}){RESET}", r_leg, border_color=brd, bg_ansi=bg, accent_color=acc))
                lines.append(box_row(kpi1, w, border_color=brd, bg_ansi=bg))
                if kpi2:
                    lines.append(box_row(kpi2, w, border_color=brd, bg_ansi=bg))
                for cl in render_vertical_stacked_bars(
                    earn["labels"],
                    earn["stake_vals"],
                    earn["por_vals"],
                    width=inner,
                    height=top_chart_h,
                    bottom_grad="cyan",
                    top_grad="amber",
                    truecolor=tc,
                ):
                    lines.append(box_row(cl, w, border_color=brd, bg_ansi=bg))
                lines.append(box_bottom(w, border_color=brd, bg_ansi=bg))

                lines.append(titled_box_top(
                    w,
                    f"{BOLD}Cumulative {unit}{RESET}",
                    f"{MAGENTA}Total +{earn['total_grc']:,.2f} {unit}{RESET}",
                    border_color=brd,
                    bg_ansi=bg,
                    accent_color=acc,
                ))
                for cl in render_area_chart(
                    earn["cumulative_vals"],
                    earn["labels"],
                    width=inner,
                    height=bot_chart_h,
                    gradient="purple",
                    use_braille=braille,
                    truecolor=tc,
                ):
                    lines.append(box_row(cl, w, border_color=brd, bg_ansi=bg))
                lines.append(box_bottom(w, border_color=brd, bg_ansi=bg))
            else:
                chart_h = max(5, body_budget - (4 if kpi2 else 3))
                show_cum = not earn_split
                title_t = f"{BOLD}1: Cumulative {unit}{RESET}" if show_cum else f"{BOLD}1: Earnings (PoS + POR){RESET}"
                r_leg = loading_badge or (f"{GRAY}[c] Bars{RESET}" if show_cum else f"{BRIGHT_CYAN}■ PoS{RESET} {BRIGHT_YELLOW}■ POR{RESET} {GRAY}[c] Cum{RESET}")
                lines.append(titled_box_top(w, title_t, r_leg, border_color=brd, bg_ansi=bg, accent_color=acc))
                lines.append(box_row(kpi1, w, border_color=brd, bg_ansi=bg))
                if kpi2:
                    lines.append(box_row(kpi2, w, border_color=brd, bg_ansi=bg))
                chart_lines = (
                    render_area_chart(earn["cumulative_vals"], earn["labels"], width=inner, height=chart_h, gradient="purple", use_braille=braille, truecolor=tc)
                    if show_cum
                    else render_vertical_stacked_bars(earn["labels"], earn["stake_vals"], earn["por_vals"], width=inner, height=chart_h, bottom_grad="cyan", top_grad="amber", truecolor=tc)
                )
                for cl in chart_lines:
                    lines.append(box_row(cl, w, border_color=brd, bg_ansi=bg))
                lines.append(box_bottom(w, border_color=brd, bg_ansi=bg))

        elif view == "2":
            freq = analytics.build_stake_frequency(
                bundle["txs"], days=days, expected_time_sec=bundle.get("expected_time"), block_rewards=b_rew
            )
            chart_h = max(5, body_budget - 3)
            kpi = (
                f"Stakes: {BRIGHT_GREEN}{freq['total_stakes']}{RESET}  │  "
                f"Avg: {BRIGHT_CYAN}{freq['avg_interval_str']}{RESET}  │  "
                f"Med: {BRIGHT_WHITE}{freq['median_interval_str']}{RESET}  │  "
                f"Min/Max: {freq['min_interval_str']}/{freq['max_interval_str']}  │  "
                f"Daemon Est: {BRIGHT_YELLOW}{freq['expected_time_str']}{RESET}"
            )
            lines.append(titled_box_top(w, f"{BOLD}2: Staking Frequency ({freq['granularity']}){RESET}", loading_badge, border_color=brd, bg_ansi=bg, accent_color=acc))
            lines.append(box_row(kpi, w, border_color=brd, bg_ansi=bg))
            for cl in render_vertical_stacked_bars(
                freq["labels"],
                freq["counts"],
                None,
                width=inner,
                height=chart_h,
                bottom_grad="green",
                truecolor=tc,
                show_counts=(len(freq["counts"]) <= 14),
            ):
                lines.append(box_row(cl, w, border_color=brd, bg_ansi=bg))
            lines.append(box_bottom(w, border_color=brd, bg_ansi=bg))

        elif view == "3":
            uh = analytics.build_utxo_histogram(bundle["utxos"], staking_info=bundle.get("staking_info"))
            us = uh["summary"]
            hl = uh["health"]
            chart_h = max(5, body_budget - 5)
            kpi1 = (
                f"UTXOs: {BRIGHT_WHITE}{us['total_count']}{RESET} ({us['total_grc']:,.2f} {unit})  │  "
                f"{BRIGHT_GREEN}Active >16h: {hl['mature_pct']:.1f}% ({us['mature_count']}){RESET}  │  "
                f"{BRIGHT_YELLOW}Cooldown: {hl['immature_pct']:.1f}% (Next: {hl['next_mature_str']}){RESET}"
            )
            kpi2 = f"Avg UTXO: {hl['avg_utxo_grc']:,.1f} {unit}  │  Health: {BRIGHT_CYAN}{hl['health_note']}{RESET}"
            r_leg = loading_badge or f"{BRIGHT_GREEN}■ Mature{RESET}  {BRIGHT_YELLOW}■ Immature{RESET}"
            lines.append(titled_box_top(w, f"{BOLD}3: UTXOs & Staking Health{RESET}", r_leg, border_color=brd, bg_ansi=bg, accent_color=acc))
            lines.append(box_row(kpi1, w, border_color=brd, bg_ansi=bg))
            lines.append(box_row(kpi2, w, border_color=brd, bg_ansi=bg))
            b_labels = [b["label"] for b in uh["buckets"]]
            b_mat = [b["mature_count"] for b in uh["buckets"]]
            b_imm = [b["immature_count"] for b in uh["buckets"]]
            for cl in render_vertical_stacked_bars(
                b_labels,
                b_mat,
                b_imm,
                width=inner,
                height=chart_h,
                bottom_grad="green",
                top_grad="amber",
                truecolor=tc,
                show_counts=True,
            ):
                lines.append(box_row(cl, w, border_color=brd, bg_ansi=bg))
            summary_row = "  ".join(
                f"{GRAY}{b['label']}:{RESET} {BRIGHT_WHITE}{b['total_grc']:,.0f}{RESET}"
                for b in uh["buckets"]
            )
            lines.append(box_row(summary_row, w, border_color=brd, bg_ansi=bg))
            lines.append(box_bottom(w, border_color=brd, bg_ansi=bg))

        elif view == "4":
            trends = analytics.build_chain_trends(
                bundle.get("superblocks") or [],
                bundle.get("block_samples") or [],
                days=days,
            )
            tkey, tlbl, tgrad = _TREND_DEFS[trend_idx]
            ser = trends.get(tkey) or {}
            chart_h = max(5, body_budget - 3)
            r_info = loading_badge or f"{GRAY}[m] switch metric ({trend_idx + 1}/{len(_TREND_DEFS)}){RESET}"
            lines.append(titled_box_top(w, f"{BOLD}4: {tlbl}{RESET}", r_info, border_color=brd, bg_ansi=bg, accent_color=acc))
            if ser.get("count", 0) < 2:
                msg = (
                    "No CPID magnitude in recent superblocks (Investor mode or inactive beacon) — press [m] for Network Difficulty."
                    if tkey == "cpid_magnitude"
                    else "Not enough on-chain samples available for this timeframe."
                )
                lines.append(box_row(f"{GRAY}{msg}{RESET}", w, border_color=brd, bg_ansi=bg))
                for _ in range(chart_h):
                    lines.append(box_row("", w, border_color=brd, bg_ansi=bg))
            else:
                kpi = (
                    f"Samples: {BRIGHT_WHITE}{ser['count']}{RESET}  │  "
                    f"Latest: {BRIGHT_CYAN}{ser['latest']:,.4f}{RESET}  │  "
                    f"Avg: {ser['avg']:,.4f}  │  "
                    f"Min: {ser['min']:,.4f}  │  Max: {BRIGHT_GREEN}{ser['max']:,.4f}{RESET}"
                )
                lines.append(box_row(kpi, w, border_color=brd, bg_ansi=bg))
                for cl in render_area_chart(
                    ser["values"],
                    ser["labels"],
                    width=inner,
                    height=chart_h,
                    gradient=tgrad,
                    use_braille=braille,
                    truecolor=tc,
                ):
                    lines.append(box_row(cl, w, border_color=brd, bg_ansi=bg))
            lines.append(box_bottom(w, border_color=brd, bg_ansi=bg))

        else:  # view == "5"
            if tab5_mode == "projects":
                pd = analytics.build_project_breakdown(
                    bundle.get("explain_magnitude") or [],
                    magnitude_unit=proj.get("magnitude_unit", 0.0),
                )
                r_info = loading_badge or f"{BRIGHT_CYAN}[Projects]{RESET} {GRAY}Net Traffic  ([v]){RESET}"
                lines.append(titled_box_top(w, f"{BOLD}5: BOINC Projects Breakdown{RESET}", r_info, border_color=brd, bg_ansi=bg, accent_color=acc))
                kpi = (
                    f"Projects: {BRIGHT_WHITE}{len(pd['projects'])}{RESET}  │  "
                    f"Total Mag: {BRIGHT_CYAN}{pd['total_magnitude']:,.2f}{RESET}  │  "
                    f"Mag Unit: {pd['magnitude_unit']:.4f}  │  "
                    f"Est. POR: {BRIGHT_GREEN}+{pd['total_daily_grc']:,.2f} {unit}/d{RESET} (+{pd['total_monthly_grc']:,.1f}/mo)"
                )
                lines.append(box_row(kpi, w, border_color=brd, bg_ansi=bg))
                avail = max(4, body_budget - 3)
                bar_lines = render_project_bars(pd, unit, width=inner, max_rows=avail, truecolor=tc)
                for i in range(avail):
                    lines.append(box_row(bar_lines[i] if i < len(bar_lines) else "", w, border_color=brd, bg_ansi=bg))
                lines.append(box_bottom(w, border_color=brd, bg_ansi=bg))
            else:
                tr = bundle.get("traffic") or []
                last = tr[-1] if tr else {"rx_kbs": 0.0, "tx_kbs": 0.0}
                r_info = f"{GRAY}Projects{RESET} {BRIGHT_CYAN}[LIVE Net • 3s]{RESET} {GRAY}([v]){RESET}"
                lines.append(titled_box_top(w, f"{BOLD}5: Live Network Traffic{RESET}", r_info, border_color=brd, bg_ansi=bg, accent_color=acc))
                kpi = (
                    f"↓ RX: {BRIGHT_CYAN}{last['rx_kbs']:.2f} KB/s{RESET}  "
                    f"(Total {gridcoin_rpc.fmt_bytes(bundle['bytes_recv'])})  │  "
                    f"↑ TX: {BRIGHT_YELLOW}{last['tx_kbs']:.2f} KB/s{RESET}  "
                    f"(Total {gridcoin_rpc.fmt_bytes(bundle['bytes_sent'])})"
                )
                lines.append(box_row(kpi, w, border_color=brd, bg_ansi=bg))
                chart_h = max(5, body_budget - 3)
                for cl in render_mirror_traffic(tr, width=inner, height=chart_h, use_braille=braille, truecolor=tc):
                    lines.append(box_row(cl, w, border_color=brd, bg_ansi=bg))
                lines.append(box_bottom(w, border_color=brd, bg_ansi=bg))

    # Footer shortcut bar (last row)
    extra_hint = " [c]Split" if view == "1" else (" [m]Metric" if view == "4" else (" [v]Proj/Net" if view == "5" else ""))
    footer = (
        f"{GRAY}[1-5/←→] Tab  [7]7d [8]30d [9]90d [0/a]All{extra_hint}  "
        f"[g] {'Blocks' if braille else 'Braille'}  [r] Refresh  [q/Esc] Back{RESET}"
    )
    lines.append(truncate_ansi(" " + footer, w))
    return lines, hitboxes


# ---------------------------------------------------------------------------
# Raw-Mode Non-Blocking Key / SGR Mouse Reader & Interactive Event Loop
# ---------------------------------------------------------------------------

def _read_chart_key(timeout=0.12):
    """Read single key / arrow / SGR mouse click in raw mode without blocking."""
    if not sys.stdin.isatty():
        return None
    fd = sys.stdin.fileno()
    r, _, _ = select.select([fd], [], [], timeout)
    if not r:
        return None
    ch = os.read(fd, 1)
    if not ch:
        return None
    if ch in (b"\x03", b"q", b"Q"):
        return ("QUIT", None)
    if ch == b"\t":
        return ("NEXT_TAB", None)
    if ch == b"\x1b":
        seq = b""
        while True:
            r2, _, _ = select.select([fd], [], [], 0.02)
            if not r2:
                break
            nxt = os.read(fd, 1)
            if not nxt:
                break
            seq += nxt
            if len(seq) >= 24 or (len(seq) >= 2 and seq[-1:] in (b"A", b"B", b"C", b"D", b"M", b"m", b"~", b"Z")):
                break
        if not seq:
            return ("QUIT", None)
        if seq == b"[C":
            return ("NEXT_TAB", None)
        if seq in (b"[D", b"[Z"):
            return ("PREV_TAB", None)
        if seq.startswith(b"[<"):
            m = re.match(rb"^\[<(\d+);(\d+);(\d+)([Mm])$", seq)
            if m and int(m.group(1)) == 0 and m.group(4) == b"M":
                return ("CLICK", (int(m.group(2)), int(m.group(3))))
        return None

    try:
        c = ch.decode("utf-8", errors="ignore").lower()
    except Exception:
        return None

    if c in ("1", "2", "3", "4", "5"):
        return ("VIEW", c)
    if c == "7":
        return ("TF", "7d")
    if c == "8":
        return ("TF", "30d")
    if c == "9":
        return ("TF", "90d")
    if c in ("0", "a"):
        return ("TF", "all")
    if c == "m":
        return ("CYCLE_METRIC", None)
    if c == "v":
        return ("TOGGLE_TAB5", None)
    if c == "g":
        return ("TOGGLE_BRAILLE", None)
    if c == "c":
        return ("TOGGLE_SPLIT", None)
    if c == "r":
        return ("REFRESH", None)
    return None


def run_btop_charts(node_cfg, cfg=None, summary=None):
    """Run flicker-free raw-mode btop-style Statistics & Analytics viewer."""
    lock = threading.Lock()
    state = {
        "view": "1",
        "tf": "30d",
        "trend_idx": 0,
        "trend_auto": False,
        "tab5_mode": "projects",
        "earn_split": True,
        "use_braille": not is_linux_console(),
        "loading": False,
        "err": "",
        "bundle": None,
        "seq": 0,
        "dirty": True,
    }
    stop_evt = threading.Event()
    last_traffic_ts = 0.0
    traffic_inflight = False

    def trigger_load(tf_key):
        with lock:
            state["seq"] += 1
            seq = state["seq"]
            state["loading"] = True
            state["err"] = ""
            state["dirty"] = True
        days = analytics.TIMEFRAME_DAYS.get(tf_key)

        def _worker():
            bundle, err = analytics.fetch_analytics_bundle(node_cfg, days=days, tx_limit=2000)
            with lock:
                if state["seq"] != seq:
                    return
                state["loading"] = False
                if err or not bundle:
                    state["err"] = err or "Unable to fetch on-chain analytics."
                else:
                    state["bundle"] = bundle
                    state["err"] = ""
                    if not state["trend_auto"]:
                        state["trend_auto"] = True
                        tr = analytics.build_chain_trends(
                            bundle.get("superblocks") or [],
                            bundle.get("block_samples") or [],
                            days=days,
                        )
                        if not tr.get("has_cpid_magnitude"):
                            state["trend_idx"] = 1
                state["dirty"] = True

        threading.Thread(target=_worker, name="gridcoin-tui-charts", daemon=True).start()

    def trigger_traffic_sample():
        nonlocal traffic_inflight
        with lock:
            if traffic_inflight or not state["bundle"]:
                return
            traffic_inflight = True
            chain = state["bundle"].get("chain") or "main"

        def _tworker():
            nonlocal traffic_inflight
            try:
                nt = gridcoin_rpc.rpc_call(node_cfg, "getnettotals", [], timeout=4.0)
                if isinstance(nt, dict):
                    nkey = analytics.node_metrics_key(node_cfg, chain=chain)
                    samples = analytics.record_traffic_sample(
                        nkey, nt.get("totalbytesrecv", 0), nt.get("totalbytessent", 0)
                    )
                    with lock:
                        if state["bundle"]:
                            state["bundle"]["bytes_recv"] = int(nt.get("totalbytesrecv") or 0)
                            state["bundle"]["bytes_sent"] = int(nt.get("totalbytessent") or 0)
                            state["bundle"]["traffic"] = samples
                            state["dirty"] = True
            except Exception:
                pass
            finally:
                with lock:
                    traffic_inflight = False

        threading.Thread(target=_tworker, name="gridcoin-tui-traffic", daemon=True).start()

    trigger_load(state["tf"])
    last_frame = ""
    last_size = (0, 0)
    hitboxes = []

    try:
        while not stop_evt.is_set():
            cur_size = get_terminal_size()
            now_m = time.monotonic()

            with lock:
                in_live_net = (state["view"] == "5" and state["tab5_mode"] == "traffic" and state["bundle"] is not None)
                need_draw = state["dirty"] or (cur_size != last_size)
                if need_draw:
                    st_copy = dict(state)
                    b_copy = state["bundle"]
                    state["dirty"] = False
                else:
                    st_copy = None
                    b_copy = None

            if in_live_net and (now_m - last_traffic_ts) >= 3.0:
                last_traffic_ts = now_m
                trigger_traffic_sample()

            if st_copy is not None:
                lines, hitboxes = build_charts_frame(
                    node_cfg,
                    cfg,
                    b_copy,
                    st_copy,
                    width=cur_size[0],
                    height=cur_size[1],
                    use_braille=st_copy["use_braille"],
                )
                frame = "\033[H" + "\n".join(f"{ln}\033[K" for ln in lines) + "\033[J"
                if frame != last_frame:
                    sys.stdout.write(frame)
                    sys.stdout.flush()
                    last_frame = frame
                last_size = cur_size

            ev = _read_chart_key(timeout=0.12)
            if not ev:
                continue
            kind, arg = ev

            if kind == "CLICK":
                cx, cy = arg
                for hy, x1, x2, hact in hitboxes:
                    if cy == hy and x1 <= cx <= x2:
                        kind, arg = hact
                        break
                else:
                    continue

            if kind == "QUIT":
                break
            elif kind == "VIEW":
                with lock:
                    if state["view"] != arg:
                        state["view"] = arg
                        state["dirty"] = True
            elif kind == "NEXT_TAB":
                with lock:
                    idx = (int(state["view"]) % 5) + 1
                    state["view"] = str(idx)
                    state["dirty"] = True
            elif kind == "PREV_TAB":
                with lock:
                    idx = ((int(state["view"]) - 2) % 5) + 1
                    state["view"] = str(idx)
                    state["dirty"] = True
            elif kind == "TF":
                reload_tf = None
                with lock:
                    if state["tf"] != arg:
                        state["tf"] = arg
                        reload_tf = arg
                        state["dirty"] = True
                if reload_tf:
                    trigger_load(reload_tf)
            elif kind == "CYCLE_METRIC":
                with lock:
                    state["trend_idx"] = (state["trend_idx"] + 1) % len(_TREND_DEFS)
                    state["dirty"] = True
            elif kind == "TOGGLE_TAB5":
                with lock:
                    state["tab5_mode"] = "traffic" if state["tab5_mode"] == "projects" else "projects"
                    state["dirty"] = True
            elif kind == "TOGGLE_BRAILLE":
                with lock:
                    state["use_braille"] = not state["use_braille"]
                    state["dirty"] = True
            elif kind == "TOGGLE_SPLIT":
                with lock:
                    state["earn_split"] = not state["earn_split"]
                    state["dirty"] = True
            elif kind == "REFRESH":
                with lock:
                    cur_tf = state["tf"]
                trigger_load(cur_tf)
    finally:
        stop_evt.set()
