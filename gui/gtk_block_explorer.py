"""GTK 4 Arbitrary Block Explorer, CPID Inspector, Decoded Tx & Superblock Analysis dialogs."""

import json
import math
import re
import threading
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from core import block_explorer, gridcoin_rpc
from core.version import open_url
from gui.gtk_charts import _CairoChartCanvas, _draw_empty, _draw_tooltip, _fmt_short_num
from gui.gtk_theme import clear_box, scale_dialog_size, style_dialog_window


def _attach_escape(win):
    kc = Gtk.EventControllerKey()
    kc.connect("key-pressed", lambda _c, kv, _kc, _st: (win.close(), True)[1] if kv == Gdk.KEY_Escape else False)
    win.add_controller(kc)


def _copy_clipboard(text):
    disp = Gdk.Display.get_default()
    if disp is not None:
        disp.get_clipboard().set(str(text))


def _fmt_delta(val, is_float=False):
    if val is None:
        return "-", "muted"
    if is_float:
        if val > 0.005:
            return f"+{val:.2f}", "status-ok"
        if val < -0.005:
            return f"{val:.2f}", "status-err"
        return "0.00", "muted"
    iv = int(val)
    if iv > 0:
        return f"+{iv:,}", "status-ok"
    if iv < 0:
        return f"{iv:,}", "status-err"
    return "0", "muted"


def _make_lbl(text, xalign=0.0, css=None, ellipsize=False, hexpand=False, min_width=None, tooltip=None, selectable=False):
    lbl = Gtk.Label(label=str(text), xalign=xalign, hexpand=hexpand, selectable=selectable)
    if ellipsize:
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
    if min_width:
        lbl.set_size_request(min_width, -1)
    if css:
        for c in (css if isinstance(css, (list, tuple)) else (css,)):
            lbl.add_css_class(c)
    if tooltip:
        lbl.set_tooltip_text(str(tooltip))
    return lbl


def _fmt_maybe_ts(val):
    if isinstance(val, (int, float)) and val > 1_000_000_000:
        return gridcoin_rpc.fmt_timestamp(int(val))
    s = str(val or "").strip()
    if s.isdigit() and int(s) > 1_000_000_000:
        return gridcoin_rpc.fmt_timestamp(int(s))
    return s or "-"


_PIE_PALETTE = (
    (0.00, 0.84, 1.00),  # cyan
    (0.22, 0.90, 0.55),  # emerald
    (0.72, 0.54, 1.00),  # violet
    (1.00, 0.78, 0.24),  # amber
    (1.00, 0.44, 0.52),  # coral
    (0.32, 0.68, 1.00),  # sky blue
    (0.68, 0.94, 0.30),  # lime
    (1.00, 0.56, 0.26),  # orange
    (0.20, 0.84, 0.80),  # teal
    (0.94, 0.48, 0.86),  # magenta
)


def _draw_projects_donut_chart(cr, w, h, hx, hy, projects, total_mag):
    """Draw a Cairo donut chart + interactive hover slice + right-hand legend for BOINC projects."""
    projs = [p for p in (projects or []) if float(p.get("magnitude") or 0.0) > 0]
    if not projs or total_mag <= 0:
        _draw_empty(cr, w, h, "No active magnitude distribution to chart.")
        return

    # Keep top 9 projects individually and group any remainder into "Other"
    if len(projs) > 10:
        head = list(projs[:9])
        tail = projs[9:]
        tail_mag = sum(float(p["magnitude"]) for p in tail)
        tail_rac = sum(float(p.get("rac") or 0.0) for p in tail)
        tail_sh = sum(float(p.get("share_pct") or 0.0) for p in tail)
        slices = head + [{"project": f"Other ({len(tail)} projects)", "magnitude": tail_mag, "rac": tail_rac, "share_pct": tail_sh}]
    else:
        slices = list(projs)

    # Geometry: donut on left ~42% of width, legend on right
    cx = min(w * 0.26, max(96.0, h * 0.52))
    cy = h * 0.50
    outer_r = max(36.0, min(cy - 14.0, cx - 18.0))
    inner_r = outer_r * 0.56

    # Build angular ranges starting at 12 o'clock (-pi/2)
    arcs = []
    ang = -math.pi / 2.0
    for idx, p in enumerate(slices):
        frac = max(0.0, float(p["magnitude"]) / float(total_mag))
        sweep = frac * 2.0 * math.pi
        arcs.append((idx, ang, ang + sweep, p, _PIE_PALETTE[idx % len(_PIE_PALETTE)]))
        ang += sweep

    # Legend geometry computed early so hovering a legend row also pops out its slice
    leg_x = cx + outer_r + 28.0
    leg_avail = max(120.0, w - leg_x - 14.0)
    row_h = min(21.0, max(15.0, (h - 24.0) / max(1, len(slices))))
    start_y = max(14.0, (h - row_h * len(slices)) * 0.5)

    # Determine hovered slice (either on donut ring or on legend row)
    hovered_idx = None
    if hx is not None and hy is not None:
        dx = hx - cx
        dy = hy - cy
        dist = math.hypot(dx, dy)
        if inner_r * 0.85 <= dist <= outer_r + 10.0:
            a = math.atan2(dy, dx)
            if a < -math.pi / 2.0:
                a += 2.0 * math.pi
            for idx, a0, a1, _p, _rgb in arcs:
                if a0 <= a <= a1:
                    hovered_idx = idx
                    break
        elif leg_x - 4.0 <= hx <= w - 8.0 and start_y <= hy <= start_y + row_h * len(slices):
            li = int((hy - start_y) // row_h)
            if 0 <= li < len(slices):
                hovered_idx = li

    # Draw donut slices
    for idx, a0, a1, p, (r, g, b) in arcs:
        if a1 - a0 < 1e-4:
            continue
        mid = (a0 + a1) * 0.5
        pop = 5.0 if idx == hovered_idx else 0.0
        scx = cx + math.cos(mid) * pop
        scy = cy + math.sin(mid) * pop

        cr.new_sub_path()
        cr.arc(scx, scy, outer_r, a0, a1)
        cr.arc_negative(scx, scy, inner_r, a1, a0)
        cr.close_path()
        cr.set_source_rgba(r, g, b, 1.0 if idx == hovered_idx else 0.88)
        cr.fill_preserve()
        cr.set_source_rgba(0.04, 0.07, 0.12, 0.90)
        cr.set_line_width(1.5)
        cr.stroke()

    # Center hole readout (hovered slice or total)
    cr.select_font_face("Monospace", 0, 1)
    if hovered_idx is not None:
        hp = slices[hovered_idx]
        top_txt = f"{float(hp.get('share_pct') or 0.0):.1f}%"
        sub_txt = f"{float(hp['magnitude']):.1f} mag"
    else:
        top_txt = f"{float(total_mag):.1f}"
        sub_txt = f"TOTAL MAG ({len(projs)})"

    cr.set_font_size(15)
    ext1 = cr.text_extents(top_txt)
    cr.set_source_rgba(0.95, 0.98, 1.0, 1.0)
    cr.move_to(cx - ext1.width / 2.0, cy + 2.0)
    cr.show_text(top_txt)

    cr.select_font_face("Sans", 0, 0)
    cr.set_font_size(9.5)
    ext2 = cr.text_extents(sub_txt)
    cr.set_source_rgba(0.70, 0.80, 0.90, 0.85)
    cr.move_to(cx - ext2.width / 2.0, cy + 16.0)
    cr.show_text(sub_txt)

    # Right-hand legend
    cr.select_font_face("Monospace", 0, 0)
    cr.set_font_size(10.5)
    for idx, _a0, _a1, p, (r, g, b) in arcs:
        ry = start_y + idx * row_h
        is_h = idx == hovered_idx
        if is_h:
            cr.set_source_rgba(r, g, b, 0.16)
            cr.rectangle(leg_x - 4.0, ry, leg_avail + 4.0, row_h - 1.0)
            cr.fill()
        cr.set_source_rgba(r, g, b, 1.0)
        cr.rectangle(leg_x, ry + (row_h - 10.0) * 0.5, 10.0, 10.0)
        cr.fill()

        pct_txt = f"{float(p.get('share_pct') or 0.0):5.1f}%  ({float(p['magnitude']):.1f})"
        pext = cr.text_extents(pct_txt)
        name_max_px = max(40.0, leg_avail - pext.width - 24.0)
        pname = str(p["project"])
        while len(pname) > 4 and cr.text_extents(pname).width > name_max_px:
            pname = pname[:-2] + "…"

        cr.set_source_rgba(0.96, 0.98, 1.0, 1.0) if is_h else cr.set_source_rgba(0.84, 0.90, 0.96, 0.92)
        cr.move_to(leg_x + 16.0, ry + row_h * 0.68)
        cr.show_text(pname)

        cr.set_source_rgba(r, g, b, 0.98) if is_h else cr.set_source_rgba(0.72, 0.80, 0.88, 0.88)
        cr.move_to(leg_x + leg_avail - pext.width, ry + row_h * 0.68)
        cr.show_text(pct_txt)

    # Hover tooltip when cursor is over a slice
    if hovered_idx is not None and hx is not None and hy is not None:
        hp = slices[hovered_idx]
        lines = [
            str(hp["project"]),
            f"Magnitude: {float(hp['magnitude']):.2f} ({float(hp.get('share_pct') or 0.0):.1f}%)",
            f"RAC: {float(hp.get('rac') or 0.0):,.1f}",
        ]
        _draw_tooltip(cr, w, h, hx, hy, lines)


def _draw_trend_line_chart(
    cr,
    w,
    h,
    hx,
    hy,
    points,
    trend,
    value_label="Value",
    unit="",
    line_rgb=(0.0, 0.84, 1.0),
    ref_lines=None,
):
    """Draw a zoomed Cairo line + area chart with a dashed OLS linear-regression trend line.

    `points`: list of dicts `{label, full_label, value, delta}` in chronological order.
    `ref_lines`: optional list of `(y_val, label, (r, g, b))`.
    """
    if not points:
        _draw_empty(cr, w, h, "No historical data points available for chart.")
        return

    left, right, top, bottom = 64.0, 22.0, 26.0, 38.0
    plot_w = max(40.0, w - left - right)
    plot_h = max(40.0, h - top - bottom)

    vals = [float(p["value"]) for p in points]
    t_pts = list((trend or {}).get("trend_points") or [])
    all_y = list(vals) + [float(v) for v in t_pts]
    for rv, _rl, _rc in (ref_lines or ()):
        all_y.append(float(rv))

    lo_raw = min(all_y)
    hi_raw = max(all_y)
    span = hi_raw - lo_raw
    if span < 1e-6:
        pad = max(1.0, abs(hi_raw) * 0.12)
        y_min = max(0.0, lo_raw - pad)
        y_max = hi_raw + pad
    else:
        y_min = max(0.0, lo_raw - span * 0.14)
        y_max = hi_raw + span * 0.14
    y_span = max(1e-6, y_max - y_min)

    def _to_x(i):
        if len(points) == 1:
            return left + plot_w * 0.5
        return left + (i / float(len(points) - 1)) * plot_w

    def _to_y(v):
        return top + plot_h * (1.0 - (float(v) - y_min) / y_span)

    # Horizontal grid + Y labels
    cr.select_font_face("Monospace", 0, 0)
    cr.set_font_size(10)
    steps = 4
    for i in range(steps + 1):
        frac = i / float(steps)
        yv = y_min + y_span * frac
        py = top + plot_h * (1.0 - frac)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.09 if i > 0 else 0.25)
        cr.set_line_width(1.0)
        cr.move_to(left, py)
        cr.line_to(left + plot_w, py)
        cr.stroke()
        lbl = _fmt_short_num(yv)
        ext = cr.text_extents(lbl)
        cr.set_source_rgba(0.72, 0.80, 0.88, 0.85)
        cr.move_to(max(4.0, left - ext.width - 8.0), py + 4.0)
        cr.show_text(lbl)

    # Optional horizontal reference lines (e.g., 24h target / 28h late threshold)
    for rv, rlbl, (rr, rg, rb) in (ref_lines or ()):
        ry = _to_y(rv)
        if top <= ry <= top + plot_h:
            cr.save()
            cr.set_dash([4.0, 4.0])
            cr.set_source_rgba(rr, rg, rb, 0.65)
            cr.set_line_width(1.2)
            cr.move_to(left, ry)
            cr.line_to(left + plot_w, ry)
            cr.stroke()
            cr.restore()
            cr.set_source_rgba(rr, rg, rb, 0.88)
            cr.move_to(left + 6.0, max(top + 11.0, ry - 4.0))
            cr.show_text(rlbl)

    # Area fill under main series
    r, g, b = line_rgb
    coords = [(_to_x(i), _to_y(vals[i])) for i in range(len(points))]
    if len(coords) >= 2:
        cr.move_to(coords[0][0], top + plot_h)
        for px, py in coords:
            cr.line_to(px, py)
        cr.line_to(coords[-1][0], top + plot_h)
        cr.close_path()
        cr.set_source_rgba(r, g, b, 0.16)
        cr.fill()

        # Main series polyline
        cr.set_source_rgba(r, g, b, 0.96)
        cr.set_line_width(2.2)
        cr.move_to(*coords[0])
        for px, py in coords[1:]:
            cr.line_to(px, py)
        cr.stroke()

    # Data dots
    for px, py in coords:
        cr.set_source_rgba(r, g, b, 1.0)
        cr.arc(px, py, 3.0 if len(coords) <= 40 else 2.0, 0, 6.2831853)
        cr.fill()

    # Dashed OLS linear-regression trend line
    if len(t_pts) == len(points) and len(t_pts) >= 2:
        tdir = (trend or {}).get("direction", "flat")
        tr_rgb = (0.25, 0.92, 0.50) if tdir == "rising" else ((1.0, 0.42, 0.42) if tdir == "falling" else (1.0, 0.78, 0.25))
        cr.save()
        cr.set_dash([7.0, 5.0])
        cr.set_source_rgba(*tr_rgb, 0.92)
        cr.set_line_width(2.0)
        cr.move_to(_to_x(0), _to_y(t_pts[0]))
        cr.line_to(_to_x(len(t_pts) - 1), _to_y(t_pts[-1]))
        cr.stroke()
        cr.restore()

    # Legend top-right
    cr.select_font_face("Monospace", 0, 0)
    cr.set_font_size(10)
    leg_txt = f"● {value_label}    --- Linear Trend"
    lext = cr.text_extents(leg_txt)
    cr.set_source_rgba(0.80, 0.88, 0.95, 0.85)
    cr.move_to(max(left, left + plot_w - lext.width), 16.0)
    cr.show_text(leg_txt)

    # X-axis labels
    max_ticks = max(2, min(7, int(plot_w // 85)))
    n = len(points)
    idxs = list(range(n)) if n <= max_ticks else sorted({int(round(i * (n - 1) / float(max_ticks - 1))) for i in range(max_ticks)})
    cr.set_source_rgba(0.72, 0.80, 0.88, 0.85)
    for idx in idxs:
        lbl = str(points[idx].get("label") or "")[:10]
        ext = cr.text_extents(lbl)
        px = max(left, min(left + plot_w - ext.width, _to_x(idx) - ext.width / 2.0))
        cr.move_to(px, top + plot_h + 18.0)
        cr.show_text(lbl)

    # Interactive hover crosshair & tooltip
    if hx is not None and left <= hx <= left + plot_w and top <= (hy or 0) <= top + plot_h:
        nearest = min(range(len(coords)), key=lambda i: abs(coords[i][0] - hx))
        nx, ny = coords[nearest]
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.30)
        cr.set_line_width(1.0)
        cr.move_to(nx, top)
        cr.line_to(nx, top + plot_h)
        cr.stroke()
        cr.set_source_rgba(1.0, 1.0, 1.0, 1.0)
        cr.arc(nx, ny, 4.8, 0, 6.2831853)
        cr.fill()

        p = points[nearest]
        u_s = f" {unit}" if unit else ""
        lines = [
            str(p.get("full_label") or p.get("label") or ""),
            f"{value_label}: {vals[nearest]:,.2f}{u_s}",
        ]
        if p.get("delta") is not None:
            lines.append(f"Step Δ: {float(p['delta']):+.2f}{u_s}")
        if nearest < len(t_pts):
            lines.append(f"Trend fit: {t_pts[nearest]:,.2f}{u_s}")
        _draw_tooltip(cr, w, h, nx, ny, lines)


class DecodedTxDialog(Gtk.Window):
    """Inspect a decoded Gridcoin transaction (inputs, outputs, Gridcoin contracts & Raw JSON)."""

    def __init__(self, parent, tx_summary, is_testnet=False, on_open_block=None, on_open_cpid=None):
        w, h = scale_dialog_size(parent, 820, 580)
        tid_s = tx_summary.get("txid_short") or str(tx_summary.get("txid") or "")[:16]
        super().__init__(
            title=f"Transaction {tid_s} — {tx_summary.get('kind', 'Tx')}",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        unit = "tGRC" if is_testnet else "GRC"
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(14)
        self.set_child(root)

        nb = Gtk.Notebook(vexpand=True)
        root.append(nb)

        # Tab 1: Decoded Summary + Contracts + Outputs
        sc_det = Gtk.ScrolledWindow(vexpand=True)
        det_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(det_box, f"set_margin_{m}")(10)

        c1 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        c1.add_css_class("card-box")
        c1.append(_make_lbl("TRANSACTION SUMMARY", css="section-title"))
        g1 = Gtk.Grid(column_spacing=16, row_spacing=5)
        rows = [
            ("TxID", tx_summary.get("txid") or "-", "mono"),
            ("Type", tx_summary.get("kind") or "Transfer", "accent"),
            ("Time", _fmt_maybe_ts(tx_summary.get("time")), "mono"),
            ("Confirmations", f"{int(tx_summary.get('confirmations') or 0):,}", "mono"),
            ("Inputs / Outputs", f"{tx_summary.get('vin_count', 0)} in  /  {tx_summary.get('vout_count', 0)} out", "mono"),
            (f"Total Output ({unit})", f"{float(tx_summary.get('total_out') or 0.0):,.8f} {unit}", "status-ok"),
            ("Block Hash", tx_summary.get("blockhash") or "-", "mono"),
        ]
        if tx_summary.get("size"):
            rows.append(("Size", gridcoin_rpc.fmt_bytes(tx_summary["size"]), "mono"))
        for idx, (k, v, css) in enumerate(rows):
            g1.attach(_make_lbl(f"{k}:", css="muted"), 0, idx, 1, 1)
            lv = Gtk.Label(label=str(v), xalign=0, selectable=True, wrap=True, hexpand=True)
            for cls in ((css, "mono") if css != "mono" else ("mono",)):
                lv.add_css_class(cls)
            g1.attach(lv, 1, idx, 1, 1)
        c1.append(g1)
        det_box.append(c1)

        contracts = tx_summary.get("contracts") or []
        if contracts:
            c2 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            c2.add_css_class("card-box")
            c2.append(_make_lbl(f"GRIDCOIN ON-CHAIN CONTRACTS ({len(contracts)})", css="section-title"))
            for c_item in contracts:
                crow = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                crow.append(_make_lbl(f"{c_item['type']}" + (f" ({c_item['action']})" if c_item.get("action") else ""), css=("accent", "mono"), min_width=150))
                lv = Gtk.Label(label=str(c_item.get("summary") or ""), xalign=0, selectable=True, wrap=True, hexpand=True)
                lv.add_css_class("mono")
                crow.append(lv)
                c2.append(crow)
            det_box.append(c2)

        outputs = tx_summary.get("outputs") or []
        c3 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        c3.add_css_class("card-box")
        c3.append(_make_lbl(f"OUTPUTS ({len(outputs)})", css="section-title"))
        if not outputs:
            c3.append(_make_lbl("No outputs decoded.", css="muted"))
        else:
            for idx, vo in enumerate(outputs):
                orow = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                orow.add_css_class("table-row")
                if idx % 2 == 1:
                    orow.add_css_class("table-row-alt")
                orow.append(_make_lbl(f"#{vo.get('n', idx)}", xalign=1.0, css="muted", min_width=32))
                orow.append(_make_lbl(vo.get("address_display") or "-", css="mono", selectable=True, ellipsize=True, hexpand=True, tooltip=vo.get("address_display")))
                val = float(vo.get("value") or 0.0)
                orow.append(_make_lbl(f"{val:,.8f} {unit}", xalign=1.0, css=("status-ok", "mono") if val > 0 else "muted", min_width=150))
                if vo.get("addresses"):
                    btn_cp = Gtk.Button(label="📋")
                    btn_cp.add_css_class("mini-btn")
                    btn_cp.set_tooltip_text("Copy output address")
                    btn_cp.connect("clicked", lambda _b, a=vo["addresses"][0]: _copy_clipboard(a))
                    orow.append(btn_cp)
                c3.append(orow)
        det_box.append(c3)

        sc_det.set_child(det_box)
        nb.append_page(sc_det, Gtk.Label(label="Decoded Details"))

        # Tab 2: Raw JSON
        raw_text = json.dumps(tx_summary.get("raw") or tx_summary, indent=2, default=str)
        sc_raw = Gtk.ScrolledWindow(vexpand=True)
        tv = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        tv.add_css_class("log-view")
        tv.get_buffer().set_text(raw_text)
        sc_raw.set_child(tv)
        nb.append_page(sc_raw, Gtk.Label(label="Raw JSON"))

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        bhash = str(tx_summary.get("blockhash") or "").strip()
        if bhash and on_open_block:
            btn_blk = Gtk.Button(label="🧱 Open Block")
            btn_blk.connect("clicked", lambda *_: (self.close(), on_open_block(bhash)))
            btn_row.append(btn_blk)
        tx_cpids = block_explorer.extract_tx_cpids(tx_summary)
        if tx_cpids and on_open_cpid:
            btn_cp = Gtk.Button(label=f"🔬 Inspect CPID ({tx_cpids[0][:10]}…)")
            btn_cp.set_tooltip_text(f"Open CPID Inspector for {tx_cpids[0]}")
            btn_cp.connect("clicked", lambda *_, c=tx_cpids[0]: on_open_cpid(c))
            btn_row.append(btn_cp)
        btn_row.append(Gtk.Box(hexpand=True))
        btn_copy = Gtk.Button(label="📋 Copy JSON")
        btn_copy.connect("clicked", lambda *_: _copy_clipboard(raw_text))
        btn_close = Gtk.Button(label="Close")
        btn_close.add_css_class("suggested-action")
        btn_close.connect("clicked", lambda *_: self.close())
        btn_row.append(btn_copy)
        btn_row.append(btn_close)
        root.append(btn_row)


class CpidInspectorDialog(Gtk.Window):
    """Inspect ANY 32-char Gridcoin researcher CPID (beacon, BOINC projects & magnitude history)."""

    def __init__(self, parent, node_cfg, initial_cpid="", is_testnet=False, on_inspect_block_query=None, resolved_from_address=""):
        w, h = scale_dialog_size(parent, 960, 660)
        super().__init__(
            title="CPID Researcher Inspector",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._node_cfg = dict(node_cfg or {})
        self._is_testnet = bool(is_testnet)
        self._on_inspect_query = on_inspect_block_query
        self._resolved_from_address = str(resolved_from_address or "").strip()
        self._lookback = 30
        self._cur_cpid = ""
        self._req_seq = 0
        self._raw_json_text = ""

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(14)
        self.set_child(root)

        # Top Lookup Bar
        top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.e_cpid = Gtk.Entry(hexpand=True)
        self.e_cpid.set_valign(Gtk.Align.CENTER)
        self.e_cpid.set_placeholder_text("Enter 32-character researcher CPID (hex)")
        self.e_cpid.connect("activate", lambda *_: self._load_cpid(self.e_cpid.get_text()))
        self.btn_go = Gtk.Button(label="🔍 Inspect CPID")
        self.btn_go.add_css_class("suggested-action")
        self.btn_go.set_valign(Gtk.Align.CENTER)
        self.btn_go.connect("clicked", lambda *_: self._load_cpid(self.e_cpid.get_text()))
        top_bar.append(self.e_cpid)
        top_bar.append(self.btn_go)
        root.append(top_bar)

        self.lbl_status = Gtk.Label(label="Enter a 32-character CPID to inspect beacon, projects & magnitude history.", xalign=0, hexpand=True)
        self.lbl_status.set_ellipsize(Pango.EllipsizeMode.END)
        self.lbl_status.set_valign(Gtk.Align.CENTER)
        self.lbl_status.add_css_class("muted")
        root.append(self.lbl_status)

        self.nb = Gtk.Notebook(vexpand=True)
        root.append(self.nb)

        # Tab 1: Overview & Projects
        sc_ov = Gtk.ScrolledWindow(vexpand=True)
        self.ov_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(self.ov_box, f"set_margin_{m}")(10)
        sc_ov.set_child(self.ov_box)
        self.nb.append_page(sc_ov, Gtk.Label(label="Overview & Projects"))

        # Tab 2: Magnitude History (Table <-> Chart + Trend toggle)
        self._cpid_chart_points = []
        self._cpid_chart_trend = None
        hist_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        for m in ("top", "bottom", "start", "end"):
            getattr(hist_wrap, f"set_margin_{m}")(8)

        mode_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        lbl_w = Gtk.Label(label="Window:")
        lbl_w.set_valign(Gtk.Align.CENTER)
        lbl_w.add_css_class("muted")
        mode_bar.append(lbl_w)

        lb_grp = None
        for lb in block_explorer.SB_LOOKBACK_CHOICES:
            tb_lb = Gtk.ToggleButton(label=f"{lb} SBs")
            tb_lb.set_valign(Gtk.Align.CENTER)
            tb_lb.set_active(lb == self._lookback)
            if lb_grp is None:
                lb_grp = tb_lb
            else:
                tb_lb.set_group(lb_grp)
            tb_lb.connect("toggled", self._on_cpid_lb_toggled, lb)
            mode_bar.append(tb_lb)

        self.tb_cpid_table = Gtk.ToggleButton(label="📋 Table")
        self.tb_cpid_table.set_valign(Gtk.Align.CENTER)
        self.tb_cpid_table.set_active(True)
        self.tb_cpid_chart = Gtk.ToggleButton(label="📈 Chart + Trend")
        self.tb_cpid_chart.set_valign(Gtk.Align.CENTER)
        self.tb_cpid_chart.set_group(self.tb_cpid_table)
        self.tb_cpid_table.connect("toggled", self._on_cpid_hist_mode)
        self.tb_cpid_chart.connect("toggled", self._on_cpid_hist_mode)

        self.lbl_cpid_trend = Gtk.Label(label="", xalign=0, hexpand=True)
        self.lbl_cpid_trend.set_ellipsize(Pango.EllipsizeMode.END)
        self.lbl_cpid_trend.set_valign(Gtk.Align.CENTER)
        self.lbl_cpid_trend.add_css_class("mono")
        for w_m in (self.tb_cpid_table, self.tb_cpid_chart):
            mode_bar.append(w_m)
        hist_wrap.append(mode_bar)
        hist_wrap.append(self.lbl_cpid_trend)

        self.cpid_hist_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)
        table_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, vexpand=True)
        self.hist_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.hist_hdr.add_css_class("table-header-row")
        table_box.append(self.hist_hdr)
        table_box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        sc_hist = Gtk.ScrolledWindow(vexpand=True)
        self.hist_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        sc_hist.set_child(self.hist_rows)
        table_box.append(sc_hist)
        self.cpid_hist_stack.add_named(table_box, "table")

        self.cpid_canvas = _CairoChartCanvas(self._draw_cpid_chart)
        self.cpid_hist_stack.add_named(self.cpid_canvas, "chart")
        hist_wrap.append(self.cpid_hist_stack)

        self.lbl_hist_tab = Gtk.Label(label="Magnitude History")
        self.nb.append_page(hist_wrap, self.lbl_hist_tab)

        # Tab 3: Raw JSON
        sc_raw = Gtk.ScrolledWindow(vexpand=True)
        self.tv_raw = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.tv_raw.add_css_class("log-view")
        sc_raw.set_child(self.tv_raw)
        self.nb.append_page(sc_raw, Gtk.Label(label="Raw JSON"))

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_row.append(Gtk.Box(hexpand=True))
        btn_copy = Gtk.Button(label="📋 Copy JSON")
        btn_copy.connect("clicked", lambda *_: _copy_clipboard(self._raw_json_text))
        btn_close = Gtk.Button(label="Close")
        btn_close.add_css_class("suggested-action")
        btn_close.connect("clicked", lambda *_: self.close())
        btn_row.append(btn_copy)
        btn_row.append(btn_close)
        root.append(btn_row)

        if initial_cpid and str(initial_cpid).strip():
            self.e_cpid.set_text(str(initial_cpid).strip())
            self._load_cpid(str(initial_cpid).strip())
        else:
            self.e_cpid.grab_focus()

    def _set_status(self, text, css="muted"):
        for c in ("muted", "accent", "status-ok", "status-warn", "status-err"):
            self.lbl_status.remove_css_class(c)
        if css:
            self.lbl_status.add_css_class(css)
        self.lbl_status.set_text(str(text))
        self.lbl_status.set_tooltip_text(str(text))

    def _on_cpid_lb_toggled(self, btn, lb):
        if not btn.get_active() or lb == self._lookback:
            return
        self._lookback = lb
        target = self._cur_cpid or self.e_cpid.get_text().strip()
        if target:
            self._load_cpid(target)

    def _load_cpid(self, cpid_text):
        c = str(cpid_text or "").strip().lower()
        self._cur_cpid = c
        lb = self._lookback
        self._req_seq += 1
        seq = self._req_seq
        self.btn_go.set_sensitive(False)
        self._set_status(f"Querying beacon, projects & {lb}-SB history for CPID {c[:12]}…", "accent")

        def _worker():
            data, err = block_explorer.fetch_cpid_inspection(self._node_cfg, c, lookback=lb, timeout=14.0)
            GLib.idle_add(self._on_loaded, seq, data, err)

        threading.Thread(target=_worker, name="gridcoin-cpid-inspect", daemon=True).start()

    def _on_loaded(self, seq, data, err):
        if seq != self._req_seq:
            return False
        self.btn_go.set_sensitive(True)
        if err or not data:
            self._set_status(f"CPID lookup failed: {err or 'No data'}", "status-err")
            return False

        unit = "tGRC" if self._is_testnet else "GRC"
        self.set_title(f"CPID {data['cpid'][:12]}… — Mag {data['magnitude']:.2f}")
        b_st = data["beacon"]["status"]
        addr_note = f"Resolved {self._resolved_from_address} → " if self._resolved_from_address else ""
        self._set_status(
            f"{addr_note}CPID {data['cpid']}  •  Beacon: {b_st}  •  Mag: {data['magnitude']:.2f}  •  Est. {data['est_daily_grc']:,.2f} {unit}/day",
            "status-ok" if "active" in b_st.lower() else "accent",
        )
        self._render_overview(data)
        self._render_history(data)
        self._raw_json_text = json.dumps(data.get("raw") or {}, indent=2, default=str)
        self.tv_raw.get_buffer().set_text(self._raw_json_text)
        return False

    def _render_overview(self, data):
        clear_box(self.ov_box)
        unit = "tGRC" if self._is_testnet else "GRC"
        b = data["beacon"]
        d_txt, d_css = _fmt_delta(data.get("mag_window_delta"), True)

        c1 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        c1.add_css_class("card-box")
        c1.append(_make_lbl("RESEARCHER & BEACON PROFILE", css="section-title"))
        g1 = Gtk.Grid(column_spacing=18, row_spacing=5)
        rows = [
            ("CPID", data["cpid"], "accent"),
            ("Beacon Status", b["status"], "status-ok" if "active" in b["status"].lower() else "status-warn"),
            ("Beacon Address", b["address"], "mono"),
            ("Registered / Expires", f"{_fmt_maybe_ts(b['timestamp'])}  →  {_fmt_maybe_ts(b['expiration'])}", "mono"),
            ("Current Magnitude", f"{data['magnitude']:.2f}  (30-SB Δ: {d_txt})", d_css if data.get("mag_window_delta") is not None else "accent"),
            ("Window Min / Avg / Max", f"{data['mag_min']:.2f}  /  {data['mag_avg']:.2f}  /  {data['mag_max']:.2f}", "mono"),
            (f"Est. Research Earnings", f"{data['est_daily_grc']:,.2f} {unit}/day  •  {data['est_monthly_grc']:,.1f} {unit}/month  (unit {data['magnitude_unit']:.4f})", "status-ok"),
        ]
        mrc_s = data.get("mrc_summary") if isinstance(data.get("mrc_summary"), dict) else None
        if mrc_s and int(mrc_s.get("total_mrcs_paid") or 0) > 0:
            rows.append((
                "MRC Claim History",
                f"{int(mrc_s['total_mrcs_paid']):,} paid  •  Net {float(mrc_s.get('total_net_paid') or 0.0):,.2f} {unit}  •  Avg Fee {float(mrc_s.get('avg_fee_pct') or 0.0):.1f}%",
                "mono",
            ))
        for idx, (k, v, css) in enumerate(rows):
            g1.attach(_make_lbl(f"{k}:", css="muted"), 0, idx, 1, 1)
            lv = Gtk.Label(label=str(v), xalign=0, selectable=True, wrap=True, hexpand=True)
            for cls in ((css, "mono") if css != "mono" else ("mono",)):
                lv.add_css_class(cls)
            g1.attach(lv, 1, idx, 1, 1)
        c1.append(g1)
        self.ov_box.append(c1)

        projs = data.get("projects") or []
        c2 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        c2.add_css_class("card-box")
        c2.append(_make_lbl(f"BOINC PROJECTS ({len(projs)})", css="section-title"))
        if not projs:
            c2.append(_make_lbl("No project breakdown returned by explainmagnitude for this CPID.", css="muted"))
        else:
            tot_p_mag = sum(float(p.get("magnitude") or 0.0) for p in projs)
            if tot_p_mag > 0:
                pie_canvas = _CairoChartCanvas(
                    lambda cr, w, h, hx, hy, ps=list(projs), tm=tot_p_mag: _draw_projects_donut_chart(
                        cr, w, h, hx, hy, ps, tm
                    )
                )
                pie_canvas.set_content_height(215)
                pie_canvas.set_vexpand(False)
                c2.append(pie_canvas)
                c2.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

            cols = [("PROJECT", 0.0, 200, True), ("RAC", 1.0, 120, False), ("MAGNITUDE", 1.0, 100, False), ("SHARE", 1.0, 76, False)]
            sgs = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in cols]
            hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            hdr.add_css_class("table-header-row")
            for i, (t, xa, mw, hexp) in enumerate(cols):
                l = _make_lbl(t, xalign=xa, css="muted", min_width=mw, hexpand=hexp)
                sgs[i].add_widget(l)
                hdr.append(l)
            sp_h = Gtk.Label(label="")
            sp_h.set_size_request(34, -1)
            hdr.append(sp_h)
            c2.append(hdr)
            mag_u = float(data.get("magnitude_unit") or 0.25)
            for idx, p in enumerate(projs):
                r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                r.add_css_class("table-row")
                if idx % 2 == 1:
                    r.add_css_class("table-row-alt")
                vals = [
                    (p["project"], "accent" if p["magnitude"] > 0 else None),
                    (f"{p['rac']:,.1f}", ("status-ok", "mono")),
                    (f"{p['magnitude']:.2f}", ("accent", "mono")),
                    (f"{p['share_pct']:.1f}%", "mono"),
                ]
                for ci, (txt, css) in enumerate(vals):
                    _t, xa, mw, hexp = cols[ci]
                    l = _make_lbl(txt, xalign=xa, css=css, ellipsize=hexp, hexpand=hexp, min_width=mw)
                    sgs[ci].add_widget(l)
                    r.append(l)
                btn_p = Gtk.Button(label="ℹ")
                btn_p.add_css_class("mini-btn")
                btn_p.set_tooltip_text(f"Open Project Explorer for {p['project']}")
                btn_p.connect(
                    "clicked",
                    lambda _b, pn=p["project"], mu=mag_u: ProjectInspectorDialog(
                        self, self._node_cfg, project_name=pn, magnitude_unit=mu, is_testnet=self._is_testnet
                    ).present(),
                )
                r.append(btn_p)
                c2.append(r)
        self.ov_box.append(c2)

    def _on_cpid_hist_mode(self, *_):
        if self.tb_cpid_chart.get_active():
            self.cpid_hist_stack.set_visible_child_name("chart")
            self.cpid_canvas.queue_draw()
        else:
            self.cpid_hist_stack.set_visible_child_name("table")

    def _draw_cpid_chart(self, cr, w, h, hx, hy):
        _draw_trend_line_chart(
            cr,
            w,
            h,
            hx,
            hy,
            self._cpid_chart_points,
            self._cpid_chart_trend,
            value_label="Magnitude",
            unit="mag",
            line_rgb=(0.0, 0.84, 1.0),
        )

    def _render_history(self, data):
        rows = data.get("history") or []
        self.lbl_hist_tab.set_text(f"Magnitude History ({len(rows)})")

        # Update chart series (chronological: oldest -> newest) & linear trend KPI
        chron = list(reversed(rows))
        self._cpid_chart_points = [
            {
                "label": block_explorer.format_short_sb_date(r.get("date"), 0, r["height"]),
                "full_label": f"SB #{r['height']:,}  ({r.get('date') or '-'})",
                "value": float(r.get("magnitude") or 0.0),
                "delta": r.get("delta"),
            }
            for r in chron
        ]
        self._cpid_chart_trend = data.get("trend") or block_explorer.compute_linear_trend(
            [p["value"] for p in self._cpid_chart_points], step_unit="SB", unit_label="mag"
        )
        tdir = self._cpid_chart_trend.get("direction", "flat")
        for c in ("muted", "accent", "status-ok", "status-warn", "status-err"):
            self.lbl_cpid_trend.remove_css_class(c)
        self.lbl_cpid_trend.add_css_class("status-ok" if tdir == "rising" else ("status-err" if tdir == "falling" else "muted"))
        t_sum = self._cpid_chart_trend.get("summary") or ""
        self.lbl_cpid_trend.set_text(t_sum)
        self.lbl_cpid_trend.set_tooltip_text(t_sum)
        self.cpid_canvas.queue_draw()

        cols = [("HEIGHT", 1.0, 100, False), ("DATE (UTC)", 0.0, 165, True), ("MAGNITUDE", 1.0, 100, False), ("Δ", 1.0, 88, False)]
        sgs = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in cols]
        clear_box(self.hist_hdr)
        for i, (t, xa, mw, hexp) in enumerate(cols):
            l = _make_lbl(t, xalign=xa, css="muted", min_width=mw, hexpand=hexp)
            sgs[i].add_widget(l)
            self.hist_hdr.append(l)
        sp = Gtk.Label(label="")
        sp.set_size_request(34, -1)
        self.hist_hdr.append(sp)

        clear_box(self.hist_rows)
        if not rows:
            self.hist_rows.append(_make_lbl("No superblock history available.", css="muted"))
            return
        for idx, r in enumerate(rows):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")
            ds, dcss = _fmt_delta(r.get("delta"), True)
            cells = [
                (f"#{r['height']:,}", ("accent", "mono")),
                (r.get("date") or "-", "mono"),
                (f"{r['magnitude']:.2f}", ("accent", "mono")),
                (ds, (dcss, "mono")),
            ]
            for ci, (txt, css) in enumerate(cells):
                _t, xa, mw, hexp = cols[ci]
                l = _make_lbl(txt, xalign=xa, css=css, ellipsize=hexp, hexpand=hexp, min_width=mw)
                sgs[ci].add_widget(l)
                row.append(l)
            btn_i = Gtk.Button(label="ℹ")
            btn_i.add_css_class("mini-btn")
            btn_i.set_tooltip_text(f"Open superblock #{r['height']:,} in Block Explorer")
            btn_i.set_sensitive(self._on_inspect_query is not None)
            btn_i.connect("clicked", lambda _b, h=r["height"]: self._on_inspect_query(str(h)) if self._on_inspect_query else None)
            row.append(btn_i)
            self.hist_rows.append(row)


class BlockExplorerDialog(Gtk.Window):
    """Universal Explorer: Block height/hash, TxID, 32-char CPID, Date jump, Prev/Next & Decoded TXs."""

    def __init__(
        self,
        parent,
        node_cfg,
        initial_block=None,
        initial_query=None,
        is_testnet=False,
        on_open_superblock_analysis=None,
    ):
        w, h = scale_dialog_size(parent, 900, 640)
        super().__init__(
            title="Block Explorer",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        self._node_cfg = dict(node_cfg or {})
        self._is_testnet = bool(is_testnet)
        self._on_open_sb = on_open_superblock_analysis
        self._current_block = None
        self._decoded_txs_for_hash = ""
        self._decoded_txs = []
        self._raw_json_text = ""
        self._loading = False
        self._req_seq = 0
        self._tx_seq = 0

        kc = Gtk.EventControllerKey()
        kc.connect("key-pressed", self._on_key_pressed)
        self.add_controller(kc)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(14)
        self.set_child(root)

        # ---- Top Lookup & Prev/Next Bar ----
        nav_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)

        self.btn_prev = Gtk.Button(label="← Prev")
        self.btn_prev.set_valign(Gtk.Align.CENTER)
        self.btn_prev.set_tooltip_text("Load previous block (Alt+Left)")
        self.btn_prev.connect("clicked", lambda *_: self._step_block(-1))
        self.btn_prev.set_sensitive(False)

        self.btn_next = Gtk.Button(label="Next →")
        self.btn_next.set_valign(Gtk.Align.CENTER)
        self.btn_next.set_tooltip_text("Load next block (Alt+Right)")
        self.btn_next.connect("clicked", lambda *_: self._step_block(1))
        self.btn_next.set_sensitive(False)

        self.e_query = Gtk.Entry(hexpand=True)
        self.e_query.set_valign(Gtk.Align.CENTER)
        self.e_query.set_placeholder_text("Height, Hash/TxID, 32-char CPID, GRC Address, Date (YYYY-MM-DD), 'latest', or 'superblock'")
        self.e_query.connect("activate", lambda *_: self._load_query(self.e_query.get_text()))

        self.btn_go = Gtk.Button(label="🔍 Load")
        self.btn_go.add_css_class("suggested-action")
        self.btn_go.set_valign(Gtk.Align.CENTER)
        self.btn_go.connect("clicked", lambda *_: self._load_query(self.e_query.get_text()))

        self.btn_latest = Gtk.Button(label="Latest")
        self.btn_latest.set_valign(Gtk.Align.CENTER)
        self.btn_latest.set_tooltip_text("Jump to chain tip block")
        self.btn_latest.connect("clicked", lambda *_: self._load_query("latest"))

        self.btn_sb = Gtk.Button(label="Superblock")
        self.btn_sb.set_valign(Gtk.Align.CENTER)
        self.btn_sb.set_tooltip_text("Jump to latest superblock")
        self.btn_sb.connect("clicked", lambda *_: self._load_query("superblock"))

        for w_item in (self.btn_prev, self.btn_next, self.e_query, self.btn_go, self.btn_latest, self.btn_sb):
            nav_bar.append(w_item)
        root.append(nav_bar)

        # ---- Status strip (single-line ellipsized) ----
        status_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.lbl_status = Gtk.Label(label="Enter a block height, hash/TxID, CPID, GRC address, or YYYY-MM-DD date.", xalign=0, hexpand=True)
        self.lbl_status.set_ellipsize(Pango.EllipsizeMode.END)
        self.lbl_status.set_valign(Gtk.Align.CENTER)
        self.lbl_status.add_css_class("muted")

        self.btn_prev_sb = Gtk.Button(label="◀ Prev SB", visible=False)
        self.btn_prev_sb.add_css_class("mini-btn")
        self.btn_prev_sb.set_valign(Gtk.Align.CENTER)
        self.btn_prev_sb.set_tooltip_text("Jump to previous superblock")
        self.btn_prev_sb.connect("clicked", lambda *_: self._step_superblock(-1))

        self.btn_next_sb = Gtk.Button(label="Next SB ▶", visible=False)
        self.btn_next_sb.add_css_class("mini-btn")
        self.btn_next_sb.set_valign(Gtk.Align.CENTER)
        self.btn_next_sb.set_tooltip_text("Jump to next superblock")
        self.btn_next_sb.connect("clicked", lambda *_: self._step_superblock(1))

        self.btn_inspect_cpid = Gtk.Button(label="🔬 Staker CPID", visible=False)
        self.btn_inspect_cpid.add_css_class("mini-btn")
        self.btn_inspect_cpid.set_valign(Gtk.Align.CENTER)
        self.btn_inspect_cpid.set_tooltip_text("Inspect this block's staker CPID (beacon, projects & magnitude trend)")
        self.btn_inspect_cpid.connect("clicked", self._open_block_cpid)

        self.btn_sb_analyze = Gtk.Button(label="📊 Superblocks", visible=False)
        self.btn_sb_analyze.add_css_class("mini-btn")
        self.btn_sb_analyze.set_valign(Gtk.Align.CENTER)
        self.btn_sb_analyze.connect("clicked", self._open_sb_analysis)

        for w_s in (self.lbl_status, self.btn_prev_sb, self.btn_next_sb, self.btn_inspect_cpid, self.btn_sb_analyze):
            status_bar.append(w_s)
        root.append(status_bar)

        # ---- Notebook: Details / Transactions / Raw JSON ----
        self.nb = Gtk.Notebook(vexpand=True)
        self.nb.connect("switch-page", self._on_tab_switched)
        root.append(self.nb)

        # Tab 1: Details
        sc_det = Gtk.ScrolledWindow(vexpand=True)
        self.det_grid = Gtk.Grid(column_spacing=16, row_spacing=6)
        for m in ("top", "bottom", "start", "end"):
            getattr(self.det_grid, f"set_margin_{m}")(12)
        sc_det.set_child(self.det_grid)
        self.nb.append_page(sc_det, Gtk.Label(label="Details"))

        # Tab 2: Transactions (Decoded + Gridcoin Contracts)
        tx_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        for m in ("top", "bottom", "start", "end"):
            getattr(tx_wrap, f"set_margin_{m}")(8)
        tx_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.lbl_tx_info = Gtk.Label(label="Select Transactions tab to decode outputs & Gridcoin contracts.", xalign=0, hexpand=True)
        self.lbl_tx_info.set_ellipsize(Pango.EllipsizeMode.END)
        self.lbl_tx_info.set_valign(Gtk.Align.CENTER)
        self.lbl_tx_info.add_css_class("muted")
        self.btn_decode_txs = Gtk.Button(label="🔓 Decode TXs & Contracts")
        self.btn_decode_txs.add_css_class("mini-btn")
        self.btn_decode_txs.set_valign(Gtk.Align.CENTER)
        self.btn_decode_txs.connect("clicked", lambda *_: self._decode_block_txs_async(force=True))
        tx_bar.append(self.lbl_tx_info)
        tx_bar.append(self.btn_decode_txs)
        tx_wrap.append(tx_bar)

        sc_tx = Gtk.ScrolledWindow(vexpand=True)
        self.tx_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        sc_tx.set_child(self.tx_box)
        tx_wrap.append(sc_tx)
        self.lbl_tx_tab = Gtk.Label(label="Transactions (0)")
        self.nb.append_page(tx_wrap, self.lbl_tx_tab)

        # Tab 3: Raw JSON
        sc_raw = Gtk.ScrolledWindow(vexpand=True)
        self.tv_raw = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.tv_raw.add_css_class("log-view")
        sc_raw.set_child(self.tv_raw)
        self.nb.append_page(sc_raw, Gtk.Label(label="Raw JSON"))

        # ---- Bottom Action Row ----
        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_copy_hash = Gtk.Button(label="📋 Copy Hash")
        self.btn_copy_hash.set_sensitive(False)
        self.btn_copy_hash.connect("clicked", self._copy_hash)
        btn_cpid_any = Gtk.Button(label="🔍 Search Any CPID…")
        btn_cpid_any.set_tooltip_text("Open CPID Inspector to search any 32-character researcher CPID")
        btn_cpid_any.connect("clicked", lambda *_: self._open_cpid_dialog(""))
        self.btn_copy_json = Gtk.Button(label="📋 Copy JSON")
        self.btn_copy_json.set_sensitive(False)
        self.btn_copy_json.connect("clicked", lambda *_: _copy_clipboard(self._raw_json_text))
        btn_close = Gtk.Button(label="Close")
        btn_close.add_css_class("suggested-action")
        btn_close.connect("clicked", lambda *_: self.close())
        btn_row.append(self.btn_copy_hash)
        btn_row.append(btn_cpid_any)
        btn_row.append(Gtk.Box(hexpand=True))
        btn_row.append(self.btn_copy_json)
        btn_row.append(btn_close)
        root.append(btn_row)

        if isinstance(initial_block, dict) and initial_block:
            raw = initial_block.get("raw") if isinstance(initial_block.get("raw"), dict) else initial_block
            norm = block_explorer.normalize_block_detail(raw)
            self._render_block(norm)
        elif initial_query is not None and str(initial_query).strip():
            self.e_query.set_text(str(initial_query).strip())
            self._load_query(str(initial_query).strip())
        else:
            self.e_query.grab_focus()

    def _on_key_pressed(self, _ctrl, keyval, _keycode, state):
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        alt_mod = bool(state & Gdk.ModifierType.ALT_MASK)
        if alt_mod and keyval == Gdk.KEY_Left:
            self._step_block(-1)
            return True
        if alt_mod and keyval == Gdk.KEY_Right:
            self._step_block(1)
            return True
        return False

    def _set_status(self, text, css="muted"):
        for c in ("muted", "accent", "status-ok", "status-warn", "status-err"):
            self.lbl_status.remove_css_class(c)
        if css:
            self.lbl_status.add_css_class(css)
        self.lbl_status.set_text(str(text))
        self.lbl_status.set_tooltip_text(str(text))

    def _set_busy(self, busy):
        self._loading = busy
        for w in (self.btn_go, self.btn_latest, self.btn_sb, self.btn_prev_sb, self.btn_next_sb):
            w.set_sensitive(not busy)
        if busy:
            self.btn_prev.set_sensitive(False)
            self.btn_next.set_sensitive(False)

    def _step_block(self, delta):
        if self._loading or not self._current_block:
            return
        cur_h = int(self._current_block.get("height") or 0)
        if delta < 0:
            prev_h = str(self._current_block.get("prev_hash") or "").strip()
            if prev_h:
                self._load_query(prev_h)
            elif cur_h > 0:
                self._load_query(str(cur_h - 1))
        else:
            next_h = str(self._current_block.get("next_hash") or "").strip()
            if next_h:
                self._load_query(next_h)
            else:
                self._load_query(str(cur_h + 1))

    def _step_superblock(self, direction):
        if self._loading or not self._current_block:
            return
        cur_h = int(self._current_block.get("height") or 0)
        self._req_seq += 1
        seq = self._req_seq
        self._set_busy(True)
        self._set_status(f"Finding {'previous' if direction < 0 else 'next'} superblock...", "accent")

        def _worker():
            target_h, err = block_explorer.find_adjacent_superblock(self._node_cfg, cur_h, direction=direction, timeout=10.0)
            if err or not target_h:
                GLib.idle_add(self._on_universal_loaded, seq, None, None, err or "Superblock not found.")
                return
            blk, berr = block_explorer.lookup_block(self._node_cfg, str(target_h), timeout=10.0)
            GLib.idle_add(self._on_universal_loaded, seq, "block", blk, berr)

        threading.Thread(target=_worker, name="gridcoin-sb-step", daemon=True).start()

    def _load_query(self, query):
        q = str(query or "").strip()
        if not q:
            self._set_status("Enter a block height, hash/TxID, 32-char CPID, YYYY-MM-DD date, 'latest', or 'superblock'.", "status-warn")
            return
        kind, val, perr = block_explorer.parse_block_query(q)
        if perr:
            self._set_status(perr, "status-err")
            return
        if kind == "cpid":
            self._open_cpid_dialog(val)
            return

        self._req_seq += 1
        seq = self._req_seq
        self._set_busy(True)
        msg = (
            f"Binary searching chain for {q} (UTC)..."
            if kind == "date"
            else (f"Resolving Gridcoin address {q} via beaconreport..." if kind == "address" else f"Looking up '{q}'...")
        )
        self._set_status(msg, "accent")

        def _worker():
            rtype, payload, err = block_explorer.universal_lookup(self._node_cfg, q, timeout=12.0)
            GLib.idle_add(self._on_universal_loaded, seq, rtype, payload, err)

        threading.Thread(target=_worker, name="gridcoin-blk-lookup", daemon=True).start()

    def _on_universal_loaded(self, seq, rtype, payload, err):
        if seq != self._req_seq:
            return False
        self._set_busy(False)
        if err or not payload:
            self._set_status(f"Lookup failed: {err or 'Unknown error'}", "status-err")
            if self._current_block:
                self._update_nav_buttons()
            return False
        if rtype == "tx":
            self._set_status(f"Found transaction {payload.get('txid_short', '')} ({payload.get('kind', 'Tx')}).", "status-ok")
            if self._current_block:
                self._update_nav_buttons()
            DecodedTxDialog(
                self,
                payload,
                is_testnet=self._is_testnet,
                on_open_block=self._load_query,
                on_open_cpid=self._open_cpid_dialog,
            ).present()
            return False
        if rtype == "cpid":
            res_addr = str(payload.get("resolved_from_address") or "")
            if res_addr:
                self._set_status(f"Resolved {res_addr} → CPID {payload.get('cpid', '')}", "status-ok")
            if self._current_block:
                self._update_nav_buttons()
            self._open_cpid_dialog(payload.get("cpid", ""), resolved_from_address=res_addr)
            return False
        self._render_block(payload)
        return False

    def _update_nav_buttons(self):
        b = self._current_block or {}
        h = int(b.get("height") or 0)
        self.btn_prev.set_sensitive(bool(b.get("prev_hash")) or h > 0)
        self.btn_next.set_sensitive(True)

    def _render_block(self, b):
        self._current_block = dict(b)
        self._decoded_txs_for_hash = ""
        self._decoded_txs = []
        h = int(b.get("height") or 0)
        btype = b.get("type") or "PoS"
        is_sb = bool(b.get("is_superblock"))
        self.set_title(f"Block #{h:,}" + (" — SUPERBLOCK" if is_sb else f" — {btype}"))
        self.e_query.set_text(str(h))
        self._update_nav_buttons()
        self.btn_copy_hash.set_sensitive(bool(b.get("hash")))
        self.btn_copy_json.set_sensitive(True)
        self.btn_sb_analyze.set_visible(bool(self._on_open_sb))
        self.btn_prev_sb.set_visible(is_sb)
        self.btn_next_sb.set_visible(is_sb)

        cpid_val = str(b.get("cpid") or "").strip()
        is_valid_cpid = bool(block_explorer._HEX32_RE.match(cpid_val))
        self.btn_inspect_cpid.set_visible(is_valid_cpid)

        st_txt = (
            f"★ SUPERBLOCK #{h:,}  •  {b.get('tx_count', 0)} txs  •  Confirmations: {int(b.get('confirmations') or 0):,}"
            if is_sb
            else f"Block #{h:,} ({btype})  •  {b.get('tx_count', 0)} txs  •  Confirmations: {int(b.get('confirmations') or 0):,}"
        )
        self._set_status(st_txt, "accent" if is_sb else "status-ok")

        # Rebuild Details grid
        child = self.det_grid.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.det_grid.remove(child)
            child = nxt

        pairs = block_explorer.build_block_summary_pairs(b, is_testnet=self._is_testnet)
        for r_idx, (k, v) in enumerate(pairs):
            lk = Gtk.Label(label=f"{k}:", xalign=0)
            lk.add_css_class("muted")
            lv = Gtk.Label(label=str(v), xalign=0, selectable=True, wrap=True, hexpand=True)
            lv.add_css_class("mono")
            if k == "Type" and is_sb:
                lv.add_css_class("accent")
            self.det_grid.attach(lk, 0, r_idx, 1, 1)
            self.det_grid.attach(lv, 1, r_idx, 1, 1)

        # Render raw TxIDs list immediately; auto-decode if Transactions tab is already open
        self._render_tx_list_basic(b.get("txids") or [])
        if self.nb.get_current_page() == 1:
            self._decode_block_txs_async(force=False)

        # Raw JSON tab
        raw_obj = b.get("raw") if isinstance(b.get("raw"), dict) else b
        self._raw_json_text = json.dumps(raw_obj, indent=2, default=str)
        self.tv_raw.get_buffer().set_text(self._raw_json_text)

    def _on_tab_switched(self, _nb, _page, page_num):
        if page_num == 1 and self._current_block:
            self._decode_block_txs_async(force=False)

    def _render_tx_list_basic(self, txids):
        clear_box(self.tx_box)
        self.lbl_tx_tab.set_text(f"Transactions ({len(txids)})")
        self.lbl_tx_info.set_text(f"{len(txids)} transaction(s) in block. Click Decode to inspect outputs & Gridcoin contracts.")
        if not txids:
            self.tx_box.append(_make_lbl("No transactions listed in this block.", css="muted"))
            return
        for idx, txid in enumerate(txids):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")
            row.append(_make_lbl(f"#{idx + 1}", xalign=1.0, css="muted", min_width=32))
            row.append(_make_lbl(txid, xalign=0.0, css="mono", ellipsize=True, hexpand=True, selectable=True, tooltip=txid))
            btn_cp = Gtk.Button(label="📋")
            btn_cp.add_css_class("mini-btn")
            btn_cp.set_tooltip_text("Copy TxID")
            btn_cp.connect("clicked", lambda _b, t=txid: _copy_clipboard(t))
            row.append(btn_cp)
            self.tx_box.append(row)

    def _decode_block_txs_async(self, force=False):
        b = self._current_block
        if not b:
            return
        bhash = str(b.get("hash") or "")
        if not force and bhash and self._decoded_txs_for_hash == bhash:
            return
        self._tx_seq += 1
        seq = self._tx_seq
        self.btn_decode_txs.set_sensitive(False)
        self.lbl_tx_info.set_text("Decoding block transactions & Gridcoin contracts via getblock(..., true)...")

        def _worker():
            decoded, err = block_explorer.fetch_block_transactions(self._node_cfg, b, timeout=12.0)
            GLib.idle_add(self._on_txs_decoded, seq, bhash, decoded, err)

        threading.Thread(target=_worker, name="gridcoin-blk-txs", daemon=True).start()

    def _on_txs_decoded(self, seq, bhash, decoded, err):
        if seq != self._tx_seq:
            return False
        self.btn_decode_txs.set_sensitive(True)
        if err:
            self.lbl_tx_info.set_text(f"Decode failed: {err}")
            return False
        self._decoded_txs_for_hash = bhash
        self._decoded_txs = decoded
        unit = "tGRC" if self._is_testnet else "GRC"
        contract_cnt = sum(len(t.get("contracts") or []) for t in decoded)
        self.lbl_tx_info.set_text(
            f"Decoded {len(decoded)} transaction(s)" + (f"  •  {contract_cnt} Gridcoin contract(s) found" if contract_cnt else "")
        )
        clear_box(self.tx_box)
        if not decoded:
            self.tx_box.append(_make_lbl("No transactions in this block.", css="muted"))
            return False
        for idx, tx in enumerate(decoded):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")
            k_str = tx.get("kind") or "Tx"
            k_css = "accent" if tx.get("contracts") else ("status-ok" if tx.get("is_coinstake") else "muted")
            row.append(_make_lbl(f"#{idx + 1}", xalign=1.0, css="muted", min_width=28))
            row.append(_make_lbl(k_str, css=(k_css, "mono"), min_width=135))
            summary_txt = tx["contracts"][0]["summary"] if tx.get("contracts") else tx.get("txid_short") or tx.get("txid", "")
            row.append(_make_lbl(summary_txt, css="mono", ellipsize=True, hexpand=True, tooltip=tx.get("txid", "")))
            tot_o = float(tx.get("total_out") or 0.0)
            row.append(_make_lbl(f"{tot_o:,.4f} {unit}" if tot_o > 0 else "-", xalign=1.0, css=("status-ok", "mono") if tot_o > 0 else "muted", min_width=128))
            btn_det = Gtk.Button(label="ℹ")
            btn_det.add_css_class("mini-btn")
            btn_det.set_tooltip_text("Inspect full decoded inputs, outputs & contracts")
            btn_det.connect(
                "clicked",
                lambda _b, t=tx: DecodedTxDialog(
                    self,
                    t,
                    is_testnet=self._is_testnet,
                    on_open_block=self._load_query,
                    on_open_cpid=self._open_cpid_dialog,
                ).present(),
            )
            btn_cp = Gtk.Button(label="📋")
            btn_cp.add_css_class("mini-btn")
            btn_cp.set_tooltip_text("Copy TxID")
            btn_cp.connect("clicked", lambda _b, tid=tx["txid"]: _copy_clipboard(tid))
            row.append(btn_det)
            row.append(btn_cp)
            self.tx_box.append(row)
        return False

    def _open_block_cpid(self, *_):
        if self._current_block:
            self._open_cpid_dialog(str(self._current_block.get("cpid") or ""))

    def _open_cpid_dialog(self, cpid_str, resolved_from_address=""):
        CpidInspectorDialog(
            self,
            self._node_cfg,
            initial_cpid=cpid_str,
            is_testnet=self._is_testnet,
            on_inspect_block_query=self._load_query,
            resolved_from_address=resolved_from_address,
        ).present()

    def _copy_hash(self, *_):
        if self._current_block and self._current_block.get("hash"):
            _copy_clipboard(self._current_block["hash"])
            self._set_status("Copied block hash to clipboard.", "accent")

    def _open_sb_analysis(self, *_):
        if self._on_open_sb:
            self._on_open_sb()


class ProjectInspectorDialog(Gtk.Window):
    """BOINC Project Explorer: whitelist metadata, competition stats, Gridcoin credit share & What-If RAC Calculator."""

    def __init__(
        self,
        parent,
        node_cfg,
        project_row=None,
        project_name=None,
        magnitude_unit=0.25,
        is_testnet=False,
    ):
        w, h = scale_dialog_size(parent, 1020, 690)
        init_title = (
            (project_row or {}).get("display_name")
            or (project_row or {}).get("name")
            or project_name
            or "BOINC Project"
        )
        super().__init__(
            title=f"Project Explorer — {init_title}",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._node_cfg = dict(node_cfg or {})
        self._is_testnet = bool(is_testnet)
        self._mag_unit = float(magnitude_unit or 0.25)
        if self._mag_unit <= 0:
            self._mag_unit = 0.25
        self._project = dict(project_row) if isinstance(project_row, dict) else None
        self._project_name = str(project_name or (self._project or {}).get("name") or "").strip()
        self._raw_json_text = ""
        self._req_seq = 0
        self._hist_seq = 0
        self._hist_lookback = 30
        self._hist_loaded_for = None
        self._hist_data = None
        self._hist_chart_points = []
        self._hist_chart_trend = None

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(14)
        self.set_child(root)

        self.lbl_status = Gtk.Label(label="", xalign=0, hexpand=True)
        self.lbl_status.set_ellipsize(Pango.EllipsizeMode.END)
        self.lbl_status.set_valign(Gtk.Align.CENTER)
        self.lbl_status.add_css_class("muted")
        root.append(self.lbl_status)

        self.nb = Gtk.Notebook(vexpand=True)
        self.nb.connect("switch-page", self._on_tab_switched)
        root.append(self.nb)

        # Tab 1: Overview & What-If Calculator
        sc_ov = Gtk.ScrolledWindow(vexpand=True)
        self.ov_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(self.ov_box, f"set_margin_{m}")(10)
        sc_ov.set_child(self.ov_box)
        self.nb.append_page(sc_ov, Gtk.Label(label="Overview & Calculator"))

        # Tab 2: On-Chain Project History (14 / 30 / 60 / 90 SBs, Chart + Trend <-> Table)
        hist_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        for m in ("top", "bottom", "start", "end"):
            getattr(hist_wrap, f"set_margin_{m}")(8)

        win_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        lbl_w = Gtk.Label(label="Window:")
        lbl_w.set_valign(Gtk.Align.CENTER)
        lbl_w.add_css_class("muted")
        win_bar.append(lbl_w)

        lb_grp = None
        for lb in block_explorer.SB_LOOKBACK_CHOICES:
            tb_lb = Gtk.ToggleButton(label=f"{lb} SBs")
            tb_lb.set_valign(Gtk.Align.CENTER)
            tb_lb.set_active(lb == self._hist_lookback)
            if lb_grp is None:
                lb_grp = tb_lb
            else:
                tb_lb.set_group(lb_grp)
            tb_lb.connect("toggled", self._on_hist_lb_toggled, lb)
            win_bar.append(tb_lb)

        self.tb_hist_chart = Gtk.ToggleButton(label="📈 Chart + Trend")
        self.tb_hist_chart.set_valign(Gtk.Align.CENTER)
        self.tb_hist_chart.set_active(True)
        self.tb_hist_table = Gtk.ToggleButton(label="📋 Table")
        self.tb_hist_table.set_valign(Gtk.Align.CENTER)
        self.tb_hist_table.set_group(self.tb_hist_chart)
        self.tb_hist_chart.connect("toggled", self._on_hist_mode)
        self.tb_hist_table.connect("toggled", self._on_hist_mode)

        self._hist_metric_specs = [
            ("total_rac", "Total Project RAC", "RAC", (0.0, 0.84, 1.0)),
            ("avg_rac", "Avg RAC / CPID", "RAC", (0.25, 0.90, 0.55)),
            ("cpid_count", "Est. Active CPIDs", "CPIDs", (0.72, 0.54, 1.0)),
            ("rac_per_1_mag", "RAC per +1 Mag", "RAC", (1.0, 0.78, 0.25)),
            ("user_share_at_current_rac", "Your Share @ Cur RAC", "%", (1.0, 0.44, 0.52)),
        ]
        self.dd_hist_metric = Gtk.DropDown.new_from_strings([s[1] for s in self._hist_metric_specs])
        self.dd_hist_metric.set_valign(Gtk.Align.CENTER)
        self.dd_hist_metric.connect("notify::selected", lambda *_: self._refresh_hist_chart())

        for w_h in (self.tb_hist_chart, self.tb_hist_table, self.dd_hist_metric):
            win_bar.append(w_h)
        hist_wrap.append(win_bar)

        self.lbl_hist_trend = Gtk.Label(label="Select History tab to load on-chain superblock project trend.", xalign=0, hexpand=True)
        self.lbl_hist_trend.set_ellipsize(Pango.EllipsizeMode.END)
        self.lbl_hist_trend.set_valign(Gtk.Align.CENTER)
        self.lbl_hist_trend.add_css_class("mono")
        hist_wrap.append(self.lbl_hist_trend)

        self.proj_hist_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)
        self.proj_hist_canvas = _CairoChartCanvas(self._draw_hist_chart)
        self.proj_hist_stack.add_named(self.proj_hist_canvas, "chart")

        htbl_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, vexpand=True)
        self.proj_hist_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.proj_hist_hdr.add_css_class("table-header-row")
        htbl_box.append(self.proj_hist_hdr)
        htbl_box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        sc_htbl = Gtk.ScrolledWindow(vexpand=True)
        self.proj_hist_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        sc_htbl.set_child(self.proj_hist_rows)
        htbl_box.append(sc_htbl)
        self.proj_hist_stack.add_named(htbl_box, "table")
        self.proj_hist_stack.set_visible_child_name("chart")
        hist_wrap.append(self.proj_hist_stack)

        self.lbl_hist_tab = Gtk.Label(label="📈 History")
        self.nb.append_page(hist_wrap, self.lbl_hist_tab)

        # Tab 3: Raw JSON
        sc_raw = Gtk.ScrolledWindow(vexpand=True)
        self.tv_raw = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.tv_raw.add_css_class("log-view")
        sc_raw.set_child(self.tv_raw)
        self.nb.append_page(sc_raw, Gtk.Label(label="Raw JSON"))

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_refresh = Gtk.Button(label="↻ Refresh Live Stats")
        self.btn_refresh.connect("clicked", lambda *_: self._fetch_live())
        btn_row.append(self.btn_refresh)
        btn_row.append(Gtk.Box(hexpand=True))
        btn_copy = Gtk.Button(label="📋 Copy JSON")
        btn_copy.connect("clicked", lambda *_: _copy_clipboard(self._raw_json_text))
        btn_close = Gtk.Button(label="Close")
        btn_close.add_css_class("suggested-action")
        btn_close.connect("clicked", lambda *_: self.close())
        btn_row.append(btn_copy)
        btn_row.append(btn_close)
        root.append(btn_row)

        self._calc_entry = None
        self._calc_labels = {}

        if self._project and (self._project.get("total_rac") or self._project.get("project_mag_pool") or self._project.get("raw_contract")):
            self._render_project(self._project)
        else:
            self._fetch_live()

    def _set_status(self, text, css="muted"):
        for c in ("muted", "accent", "status-ok", "status-warn", "status-err"):
            self.lbl_status.remove_css_class(c)
        if css:
            self.lbl_status.add_css_class(css)
        self.lbl_status.set_text(str(text))
        self.lbl_status.set_tooltip_text(str(text))

    def _fetch_live(self):
        if not self._project_name:
            self._set_status("No project specified.", "status-err")
            return
        self._req_seq += 1
        seq = self._req_seq
        self.btn_refresh.set_sensitive(False)
        self._set_status(f"Loading live contract competition & whitelist stats for '{self._project_name}'…", "accent")

        def _worker():
            row, mag_u, err = block_explorer.fetch_project_detail(self._node_cfg, self._project_name, timeout=12.0)
            GLib.idle_add(self._on_fetched, seq, row, mag_u, err)

        threading.Thread(target=_worker, name="gridcoin-proj-detail", daemon=True).start()

    def _on_fetched(self, seq, row, mag_u, err):
        if seq != self._req_seq:
            return False
        self.btn_refresh.set_sensitive(True)
        if mag_u and mag_u > 0:
            self._mag_unit = float(mag_u)
        if err or not row:
            self._set_status(f"Live fetch warning: {err or 'Not found'}", "status-warn")
            if self._project:
                self._render_project(self._project)
            return False
        self._project = row
        self._render_project(row)
        return False

    def _render_project(self, p):
        clear_box(self.ov_box)
        unit = "tGRC" if self._is_testnet else "GRC"
        dname = p.get("display_name") or p.get("name") or "Project"
        st = p.get("status") or "Active"
        st_low = st.lower()
        st_css = "status-warn" if "grey" in st_low else ("status-err" if ("exclud" in st_low or "remov" in st_low) else "status-ok")
        self.set_title(f"Project Explorer — {dname}")

        cpids = int(p.get("cpid_count") or 0)
        r1m = float(p.get("rac_per_1_mag") or 0.0)
        r1g = float(p.get("rac_per_1_grc_day") or 0.0)
        st_line = f"{dname}  •  {st}"
        if cpids > 0:
            st_line += f"  •  ~{cpids:,} active CPIDs"
        if r1m > 0:
            st_line += f"  •  {r1m:,.0f} RAC / 1 Mag"
        self._set_status(st_line, st_css)

        # Card 1: Profile & Whitelist Metadata
        c1 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        c1.add_css_class("card-box")
        c1.append(_make_lbl("PROJECT PROFILE & WHITELIST", css="section-title"))
        g1 = Gtk.Grid(column_spacing=18, row_spacing=5)
        gdpr = p.get("gdpr_controls")
        gdpr_txt = "Yes (requires BOINC stats export consent)" if gdpr is True else ("No" if gdpr is False else "-")
        ext_ad = p.get("requires_external_adapter")
        ext_txt = "Yes" if ext_ad is True else ("No" if ext_ad is False else "-")
        rows1 = [
            ("Display Name", dname, "accent"),
            ("Contract Key", p.get("name") or "-", "mono"),
            ("Status", p.get("whitelist_status") or st, st_css),
            ("GDPR Controls", gdpr_txt, "status-warn" if gdpr is True else "mono"),
            ("External Adapter", ext_txt, "mono"),
            ("Whitelisted / Updated", p.get("whitelisted_time") or "-", "mono"),
        ]
        for idx, (k, v, css) in enumerate(rows1):
            g1.attach(_make_lbl(f"{k}:", css="muted"), 0, idx, 1, 1)
            g1.attach(_make_lbl(v, css=(css, "mono") if css != "mono" else "mono", selectable=True, hexpand=True), 1, idx, 1, 1)
        c1.append(g1)

        d_url = str(p.get("display_url") or "").strip()
        if d_url:
            url_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            btn_web = Gtk.Button(label="🌐 Project Website")
            btn_web.add_css_class("mini-btn")
            btn_web.set_tooltip_text(d_url)
            btn_web.connect("clicked", lambda *_, u=d_url: open_url(u))
            url_bar.append(btn_web)
            c1.append(url_bar)
        self.ov_box.append(c1)

        # Card 2: Competition & Gridcoin Network Footprint
        c2 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        c2.add_css_class("card-box")
        c2.append(_make_lbl("COMPETITION & GRIDCOIN FOOTPRINT", css="section-title"))
        g2 = Gtk.Grid(column_spacing=18, row_spacing=5)
        avg_rac = float(p.get("avg_rac") or 0.0)
        tot_rac = float(p.get("total_rac") or 0.0)
        pool = float(p.get("project_mag_pool") or 0.0)
        team_cr = float(p.get("team_total_credit") or 0.0)
        all_cr = float(p.get("all_cpid_total_credit") or 0.0)
        cr_pct = float(p.get("gridcoin_credit_share_pct") or 0.0)
        urac = float(p.get("user_rac") or 0.0)
        umag = float(p.get("user_mag") or 0.0)
        urac_sh = float(p.get("user_rac_share_pct") or 0.0)

        rows2 = [
            ("Est. Active CPIDs", f"~{cpids:,}" if cpids > 0 else "-", "accent" if cpids > 0 else "muted"),
            ("Total Project RAC", f"{tot_rac:,.0f}" if tot_rac > 0 else "-", "mono"),
            ("Average RAC / CPID", f"{avg_rac:,.1f}" if avg_rac > 0 else "-", "mono"),
            ("Project Magnitude Pool", f"{pool:,.2f} mag" if pool > 0 else "0.00 (inactive / greylisted)", "accent" if pool > 0 else "status-warn"),
            ("RAC per +1 Magnitude", f"{r1m:,.1f} RAC" if r1m > 0 else "-", "status-ok" if r1m > 0 else "muted"),
            (f"RAC per +1 {unit}/day", f"{r1g:,.1f} RAC  (unit {self._mag_unit:.4f})" if r1g > 0 else "-", "mono"),
            (
                "Your Contribution",
                f"RAC {urac:,.1f} ({urac_sh:.3f}% of project)  •  Mag {umag:.2f}" if (urac > 0 or umag > 0) else "Not currently crunching",
                "status-ok" if umag > 0 else "muted",
            ),
            (
                "Total Credit (GRC / All)",
                f"{team_cr:,.0f}  /  {all_cr:,.0f}  ({cr_pct:.1f}% Gridcoin share)" if (team_cr > 0 and all_cr > 0) else (f"{team_cr:,.0f}" if team_cr > 0 else "-"),
                "mono",
            ),
        ]
        for idx, (k, v, css) in enumerate(rows2):
            g2.attach(_make_lbl(f"{k}:", css="muted"), 0, idx, 1, 1)
            g2.attach(_make_lbl(v, css=(css, "mono") if css != "mono" else "mono", selectable=True, hexpand=True), 1, idx, 1, 1)
        c2.append(g2)

        if cr_pct > 0:
            pb = Gtk.ProgressBar()
            pb.set_fraction(max(0.0, min(1.0, cr_pct / 100.0)))
            pb.set_show_text(True)
            pb.set_text(f"Gridcoin Share of Project Total Credit: {cr_pct:.1f}%")
            c2.append(pb)
        self.ov_box.append(c2)

        # Card 3: Interactive "What-If" RAC Calculator
        c3 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        c3.add_css_class("card-box")
        c3.append(_make_lbl('"WHAT-IF" RAC REWARD CALCULATOR', css="section-title"))

        in_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        lbl_t = Gtk.Label(label="Target RAC:")
        lbl_t.set_valign(Gtk.Align.CENTER)
        lbl_t.add_css_class("muted")
        self._calc_entry = Gtk.Entry(hexpand=True)
        self._calc_entry.set_valign(Gtk.Align.CENTER)
        self._calc_entry.set_placeholder_text("Enter expected BOINC RAC (e.g. 250000)")
        init_rac = urac if urac > 0 else (avg_rac if avg_rac > 0 else 100000.0)
        self._calc_entry.set_text(f"{init_rac:.0f}")
        self._calc_entry.connect("changed", lambda *_: self._recalc_whatif())
        in_bar.append(lbl_t)
        in_bar.append(self._calc_entry)

        presets = []
        if urac > 0:
            presets.append(("Your RAC", urac))
        if avg_rac > 0:
            presets.append(("Avg RAC", avg_rac))
            presets.append(("2× Avg", avg_rac * 2.0))
            presets.append(("5× Avg", avg_rac * 5.0))
        for plbl, pval in presets:
            b = Gtk.Button(label=plbl)
            b.add_css_class("mini-btn")
            b.set_valign(Gtk.Align.CENTER)
            b.connect("clicked", lambda _b, v=pval: self._calc_entry.set_text(f"{v:.0f}"))
            in_bar.append(b)
        c3.append(in_bar)

        g3 = Gtk.Grid(column_spacing=20, row_spacing=5)
        self._calc_labels = {}
        calc_fields = [
            ("est_mag", "Estimated Magnitude", "accent"),
            ("est_daily", f"Est. Daily Reward ({unit}/day)", "status-ok"),
            ("est_monthly", f"Est. Monthly Reward (30d {unit})", "status-ok"),
            ("est_share", "Est. Share of Project RAC", "mono"),
        ]
        for idx, (fkey, flbl, fcss) in enumerate(calc_fields):
            g3.attach(_make_lbl(f"{flbl}:", css="muted"), 0, idx, 1, 1)
            lv = _make_lbl("-", css=(fcss, "mono") if fcss != "mono" else "mono", selectable=True, hexpand=True)
            self._calc_labels[fkey] = lv
            g3.attach(lv, 1, idx, 1, 1)
        c3.append(g3)
        if not p.get("is_active", True):
            c3.append(_make_lbl("Note: This project is currently greylisted or excluded from the active superblock pool.", css="status-warn"))
        self.ov_box.append(c3)

        self._recalc_whatif()

        raw_payload = {
            "project": p.get("name"),
            "display_name": dname,
            "status": st,
            "competition": {
                "cpid_count": cpids,
                "avg_rac": avg_rac,
                "total_rac": tot_rac,
                "project_mag_pool": pool,
                "rac_per_1_mag": r1m,
                "rac_per_1_grc_day": r1g,
                "team_total_credit": team_cr,
                "all_cpid_total_credit": all_cr,
                "gridcoin_credit_share_pct": cr_pct,
            },
            "whitelist": p.get("raw_whitelist") or {},
            "contract": p.get("raw_contract") or {},
        }
        self._raw_json_text = json.dumps(raw_payload, indent=2, default=str)
        self.tv_raw.get_buffer().set_text(self._raw_json_text)

    def _recalc_whatif(self):
        if not self._project or not self._calc_entry or not self._calc_labels:
            return
        unit = "tGRC" if self._is_testnet else "GRC"
        raw_s = self._calc_entry.get_text().strip().replace(",", "").replace(" ", "")
        try:
            t_rac = float(raw_s) if raw_s else 0.0
        except ValueError:
            t_rac = 0.0
        res = block_explorer.estimate_project_rac_rewards(self._project, t_rac, magnitude_unit=self._mag_unit)
        self._calc_labels["est_mag"].set_text(f"{res['est_mag']:.2f}")
        self._calc_labels["est_daily"].set_text(f"+{res['est_daily_grc']:,.2f} {unit}/day")
        self._calc_labels["est_monthly"].set_text(f"+{res['est_monthly_grc']:,.1f} {unit}/month")
        self._calc_labels["est_share"].set_text(f"{res['est_share_pct']:.3f}%  (pool {res['project_mag_pool']:,.1f} mag)")

    def _on_tab_switched(self, _nb, _page, page_num):
        if page_num == 1:
            self._load_history_async(force=False)

    def _on_hist_lb_toggled(self, btn, lb):
        if not btn.get_active() or lb == self._hist_lookback:
            return
        self._hist_lookback = lb
        self._load_history_async(force=True)

    def _on_hist_mode(self, *_):
        is_chart = self.tb_hist_chart.get_active()
        self.dd_hist_metric.set_visible(is_chart)
        self.proj_hist_stack.set_visible_child_name("chart" if is_chart else "table")
        if is_chart:
            self.proj_hist_canvas.queue_draw()

    def _load_history_async(self, force=False):
        pname = (self._project or {}).get("name") or self._project_name
        if not pname:
            return
        key = (pname.lower(), self._hist_lookback)
        if not force and self._hist_loaded_for == key and self._hist_data is not None:
            return
        self._hist_seq += 1
        seq = self._hist_seq
        lb = self._hist_lookback
        u_rac = float((self._project or {}).get("user_rac") or 0.0)
        self._set_hist_trend_label(f"Fetching {lb} on-chain superblock contracts via superblocks({lb}, true)…", "accent")

        def _worker():
            data, err = block_explorer.fetch_project_history(
                self._node_cfg, pname, lookback=lb, user_rac=u_rac, timeout=22.0
            )
            GLib.idle_add(self._on_history_loaded, seq, key, data, err)

        threading.Thread(target=_worker, name="gridcoin-proj-history", daemon=True).start()

    def _set_hist_trend_label(self, text, css="muted"):
        for c in ("muted", "accent", "status-ok", "status-warn", "status-err"):
            self.lbl_hist_trend.remove_css_class(c)
        if css:
            self.lbl_hist_trend.add_css_class(css)
        self.lbl_hist_trend.set_text(str(text))
        self.lbl_hist_trend.set_tooltip_text(str(text))

    def _on_history_loaded(self, seq, key, data, err):
        if seq != self._hist_seq:
            return False
        if err or not data:
            self._set_hist_trend_label(f"History unavailable: {err or 'No data'}", "status-err")
            return False
        self._hist_loaded_for = key
        self._hist_data = data
        self.lbl_hist_tab.set_text(f"📈 History ({data.get('count', 0)})")
        self._render_hist_table(data)
        self._refresh_hist_chart()
        return False

    def _refresh_hist_chart(self):
        if not self._hist_data:
            return
        idx = int(self.dd_hist_metric.get_selected())
        if not (0 <= idx < len(self._hist_metric_specs)):
            idx = 0
        mkey, mlbl, munit, _rgb = self._hist_metric_specs[idx]
        rows = self._hist_data.get("history") or []
        chron = list(reversed(rows))
        pts = []
        for r in chron:
            v = r.get(mkey)
            if v is None:
                continue
            d_val = r.get("delta_total_rac") if mkey == "total_rac" else (r.get("delta_cpids") if mkey == "cpid_count" else None)
            pts.append({
                "label": r.get("short_date") or block_explorer.format_short_sb_date(r.get("date"), r.get("ts", 0), r["height"]),
                "full_label": f"SB #{r['height']:,}  ({r.get('date') or '-'})",
                "value": float(v),
                "delta": d_val,
            })
        self._hist_chart_points = pts
        self._hist_chart_trend = block_explorer.compute_linear_trend(
            [p["value"] for p in pts], step_unit="SB", unit_label=munit
        )
        tdir = self._hist_chart_trend.get("direction", "flat")
        css = "status-ok" if tdir == "rising" else ("status-err" if tdir == "falling" else "muted")
        if not pts and mkey == "user_share_at_current_rac":
            self._set_hist_trend_label("Not currently crunching this project — pick another metric to chart.", "muted")
        else:
            self._set_hist_trend_label(f"{mlbl} ({len(pts)} SBs)  •  {self._hist_chart_trend.get('summary', '')}", css)
        self.proj_hist_canvas.queue_draw()

    def _draw_hist_chart(self, cr, w, h, hx, hy):
        idx = int(self.dd_hist_metric.get_selected())
        if not (0 <= idx < len(self._hist_metric_specs)):
            idx = 0
        mkey, mlbl, munit, rgb = self._hist_metric_specs[idx]
        refs = None
        u_rac = float((self._project or {}).get("user_rac") or 0.0)
        if mkey == "avg_rac" and u_rac > 0:
            refs = [(u_rac, f"Your current RAC ({u_rac:,.0f})", (0.0, 0.90, 0.95))]
        _draw_trend_line_chart(
            cr,
            w,
            h,
            hx,
            hy,
            self._hist_chart_points,
            self._hist_chart_trend,
            value_label=mlbl,
            unit=munit,
            line_rgb=rgb,
            ref_lines=refs,
        )

    def _render_hist_table(self, data):
        rows = data.get("history") or []
        cols = [
            ("HEIGHT", 1.0, 96, False),
            ("DATE (UTC)", 0.0, 156, True),
            ("CPIDS (Δ)", 1.0, 96, False),
            ("AVG RAC", 1.0, 102, False),
            ("TOTAL RAC", 1.0, 118, False),
            ("RAC/1MAG", 1.0, 96, False),
        ]
        sgs = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in cols]
        clear_box(self.proj_hist_hdr)
        for i, (t, xa, mw, hexp) in enumerate(cols):
            l = _make_lbl(t, xalign=xa, css="muted", min_width=mw, hexpand=hexp)
            sgs[i].add_widget(l)
            self.proj_hist_hdr.append(l)

        clear_box(self.proj_hist_rows)
        if not rows:
            self.proj_hist_rows.append(_make_lbl("No on-chain superblock contract history found for this project.", css="muted"))
            return
        for idx, r in enumerate(rows):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")
            dc = r.get("delta_cpids")
            dc_s, dc_css = _fmt_delta(dc, False)
            cp_txt = f"{r['cpid_count']:,} ({dc_s})" if dc is not None else (f"{r['cpid_count']:,}" if r["cpid_count"] else "-")
            cells = [
                (f"#{r['height']:,}", ("accent", "mono")),
                (r.get("date") or "-", "mono"),
                (cp_txt, (dc_css if dc else "mono", "mono")),
                (f"{r['avg_rac']:,.0f}" if r["avg_rac"] else "-", "mono"),
                (f"{r['total_rac']:,.0f}" if r["total_rac"] else "-", "mono"),
                (f"{r['rac_per_1_mag']:,.0f}" if r["rac_per_1_mag"] else "-", ("status-ok", "mono")),
            ]
            for c_i, (txt, css) in enumerate(cells):
                _t, xa, mw, hexp = cols[c_i]
                l = _make_lbl(txt, xalign=xa, css=css, ellipsize=hexp, hexpand=hexp, min_width=mw)
                sgs[c_i].add_widget(l)
                row.append(l)
            self.proj_hist_rows.append(row)


class SuperblockAnalysisDialog(Gtk.Window):
    """Superblock health, historical intervals, any-2 diff, scraper convergence & project averages."""

    def __init__(self, parent, node_cfg, summary=None, on_inspect_block_query=None):
        w, h = scale_dialog_size(parent, 1020, 690)
        super().__init__(
            title="Superblock Analysis & Scraper Convergence",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._node_cfg = dict(node_cfg or {})
        self._summary = dict(summary or {})
        self._is_testnet = bool(self._summary.get("is_testnet")) or self._node_cfg.get("network") == "testnet"
        self._on_inspect_query = on_inspect_block_query
        self._lookback = 30
        self._req_seq = 0
        self._raw_json_text = ""
        self._lb_buttons = {}
        self._suppress_lb = False
        self._history_rows = []
        self._suppress_cmp = False
        self._projects_cache = []
        self._projects_mag_unit = 0.25
        self._proj_sort_key = "user_mag"
        self._proj_sort_asc = False
        self._beacons_data = None
        self._beacons_seq = 0
        self._beacons_filter = "all"
        self._proto_data = None
        self._proto_seq = 0

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(14)
        self.set_child(root)

        # ---- Top Controls Bar ----
        top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl_lb = Gtk.Label(label="Window:")
        lbl_lb.set_valign(Gtk.Align.CENTER)
        lbl_lb.add_css_class("muted")
        top_bar.append(lbl_lb)

        grp = None
        for lb in block_explorer.SB_LOOKBACK_CHOICES:
            tb = Gtk.ToggleButton(label=f"{lb} SBs")
            tb.set_valign(Gtk.Align.CENTER)
            tb.set_active(lb == self._lookback)
            if grp is None:
                grp = tb
            else:
                tb.set_group(grp)
            tb.connect("toggled", self._on_lb_toggled, lb)
            self._lb_buttons[lb] = tb
            top_bar.append(tb)

        self.lbl_status = Gtk.Label(label="Loading superblock analysis...", xalign=0, hexpand=True)
        self.lbl_status.set_ellipsize(Pango.EllipsizeMode.END)
        self.lbl_status.set_valign(Gtk.Align.CENTER)
        self.lbl_status.add_css_class("accent")

        self.btn_refresh = Gtk.Button(label="↻ Refresh")
        self.btn_refresh.set_valign(Gtk.Align.CENTER)
        self.btn_refresh.connect("clicked", lambda *_: self._load_async())

        top_bar.append(self.lbl_status)
        top_bar.append(self.btn_refresh)
        root.append(top_bar)

        # ---- Main Notebook ----
        self.nb = Gtk.Notebook(vexpand=True)
        self.nb.connect("switch-page", self._on_sb_tab_switched)
        root.append(self.nb)

        # Tab 1: Overview & Convergence
        sc_ov = Gtk.ScrolledWindow(vexpand=True)
        self.ov_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(self.ov_box, f"set_margin_{m}")(10)
        sc_ov.set_child(self.ov_box)
        self.nb.append_page(sc_ov, Gtk.Label(label="Overview & Convergence"))

        # Tab 2: Daily Superblock Delta ("What Changed Since Yesterday?")
        from gui.gtk_superblock_delta import SuperblockDeltaPane

        self.delta_pane = SuperblockDeltaPane(
            self._node_cfg,
            cpid=str(self._summary.get("cpid") or ""),
            is_testnet=self._is_testnet,
            on_open_project=self._open_project_by_name,
            on_open_cpid=self._open_cpid_direct,
            on_inspect_height=self._on_inspect_query,
        )
        self.nb.append_page(self.delta_pane, Gtk.Label(label="Δ Daily Delta"))

        # Tab 2: Superblock History (Table <-> Chart + Trend + Compare Any 2 Superblocks)
        self._sb_chart_points = []
        self._sb_chart_trend = None
        self._sb_chart_metric = "active_beacons"
        hist_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        for m in ("top", "bottom", "start", "end"):
            getattr(hist_wrap, f"set_margin_{m}")(8)

        view_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.tb_sb_table = Gtk.ToggleButton(label="📋 Table")
        self.tb_sb_table.set_valign(Gtk.Align.CENTER)
        self.tb_sb_table.set_active(True)
        self.tb_sb_chart = Gtk.ToggleButton(label="📈 Chart + Trend")
        self.tb_sb_chart.set_valign(Gtk.Align.CENTER)
        self.tb_sb_chart.set_group(self.tb_sb_table)
        self.tb_sb_table.connect("toggled", self._on_sb_hist_mode)
        self.tb_sb_chart.connect("toggled", self._on_sb_hist_mode)

        self._sb_metric_specs = [
            ("active_beacons", "Active Beacons", "", (0.68, 0.52, 1.0)),
            ("interval_hours", "SB Interval (Hours)", "h", (1.0, 0.78, 0.25)),
            ("user_magnitude", "Your CPID Magnitude", "mag", (0.0, 0.84, 1.0)),
            ("total_cpids", "Total CPIDs", "", (0.25, 0.90, 0.55)),
        ]
        self.dd_sb_metric = Gtk.DropDown.new_from_strings([s[1] for s in self._sb_metric_specs])
        self.dd_sb_metric.set_valign(Gtk.Align.CENTER)
        self.dd_sb_metric.set_visible(False)
        self.dd_sb_metric.connect("notify::selected", lambda *_: self._refresh_sb_chart())

        self.lbl_sb_trend = Gtk.Label(label="", xalign=0, hexpand=True)
        self.lbl_sb_trend.set_ellipsize(Pango.EllipsizeMode.END)
        self.lbl_sb_trend.set_valign(Gtk.Align.CENTER)
        self.lbl_sb_trend.add_css_class("mono")
        for w_v in (self.tb_sb_table, self.tb_sb_chart, self.dd_sb_metric, self.lbl_sb_trend):
            view_bar.append(w_v)
        hist_wrap.append(view_bar)

        self.sb_hist_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)

        sb_table_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        cmp_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl_cmp = Gtk.Label(label="Compare:")
        lbl_cmp.set_valign(Gtk.Align.CENTER)
        lbl_cmp.add_css_class("muted")
        self.dd_cmp_a = Gtk.DropDown.new_from_strings(["-"])
        self.dd_cmp_a.set_valign(Gtk.Align.CENTER)
        self.dd_cmp_a.connect("notify::selected", self._on_compare_changed)
        lbl_vs = Gtk.Label(label="vs")
        lbl_vs.set_valign(Gtk.Align.CENTER)
        lbl_vs.add_css_class("muted")
        self.dd_cmp_b = Gtk.DropDown.new_from_strings(["-"])
        self.dd_cmp_b.set_valign(Gtk.Align.CENTER)
        self.dd_cmp_b.connect("notify::selected", self._on_compare_changed)
        self.lbl_cmp_result = Gtk.Label(label="", xalign=0, hexpand=True)
        self.lbl_cmp_result.set_ellipsize(Pango.EllipsizeMode.END)
        self.lbl_cmp_result.set_valign(Gtk.Align.CENTER)
        self.lbl_cmp_result.add_css_class("mono")
        for w_c in (lbl_cmp, self.dd_cmp_a, lbl_vs, self.dd_cmp_b, self.lbl_cmp_result):
            cmp_bar.append(w_c)
        sb_table_wrap.append(cmp_bar)

        self.hist_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.hist_hdr.add_css_class("table-header-row")
        sb_table_wrap.append(self.hist_hdr)
        sb_table_wrap.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        sc_hist = Gtk.ScrolledWindow(vexpand=True)
        self.hist_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        sc_hist.set_child(self.hist_rows)
        sb_table_wrap.append(sc_hist)
        self.sb_hist_stack.add_named(sb_table_wrap, "table")

        self.sb_canvas = _CairoChartCanvas(self._draw_sb_chart)
        self.sb_hist_stack.add_named(self.sb_canvas, "chart")
        hist_wrap.append(self.sb_hist_stack)

        self.lbl_hist_tab = Gtk.Label(label="Superblock History")
        self.nb.append_page(hist_wrap, self.lbl_hist_tab)

        # Tab 3: Projects & Contract
        proj_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, vexpand=True)
        for m in ("top", "bottom", "start", "end"):
            getattr(proj_wrap, f"set_margin_{m}")(8)
        self.proj_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.proj_hdr.add_css_class("table-header-row")
        proj_wrap.append(self.proj_hdr)
        proj_wrap.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        sc_proj = Gtk.ScrolledWindow(vexpand=True)
        self.proj_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        sc_proj.set_child(self.proj_rows)
        proj_wrap.append(sc_proj)
        self.lbl_proj_tab = Gtk.Label(label="Projects & Contract")
        self.nb.append_page(proj_wrap, self.lbl_proj_tab)

        # Tab 4: Network CPID Leaderboard
        lb_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        for m in ("top", "bottom", "start", "end"):
            getattr(lb_wrap, f"set_margin_{m}")(8)
        self.lb_rank_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.lb_rank_card.add_css_class("card-box")
        lb_wrap.append(self.lb_rank_card)
        self.lb_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.lb_hdr.add_css_class("table-header-row")
        lb_wrap.append(self.lb_hdr)
        lb_wrap.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        sc_lb = Gtk.ScrolledWindow(vexpand=True)
        self.lb_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        sc_lb.set_child(self.lb_rows)
        lb_wrap.append(sc_lb)
        self.lbl_lb_tab = Gtk.Label(label="🏆 Leaderboard")
        self.nb.append_page(lb_wrap, self.lbl_lb_tab)

        # Tab 5: Network Beacons Explorer (`beaconreport`)
        bcn_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        for m in ("top", "bottom", "start", "end"):
            getattr(bcn_wrap, f"set_margin_{m}")(8)

        bcn_ctrl = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.e_bcn_search = Gtk.Entry(hexpand=True)
        self.e_bcn_search.set_valign(Gtk.Align.CENTER)
        self.e_bcn_search.set_placeholder_text("Filter by CPID or Gridcoin address (S… / R…)")
        self.e_bcn_search.connect("changed", lambda *_: self._render_beacons_table())
        bcn_ctrl.append(self.e_bcn_search)

        bgrp = None
        for fkey, flbl in (("all", "All"), ("active", "Active"), ("pending", "Pending"), ("expiring", "Expiring ≤30d")):
            tb_f = Gtk.ToggleButton(label=flbl)
            tb_f.set_valign(Gtk.Align.CENTER)
            tb_f.set_active(fkey == "all")
            if bgrp is None:
                bgrp = tb_f
            else:
                tb_f.set_group(bgrp)
            tb_f.connect("toggled", self._on_beacon_filter_toggled, fkey)
            bcn_ctrl.append(tb_f)

        btn_bcn_ref = Gtk.Button(label="↻")
        btn_bcn_ref.set_valign(Gtk.Align.CENTER)
        btn_bcn_ref.set_tooltip_text("Reload beaconreport")
        btn_bcn_ref.connect("clicked", lambda *_: self._load_beacons_async(force=True))
        bcn_ctrl.append(btn_bcn_ref)
        bcn_wrap.append(bcn_ctrl)

        self.lbl_bcn_summary = Gtk.Label(label="Select Beacons tab to load live network beacons (`beaconreport`).", xalign=0, hexpand=True)
        self.lbl_bcn_summary.set_ellipsize(Pango.EllipsizeMode.END)
        self.lbl_bcn_summary.set_valign(Gtk.Align.CENTER)
        self.lbl_bcn_summary.add_css_class("muted")
        bcn_wrap.append(self.lbl_bcn_summary)

        self.bcn_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.bcn_hdr.add_css_class("table-header-row")
        bcn_wrap.append(self.bcn_hdr)
        bcn_wrap.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        sc_bcn = Gtk.ScrolledWindow(vexpand=True)
        self.bcn_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        sc_bcn.set_child(self.bcn_rows)
        bcn_wrap.append(sc_bcn)
        self.lbl_bcn_tab = Gtk.Label(label="📡 Beacons")
        self.nb.append_page(bcn_wrap, self.lbl_bcn_tab)

        # Tab 6: On-Chain Protocol Rules & Network MRC Economics
        proto_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        for m in ("top", "bottom", "start", "end"):
            getattr(proto_wrap, f"set_margin_{m}")(8)

        proto_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.lbl_proto_status = Gtk.Label(label="Select Protocol tab to load on-chain rules (`listprotocolentries`) & MRC stats.", xalign=0, hexpand=True)
        self.lbl_proto_status.set_ellipsize(Pango.EllipsizeMode.END)
        self.lbl_proto_status.set_valign(Gtk.Align.CENTER)
        self.lbl_proto_status.add_css_class("muted")
        btn_open_mrc = Gtk.Button(label="⚡ MRC Calculator")
        btn_open_mrc.add_css_class("mini-btn")
        btn_open_mrc.set_valign(Gtk.Align.CENTER)
        btn_open_mrc.connect("clicked", self._open_mrc_dialog)
        btn_proto_ref = Gtk.Button(label="↻")
        btn_proto_ref.set_valign(Gtk.Align.CENTER)
        btn_proto_ref.set_tooltip_text("Reload protocol rules & MRC stats")
        btn_proto_ref.connect("clicked", lambda *_: self._load_protocol_async(force=True))
        for w_p in (self.lbl_proto_status, btn_open_mrc, btn_proto_ref):
            proto_bar.append(w_p)
        proto_wrap.append(proto_bar)

        sc_proto = Gtk.ScrolledWindow(vexpand=True)
        self.proto_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        sc_proto.set_child(self.proto_box)
        proto_wrap.append(sc_proto)
        self.lbl_proto_tab = Gtk.Label(label="⚖ Protocol & MRC")
        self.nb.append_page(proto_wrap, self.lbl_proto_tab)

        # Tab 7: Raw JSON
        sc_raw = Gtk.ScrolledWindow(vexpand=True)
        self.tv_raw = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.tv_raw.add_css_class("log-view")
        sc_raw.set_child(self.tv_raw)
        self.nb.append_page(sc_raw, Gtk.Label(label="Raw JSON"))

        # ---- Bottom Action Bar ----
        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_inspect_latest = Gtk.Button(label="🧱 Inspect Latest Superblock")
        self.btn_inspect_latest.set_sensitive(False)
        self.btn_inspect_latest.connect("clicked", self._inspect_latest_sb)
        btn_cpid = Gtk.Button(label="🔬 Inspect CPID")
        btn_cpid.connect("clicked", self._open_cpid_inspector)
        btn_copy = Gtk.Button(label="📋 Copy JSON")
        btn_copy.connect("clicked", lambda *_: _copy_clipboard(self._raw_json_text))
        btn_close = Gtk.Button(label="Close")
        btn_close.add_css_class("suggested-action")
        btn_close.connect("clicked", lambda *_: self.close())
        btn_row.append(self.btn_inspect_latest)
        btn_row.append(btn_cpid)
        btn_row.append(Gtk.Box(hexpand=True))
        btn_row.append(btn_copy)
        btn_row.append(btn_close)
        root.append(btn_row)

        self._latest_sb_height = 0
        self._load_async()

    def _open_cpid_inspector(self, *_):
        cpid = str(self._summary.get("cpid") or "").strip()
        if not block_explorer._HEX32_RE.match(cpid):
            cpid = ""
        CpidInspectorDialog(
            self,
            self._node_cfg,
            initial_cpid=cpid,
            is_testnet=self._is_testnet,
            on_inspect_block_query=self._on_inspect_query,
        ).present()

    def _on_lb_toggled(self, btn, lb):
        if self._suppress_lb or not btn.get_active():
            return
        self._lookback = lb
        self._load_async()

    def _set_status(self, text, css="muted"):
        for c in ("muted", "accent", "status-ok", "status-warn", "status-err"):
            self.lbl_status.remove_css_class(c)
        if css:
            self.lbl_status.add_css_class(css)
        self.lbl_status.set_text(str(text))
        self.lbl_status.set_tooltip_text(str(text))

    def _load_async(self):
        self._req_seq += 1
        seq = self._req_seq
        self.btn_refresh.set_sensitive(False)
        self._set_status(f"Querying last {self._lookback} superblocks, convergence & project averages...", "accent")
        cpid = str(self._summary.get("cpid") or "")

        def _worker():
            data, err = block_explorer.fetch_superblock_analysis(
                self._node_cfg, lookback=self._lookback, cpid=cpid, timeout=14.0
            )
            GLib.idle_add(self._on_loaded, seq, data, err)

        threading.Thread(target=_worker, name="gridcoin-sb-analysis", daemon=True).start()

    def _on_loaded(self, seq, data, err):
        if seq != self._req_seq:
            return False
        self.btn_refresh.set_sensitive(True)
        if err or not data:
            self._set_status(f"Superblock analysis failed: {err or 'No data'}", "status-err")
            return False

        self._latest_sb_height = int(data.get("current_height") or 0)
        self.btn_inspect_latest.set_sensitive(self._latest_sb_height > 0 and self._on_inspect_query is not None)

        conv = data.get("convergence") or {}
        st_css = "status-err" if data.get("is_overdue") else ("status-ok" if conv.get("converged") is not False else "status-warn")
        st_txt = (
            f"SB #{self._latest_sb_height:,}  •  {data.get('health_status')}  •  "
            f"Convergence: {conv.get('status_text', 'N/A')}  •  {data.get('count', 0)} superblocks analyzed"
        )
        self._set_status(st_txt, st_css)

        self._render_overview(data)
        self._render_history(data)
        self._render_projects(data)
        self._render_leaderboard(data)
        self._raw_json_text = json.dumps(data.get("raw") or {}, indent=2, default=str)
        self.tv_raw.get_buffer().set_text(self._raw_json_text)
        return False

    def _inspect_latest_sb(self, *_):
        if self._latest_sb_height > 0 and self._on_inspect_query:
            self._on_inspect_query(str(self._latest_sb_height))

    def _on_compare_changed(self, *_):
        if self._suppress_cmp or len(self._history_rows) < 2:
            return
        ia = int(self.dd_cmp_a.get_selected())
        ib = int(self.dd_cmp_b.get_selected())
        if not (0 <= ia < len(self._history_rows) and 0 <= ib < len(self._history_rows)):
            return
        if ia == ib:
            self.lbl_cmp_result.set_text("Select two different superblocks to compare.")
            self.lbl_cmp_result.set_tooltip_text("")
            return
        d = block_explorer.compare_superblock_rows(self._history_rows[ia], self._history_rows[ib])
        if not d:
            return
        parts = []
        if d.get("interval_hours") is not None:
            parts.append(f"Δt {d['interval_hours']:.1f}h ({d['interval_blocks']:,} blks)")
        if d.get("beacons_delta") is not None:
            parts.append(f"Beacons {d['beacons_delta']:+d}")
        if d.get("cpids_delta") is not None:
            parts.append(f"CPIDs {d['cpids_delta']:+d}")
        if d.get("projects_delta") is not None:
            parts.append(f"Projs {d['projects_delta']:+d}")
        if d.get("user_mag_delta") is not None:
            parts.append(f"Your Mag {d['user_mag_delta']:+.2f}")
        txt = "  •  ".join(parts)
        self.lbl_cmp_result.set_text(txt)
        self.lbl_cmp_result.set_tooltip_text(
            f"#{d['prev_height']:,} ({d['prev_date']}) → #{d['latest_height']:,} ({d['latest_date']}): {txt}"
        )

    def _render_overview(self, data):
        clear_box(self.ov_box)
        conv = data.get("convergence") or {}
        diff = data.get("diff")
        latest = data.get("latest") or {}

        # Card 1: Current Superblock & Window Health
        c1 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        c1.add_css_class("card-box")
        c1.append(_make_lbl("SUPERBLOCK HEALTH & CADENCE", css="section-title"))
        g1 = Gtk.Grid(column_spacing=20, row_spacing=5)

        avg_i = data.get("avg_interval_hours")
        min_i = data.get("min_interval_hours")
        max_i = data.get("max_interval_hours")
        cad_txt = f"{avg_i:.2f}h avg  (min {min_i:.1f}h / max {max_i:.1f}h)" if avg_i is not None else "N/A"
        late_c = int(data.get("late_count") or 0)
        b_d_txt, b_d_css = _fmt_delta(data.get("beacon_window_delta"), is_float=False)
        m_d_txt, m_d_css = _fmt_delta(data.get("user_mag_window_delta"), is_float=True)

        rows1 = [
            ("Current Superblock", f"#{int(data.get('current_height') or 0):,}  ({data.get('current_timestamp', '-')})", "accent"),
            ("Age & Health", f"{data.get('age_str', 'N/A')}  —  {data.get('health_status', '-')}", "status-err" if data.get("is_overdue") else "status-ok"),
            ("Pending Superblock Height", f"#{int(data.get('pending_height') or 0):,}" if data.get("pending_height") else "-", "mono"),
            ("Interval Cadence", cad_txt, "mono"),
            ("Late Superblocks (>28h)", f"{late_c} of {max(0, int(data.get('count') or 0) - 1)} intervals", "status-warn" if late_c > 0 else "status-ok"),
            ("Active Beacons (Latest / Window Δ)", f"{int(latest.get('active_beacons') or 0):,}  ({b_d_txt})", b_d_css if latest.get("active_beacons") else "muted"),
            ("Network Magnitude / Projects", f"{float(latest.get('total_magnitude') or 0.0):,.0f} total  •  {int(latest.get('total_projects') or 0)} projects", "mono"),
        ]
        cmeta = data.get("contract_meta") or {}
        if cmeta.get("beacon_participant_count") or cmeta.get("avg_mag"):
            part_s = f"{int(cmeta.get('beacon_participant_count') or 0):,} earning CPIDs"
            if cmeta.get("beacon_count"):
                part_s += f" / {int(cmeta['beacon_count']):,} beacons"
            if cmeta.get("avg_mag"):
                part_s += f"  •  Avg Mag {float(cmeta['avg_mag']):.2f}"
            if cmeta.get("size"):
                part_s += f"  •  Contract {gridcoin_rpc.fmt_bytes(cmeta['size'])}"
            rows1.append(("Contract Participants", part_s, "mono"))
        if cmeta.get("superblock_valid") is not None:
            sv = bool(cmeta["superblock_valid"])
            rows1.append(("Contract Quorum Valid", "Valid (superblock_valid: true)" if sv else "INVALID (superblock_valid: false)", "status-ok" if sv else "status-err"))
        if latest.get("user_magnitude") is not None:
            rows1.append(("Your CPID Magnitude (Window Δ)", f"{latest['user_magnitude']:.2f}  ({m_d_txt})", m_d_css))

        for idx, (k, v, vcss) in enumerate(rows1):
            g1.attach(_make_lbl(f"{k}:", css="muted"), 0, idx, 1, 1)
            g1.attach(_make_lbl(v, css=(vcss, "mono") if vcss != "mono" else "mono", selectable=True, hexpand=True), 1, idx, 1, 1)
        c1.append(g1)
        self.ov_box.append(c1)

        # Card 2: Latest vs Previous Superblock Diff
        if diff:
            c2 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            c2.add_css_class("card-box")
            hdr2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            hdr2.append(
                _make_lbl(
                    f"LATEST vs PREVIOUS SUPERBLOCK (#{diff['latest_height']:,} vs #{diff['prev_height']:,})",
                    css="section-title",
                    hexpand=True,
                )
            )
            btn_delta = Gtk.Button(label="Δ Full Daily Delta →")
            btn_delta.add_css_class("mini-btn")
            btn_delta.set_tooltip_text("Open per-project competition shifts, greylist changes & CPID impact")
            btn_delta.connect("clicked", lambda *_: self.nb.set_current_page(1))
            hdr2.append(btn_delta)
            c2.append(hdr2)
            g2 = Gtk.Grid(column_spacing=20, row_spacing=5)
            d_b_txt, d_b_css = _fmt_delta(diff.get("beacons_delta"), False)
            d_c_txt, d_c_css = _fmt_delta(diff.get("cpids_delta"), False)
            d_m_txt, d_m_css = _fmt_delta(diff.get("total_mag_delta"), True)
            d_p_txt, d_p_css = _fmt_delta(diff.get("projects_delta"), False)
            diff_rows = [
                ("Interval", f"{diff['interval_hours']:.2f} hours  ({diff.get('interval_blocks') or 0:,} blocks)" if diff.get("interval_hours") is not None else "-", "status-warn" if (diff.get("interval_hours") or 0) > block_explorer.SB_LATE_HOURS else "status-ok"),
                ("Active Beacons", f"{diff['beacons_prev']:,}  →  {diff['beacons_now']:,}  ({d_b_txt})", d_b_css),
                ("Total CPIDs", f"{diff['cpids_prev']:,}  →  {diff['cpids_now']:,}  ({d_c_txt})", d_c_css),
                ("Total Magnitude", f"{diff['total_mag_prev']:,.1f}  →  {diff['total_mag_now']:,.1f}  ({d_m_txt})", d_m_css),
                ("Whitelisted Projects", f"{diff['projects_prev']}  →  {diff['projects_now']}  ({d_p_txt})", d_p_css),
            ]
            if diff.get("user_mag_now") is not None and diff.get("user_mag_prev") is not None:
                d_u_txt, d_u_css = _fmt_delta(diff.get("user_mag_delta"), True)
                diff_rows.append(("Your CPID Magnitude", f"{diff['user_mag_prev']:.2f}  →  {diff['user_mag_now']:.2f}  ({d_u_txt})", d_u_css))
            for idx, (k, v, vcss) in enumerate(diff_rows):
                g2.attach(_make_lbl(f"{k}:", css="muted"), 0, idx, 1, 1)
                g2.attach(_make_lbl(v, css=(vcss, "mono"), selectable=True, hexpand=True), 1, idx, 1, 1)
            c2.append(g2)
            self.ov_box.append(c2)

        # Card 3: Scraper Convergence & Quorum Report
        c3 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        c3.add_css_class("card-box")
        c3.append(_make_lbl("SCRAPER CONVERGENCE & QUORUM (convergencereport)", css="section-title"))
        g3 = Gtk.Grid(column_spacing=20, row_spacing=5)
        c_css = "status-ok" if conv.get("converged") is True else ("status-err" if conv.get("converged") is False else "muted")
        sc_summary = f"{conv.get('converged_scrapers', 0)} included / {conv.get('active_scrapers', 0)} total"
        if conv.get("excluded_scrapers_count"):
            sc_summary += f"  •  {conv['excluded_scrapers_count']} excluded"
        if conv.get("not_publishing_count"):
            sc_summary += f"  •  {conv['not_publishing_count']} not publishing"
        if conv.get("min_required"):
            sc_summary += f"  (min required: {conv['min_required']})"

        c_rows = [
            ("Status", conv.get("status_text") or "Unavailable", c_css),
            ("Scrapers", sc_summary, "status-ok" if conv.get("converged_scrapers", 0) > 0 else "muted"),
        ]
        if conv.get("convergence_datetime"):
            c_rows.append(("Convergence Time", conv["convergence_datetime"], "mono"))
        if conv.get("quorum_hash"):
            c_rows.append(("Convergence Hash", conv["quorum_hash"], "mono"))

        conv_p = conv.get("converged_projects") or []
        excl_p = conv.get("excluded_projects") or []
        grey_p = conv.get("greylisted_projects") or []
        if conv_p:
            c_rows.append((f"Converged Projects ({len(conv_p)})", ", ".join(conv_p), "mono"))
        if excl_p:
            c_rows.append((f"Excluded Projects ({len(excl_p)})", ", ".join(excl_p), "status-err"))
        if grey_p:
            g_str = ", ".join(
                f"{g['project_name']} ({'Auto' if 'auto' in g['status'].lower() else g['status']})"
                for g in grey_p
            )
            c_rows.append((f"Greylisted Projects ({len(grey_p)})", g_str, "status-warn"))

        for idx, (k, v, vcss) in enumerate(c_rows):
            g3.attach(_make_lbl(f"{k}:", css="muted"), 0, idx, 1, 1)
            lv = Gtk.Label(label=str(v), xalign=0, selectable=True, wrap=True, hexpand=True)
            for cls in ((vcss, "mono") if vcss != "mono" else ("mono",)):
                lv.add_css_class(cls)
            g3.attach(lv, 1, idx, 1, 1)
        c3.append(g3)

        scrapers = conv.get("scrapers") or []
        if scrapers:
            c3.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
            m_tot = int(conv.get("manifests_count") or 0)
            hdr_lbl = f"ACTIVE SCRAPERS ({len(scrapers)})" + (f"  •  {m_tot} recent manifests cached" if m_tot else "")
            c3.append(_make_lbl(hdr_lbl, css="muted"))
            for sc in scrapers:
                srow = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                st_low = sc["status"].lower()
                if any(tok in st_low for tok in ("includ", "converg", "ok")):
                    s_css = "status-ok"
                elif "exclud" in st_low:
                    s_css = "status-err"
                else:
                    s_css = "status-warn"
                srow.append(_make_lbl(sc["id"], css="mono", selectable=True, hexpand=True, ellipsize=True, tooltip=sc["id"]))
                srow.append(_make_lbl(sc["status"], css=s_css, min_width=100))
                if sc.get("last_seen"):
                    srow.append(_make_lbl(sc["last_seen"], css=("muted", "mono"), min_width=175))
                if sc.get("hash"):
                    srow.append(_make_lbl(sc["hash"], css=("accent", "mono"), min_width=136, tooltip=f"Latest manifest content hash: {sc['hash']}…"))
                c3.append(srow)
        self.ov_box.append(c3)

    def _on_sb_hist_mode(self, *_):
        is_chart = self.tb_sb_chart.get_active()
        self.dd_sb_metric.set_visible(is_chart)
        self.sb_hist_stack.set_visible_child_name("chart" if is_chart else "table")
        if is_chart:
            self._refresh_sb_chart()

    def _refresh_sb_chart(self):
        idx = int(self.dd_sb_metric.get_selected())
        if not (0 <= idx < len(self._sb_metric_specs)):
            idx = 0
        key, label, unit, _rgb = self._sb_metric_specs[idx]
        chron = list(reversed(self._history_rows))
        pts = []
        for r in chron:
            raw_v = r.get(key)
            if raw_v is None:
                continue
            d_key = "delta_beacons" if key == "active_beacons" else ("delta_user_mag" if key == "user_magnitude" else None)
            pts.append({
                "label": block_explorer.format_short_sb_date(r.get("date"), r.get("ts", 0), r["height"]),
                "full_label": f"SB #{r['height']:,}  ({r.get('date') or '-'})",
                "value": float(raw_v),
                "delta": r.get(d_key) if d_key else None,
            })
        self._sb_chart_points = pts
        self._sb_chart_trend = block_explorer.compute_linear_trend(
            [p["value"] for p in pts], step_unit="SB", unit_label=unit
        )
        tdir = self._sb_chart_trend.get("direction", "flat")
        for c in ("muted", "accent", "status-ok", "status-warn", "status-err"):
            self.lbl_sb_trend.remove_css_class(c)
        self.lbl_sb_trend.add_css_class("status-ok" if tdir == "rising" else ("status-err" if tdir == "falling" else "muted"))
        t_sum = self._sb_chart_trend.get("summary") or ""
        self.lbl_sb_trend.set_text(t_sum)
        self.lbl_sb_trend.set_tooltip_text(f"{label} — {t_sum}")
        self.sb_canvas.queue_draw()

    def _draw_sb_chart(self, cr, w, h, hx, hy):
        idx = int(self.dd_sb_metric.get_selected())
        if not (0 <= idx < len(self._sb_metric_specs)):
            idx = 0
        key, label, unit, rgb = self._sb_metric_specs[idx]
        refs = None
        if key == "interval_hours":
            refs = [
                (24.0, "24h target", (0.25, 0.92, 0.50)),
                (28.0, "28h late", (1.0, 0.45, 0.35)),
            ]
        _draw_trend_line_chart(
            cr,
            w,
            h,
            hx,
            hy,
            self._sb_chart_points,
            self._sb_chart_trend,
            value_label=label,
            unit=unit,
            line_rgb=rgb,
            ref_lines=refs,
        )

    def _render_history(self, data):
        rows = data.get("history") or []
        self._history_rows = list(rows)
        self.lbl_hist_tab.set_text(f"Superblock History ({len(rows)})")
        self._refresh_sb_chart()

        # Populate Compare Any 2 Superblocks dropdowns
        self._suppress_cmp = True
        labels = [f"#{r['height']:,} ({(r.get('date') or '')[:10]})" for r in rows] or ["-"]
        self.dd_cmp_a.set_model(Gtk.StringList.new(labels))
        self.dd_cmp_b.set_model(Gtk.StringList.new(labels))
        self.dd_cmp_a.set_selected(0)
        self.dd_cmp_b.set_selected(min(len(labels) - 1, 7 if len(labels) > 7 else (1 if len(labels) > 1 else 0)))
        self._suppress_cmp = False
        self._on_compare_changed()

        has_user = any(r.get("user_magnitude") is not None for r in rows)

        cols = [
            ("HEIGHT", 1.0, 92, False),
            ("DATE (UTC)", 0.0, 152, False),
            ("INTERVAL", 1.0, 74, False),
            ("BEACONS (Δ)", 1.0, 110, False),
            ("CPIDS", 1.0, 68, False),
            ("PROJ", 1.0, 48, False),
        ]
        if has_user:
            cols.append(("YOUR MAG (Δ)", 1.0, 116, False))
        cols.append(("CLIENT", 0.0, 110, True))

        sgs = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in cols]
        clear_box(self.hist_hdr)
        for i, (t, xa, mw, hexp) in enumerate(cols):
            l = _make_lbl(t, xalign=xa, css="muted", min_width=mw, hexpand=hexp)
            sgs[i].add_widget(l)
            self.hist_hdr.append(l)
        sp = Gtk.Label(label="")
        sp.set_size_request(34, -1)
        self.hist_hdr.append(sp)

        clear_box(self.hist_rows)
        if not rows:
            self.hist_rows.append(_make_lbl("No superblock history returned by daemon.", css="muted"))
            return

        for idx, r in enumerate(rows):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")

            iv_h = r.get("interval_hours")
            iv_txt = f"{iv_h:.1f}h" if iv_h is not None else "-"
            iv_css = "status-warn" if r.get("is_late") else ("status-ok" if iv_h is not None else "muted")

            db = r.get("delta_beacons")
            db_s, db_css = _fmt_delta(db, False)
            b_txt = f"{r['active_beacons']:,} ({db_s})" if db is not None else f"{r['active_beacons']:,}"

            cells = [
                (f"#{r['height']:,}", ("accent", "mono"), f"Block hash: {r.get('hash') or '-'}"),
                (r.get("date") or "-", "mono", None),
                (iv_txt, (iv_css, "mono"), f"{r.get('interval_blocks') or 0:,} blocks" if r.get("interval_blocks") else None),
                (b_txt, (db_css if db else "mono", "mono"), None),
                (f"{r['total_cpids']:,}", "mono", None),
                (str(r.get("total_projects") or 0), "mono", None),
            ]
            if has_user:
                um = r.get("user_magnitude")
                du = r.get("delta_user_mag")
                du_s, du_css = _fmt_delta(du, True)
                u_txt = f"{um:.2f} ({du_s})" if (um is not None and du is not None) else (f"{um:.2f}" if um is not None else "-")
                cells.append((u_txt, (du_css if du is not None else "accent", "mono"), None))
            cells.append((r.get("wallet_version") or "-", "muted", None))

            for c_i, (txt, css, tip) in enumerate(cells):
                _t, xa, mw, hexp = cols[c_i]
                l = _make_lbl(txt, xalign=xa, css=css, ellipsize=hexp, hexpand=hexp, min_width=mw, tooltip=tip)
                sgs[c_i].add_widget(l)
                row.append(l)

            btn_i = Gtk.Button(label="ℹ")
            btn_i.add_css_class("mini-btn")
            btn_i.set_tooltip_text(f"Inspect superblock #{r['height']:,} in Block Explorer")
            btn_i.set_sensitive(self._on_inspect_query is not None)
            btn_i.connect("clicked", lambda _b, h=r["height"]: self._on_inspect_query(str(h)) if self._on_inspect_query else None)
            row.append(btn_i)
            self.hist_rows.append(row)

    def _open_project_inspector(self, proj_row, mag_unit):
        ProjectInspectorDialog(
            self,
            self._node_cfg,
            project_row=proj_row,
            magnitude_unit=mag_unit,
            is_testnet=self._is_testnet,
        ).present()

    def _open_project_by_name(self, project_name):
        target = re.sub(r"[^a-z0-9]", "", str(project_name or "").lower())
        for pr in (self._projects_cache or []):
            if re.sub(r"[^a-z0-9]", "", str(pr.get("name") or "").lower()) == target:
                self._open_project_inspector(pr, self._projects_mag_unit)
                return
        ProjectInspectorDialog(
            self,
            self._node_cfg,
            project_name=project_name,
            magnitude_unit=self._projects_mag_unit,
            is_testnet=self._is_testnet,
        ).present()

    def _open_cpid_direct(self, cpid_str):
        CpidInspectorDialog(
            self,
            self._node_cfg,
            initial_cpid=cpid_str,
            is_testnet=self._is_testnet,
            on_inspect_block_query=self._on_inspect_query,
        ).present()

    def _render_projects(self, data):
        projs = data.get("projects") or []
        mag_unit = float(data.get("magnitude_unit") or 0.25)
        self._projects_cache = list(projs)
        self._projects_mag_unit = mag_unit
        self.lbl_proj_tab.set_text(f"Projects & Contract ({len(projs)})")
        self._render_projects_sorted()

    def _on_proj_sort_clicked(self, sort_key):
        if self._proj_sort_key == sort_key:
            self._proj_sort_asc = not self._proj_sort_asc
        else:
            self._proj_sort_key = sort_key
            self._proj_sort_asc = sort_key in ("name", "status")
        self._render_projects_sorted()

    def _render_projects_sorted(self):
        projs = block_explorer.sort_projects(self._projects_cache, self._proj_sort_key, ascending=self._proj_sort_asc)
        mag_unit = self._projects_mag_unit

        cols = [
            ("PROJECT", "name", 0.0, 165, True),
            ("STATUS", "status", 0.0, 118, False),
            ("CPIDS", "cpid_count", 1.0, 56, False),
            ("AVG RAC", "avg_rac", 1.0, 94, False),
            ("TOTAL RAC", "total_rac", 1.0, 112, False),
            ("RAC/1MAG", "rac_per_1_mag", 1.0, 94, False),
            ("YOUR MAG", "user_mag", 1.0, 76, False),
            ("SHARE", "user_share_pct", 1.0, 62, False),
        ]
        sgs = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in cols]
        clear_box(self.proj_hdr)
        for i, (t, skey, xa, mw, hexp) in enumerate(cols):
            arrow = (" ▲" if self._proj_sort_asc else " ▼") if self._proj_sort_key == skey else ""
            btn_h = Gtk.Button(label=f"{t}{arrow}", hexpand=hexp)
            btn_h.add_css_class("flat")
            btn_h.add_css_class("mini-btn")
            btn_h.set_size_request(mw, -1)
            btn_h.set_tooltip_text(f"Sort by {t}")
            btn_h.connect("clicked", lambda _b, k=skey: self._on_proj_sort_clicked(k))
            sgs[i].add_widget(btn_h)
            self.proj_hdr.append(btn_h)
        sp = Gtk.Label(label="")
        sp.set_size_request(34, -1)
        self.proj_hdr.append(sp)

        clear_box(self.proj_rows)
        if not projs:
            self.proj_rows.append(_make_lbl("No project contract averages reported by daemon.", css="muted"))
            return

        for idx, p in enumerate(projs):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")

            st = p.get("status") or "Active"
            st_low = st.lower()
            st_css = "status-warn" if "grey" in st_low else ("status-err" if ("remov" in st_low or "exclud" in st_low) else "status-ok")
            um = float(p.get("user_mag") or 0.0)
            ar = float(p.get("avg_rac") or 0.0)
            tr = float(p.get("total_rac") or 0.0)
            cp = int(p.get("cpid_count") or 0)
            r1m = float(p.get("rac_per_1_mag") or 0.0)
            sh = float(p.get("user_share_pct") or 0.0)
            dname = p.get("display_name") or p["name"]
            tip = f"{dname} ({p['name']})" + (f"\n{p['display_url']}" if p.get("display_url") else "")

            cells = [
                (dname, "accent" if um > 0 else None, tip),
                (st, st_css, p.get("whitelist_status") or st),
                (f"{cp:,}" if cp > 0 else "-", "mono" if cp > 0 else "muted", None),
                (f"{ar:,.0f}" if ar > 0 else "-", "mono" if ar > 0 else "muted", None),
                (f"{tr:,.0f}" if tr > 0 else "-", "mono" if tr > 0 else "muted", None),
                (f"{r1m:,.0f}" if r1m > 0 else "-", ("status-ok", "mono") if r1m > 0 else "muted", f"RAC needed for +1 Magnitude (pool {p.get('project_mag_pool', 0):,.1f})" if r1m > 0 else None),
                (f"{um:.2f}" if um > 0 else "-", ("accent", "mono") if um > 0 else "muted", None),
                (f"{sh:.1f}%" if sh > 0 else "-", "mono" if sh > 0 else "muted", None),
            ]
            for c_i, (txt, css, ctip) in enumerate(cells):
                _t, _sk, xa, mw, hexp = cols[c_i]
                l = _make_lbl(txt, xalign=xa, css=css, ellipsize=hexp, hexpand=hexp, min_width=mw, tooltip=ctip)
                sgs[c_i].add_widget(l)
                row.append(l)

            btn_i = Gtk.Button(label="ℹ")
            btn_i.add_css_class("mini-btn")
            btn_i.set_tooltip_text(f"Open Project Explorer & What-If RAC Calculator for {dname}")
            btn_i.connect("clicked", lambda _b, pr=p, mu=mag_unit: self._open_project_inspector(pr, mu))
            row.append(btn_i)
            self.proj_rows.append(row)

    def _render_leaderboard(self, data):
        lb = data.get("leaderboard") or {}
        top = lb.get("top_cpids") or []
        tot_p = int(lb.get("total_participants") or 0)
        unit = "tGRC" if self._is_testnet else "GRC"
        self.lbl_lb_tab.set_text(f"🏆 Leaderboard ({tot_p:,})" if tot_p else "🏆 Leaderboard")

        clear_box(self.lb_rank_card)
        self.lb_rank_card.append(_make_lbl("NETWORK RESEARCHER RANKING (currentcontractaverage)", css="section-title"))
        if not lb.get("available"):
            self.lb_rank_card.append(_make_lbl("Daemon did not include contract.magnitudes in currentcontractaverage.", css="muted"))
        else:
            avg_m = float(lb.get("avg_mag") or 0.0)
            tot_m = float(lb.get("total_magnitude") or 0.0)
            if lb.get("user_rank"):
                ur = int(lb["user_rank"])
                upct = float(lb.get("user_percentile") or 0.0)
                umag = float(lb.get("user_mag") or 0.0)
                vs_avg = lb.get("user_vs_avg_pct")
                vs_s = f"  ({vs_avg:+.1f}% vs network avg {avg_m:.2f})" if vs_avg is not None else ""
                rank_lbl = _make_lbl(
                    f"★ Your Rank: #{ur:,} / {tot_p:,}  (Top {upct:.1f}%)  •  Mag {umag:.2f}{vs_s}",
                    css=("accent", "mono"),
                    selectable=True,
                )
                self.lb_rank_card.append(rank_lbl)
            else:
                self.lb_rank_card.append(_make_lbl(
                    f"Active Earning Researchers: {tot_p:,}  •  Avg Magnitude: {avg_m:.2f}  •  Total Magnitude: {tot_m:,.0f}",
                    css="mono",
                ))

        cols = [
            ("RANK", 1.0, 62, False),
            ("CPID", 0.0, 260, True),
            ("MAGNITUDE", 1.0, 110, False),
            ("NET SHARE", 1.0, 92, False),
            (f"EST. {unit}/DAY", 1.0, 120, False),
        ]
        sgs = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in cols]
        clear_box(self.lb_hdr)
        for i, (t, xa, mw, hexp) in enumerate(cols):
            l = _make_lbl(t, xalign=xa, css="muted", min_width=mw, hexpand=hexp)
            sgs[i].add_widget(l)
            self.lb_hdr.append(l)
        sp = Gtk.Label(label="")
        sp.set_size_request(34, -1)
        self.lb_hdr.append(sp)

        clear_box(self.lb_rows)
        if not top:
            self.lb_rows.append(_make_lbl("No CPID leaderboard data available.", css="muted"))
            return

        for idx, item in enumerate(top):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")
            is_u = bool(item.get("is_user"))
            cpid_disp = f"★ {item['cpid']} (YOU)" if is_u else item["cpid"]
            cells = [
                (f"#{item['rank']}", ("accent", "mono") if (is_u or item["rank"] <= 3) else "mono"),
                (cpid_disp, ("accent", "mono") if is_u else "mono"),
                (f"{item['magnitude']:,.2f}", ("accent", "mono") if is_u else "mono"),
                (f"{item['share_pct']:.2f}%", "mono"),
                (f"{item['est_daily_grc']:,.2f} {unit}", ("status-ok", "mono")),
            ]
            for c_i, (txt, css) in enumerate(cells):
                _t, xa, mw, hexp = cols[c_i]
                l = _make_lbl(txt, xalign=xa, css=css, ellipsize=hexp, hexpand=hexp, min_width=mw, selectable=(c_i == 1), tooltip=item["cpid"] if c_i == 1 else None)
                sgs[c_i].add_widget(l)
                row.append(l)

            btn_c = Gtk.Button(label="🔬")
            btn_c.add_css_class("mini-btn")
            btn_c.set_tooltip_text(f"Inspect CPID {item['cpid']}")
            btn_c.connect("clicked", lambda _b, c=item["cpid"]: self._open_cpid_direct(c))
            row.append(btn_c)
            self.lb_rows.append(row)

    # ---- Lazy-loaded Tab 2 (Δ Daily Delta), Tab 6 (Beacons) & Tab 7 (Protocol Rules & Network MRC) ----

    def _on_sb_tab_switched(self, _nb, _page, page_num):
        if page_num == 1:
            self.delta_pane.ensure_loaded(force=False)
        elif page_num == 5:
            self._load_beacons_async(force=False)
        elif page_num == 6:
            self._load_protocol_async(force=False)

    def _on_beacon_filter_toggled(self, btn, fkey):
        if not btn.get_active() or fkey == self._beacons_filter:
            return
        self._beacons_filter = fkey
        self._render_beacons_table()

    def _load_beacons_async(self, force=False):
        if not force and self._beacons_data is not None:
            return
        self._beacons_seq += 1
        seq = self._beacons_seq
        self.lbl_bcn_summary.set_text("Loading network beacons (`beaconreport`)...")

        def _worker():
            data, err = block_explorer.fetch_beacons_report(self._node_cfg, timeout=16.0)
            GLib.idle_add(self._on_beacons_loaded, seq, data, err)

        threading.Thread(target=_worker, name="gridcoin-beacons-report", daemon=True).start()

    def _on_beacons_loaded(self, seq, data, err):
        if seq != self._beacons_seq:
            return False
        if err or not data:
            self.lbl_bcn_summary.set_text(f"beaconreport unavailable: {err or 'No data'}")
            return False
        self._beacons_data = data
        self.lbl_bcn_tab.set_text(f"📡 Beacons ({data['total']:,})")
        self._render_beacons_table()
        return False

    def _render_beacons_table(self):
        data = self._beacons_data
        if not data:
            return
        q = self.e_bcn_search.get_text().strip().lower()
        fk = self._beacons_filter
        matched = []
        for b in (data.get("beacons") or []):
            if fk == "active" and not b["is_active"]:
                continue
            if fk == "pending" and not b["is_pending"]:
                continue
            if fk == "expiring" and not b["expiring_soon"]:
                continue
            if q and (q not in b["cpid"].lower()) and (q not in b["address"].lower()):
                continue
            matched.append(b)

        sum_txt = (
            f"Total: {data['total']:,}  •  Active: {data['active']:,}  •  Pending: {data['pending']:,}  •  "
            f"Expiring ≤30d: {data['expiring_30d']:,}  •  Recent 30d: {data['recent_30d']:,}  •  Showing {min(200, len(matched))}/{len(matched):,}"
        )
        self.lbl_bcn_summary.set_text(sum_txt)
        self.lbl_bcn_summary.set_tooltip_text(sum_txt)

        cols = [
            ("CPID", 0.0, 238, False),
            ("ADDRESS", 0.0, 240, True),
            ("STATUS", 0.0, 92, False),
            ("REGISTERED (UTC)", 0.0, 148, False),
            ("AGE", 1.0, 74, False),
        ]
        sgs = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in cols]
        clear_box(self.bcn_hdr)
        for i, (t, xa, mw, hexp) in enumerate(cols):
            l = _make_lbl(t, xalign=xa, css="muted", min_width=mw, hexpand=hexp)
            sgs[i].add_widget(l)
            self.bcn_hdr.append(l)
        sp = Gtk.Label(label="")
        sp.set_size_request(70, -1)
        self.bcn_hdr.append(sp)

        clear_box(self.bcn_rows)
        if not matched:
            self.bcn_rows.append(_make_lbl("No beacons match the current filter.", css="muted"))
            return

        for idx, b in enumerate(matched[:200]):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")

            st_txt = b["status_text"]
            if b["expiring_soon"]:
                st_txt = f"Exp {b['days_left']:.0f}d"
                st_css = "status-warn"
            elif b["is_pending"]:
                st_css = "accent"
            elif b["is_active"]:
                st_css = "status-ok"
            else:
                st_css = "muted"
            age_s = f"{b['age_days']:,.0f}d" if b.get("age_days") is not None else "-"
            cells = [
                (b["cpid"], "mono"),
                (b["address"], "mono"),
                (st_txt, (st_css, "mono")),
                (b["registered_utc"], "mono"),
                (age_s, "mono"),
            ]
            for c_i, (txt, css) in enumerate(cells):
                _t, xa, mw, hexp = cols[c_i]
                l = _make_lbl(txt, xalign=xa, css=css, ellipsize=hexp, hexpand=hexp, min_width=mw, selectable=(c_i in (0, 1)), tooltip=txt if c_i in (0, 1) else None)
                sgs[c_i].add_widget(l)
                row.append(l)

            btn_c = Gtk.Button(label="🔬")
            btn_c.add_css_class("mini-btn")
            btn_c.set_tooltip_text(f"Inspect CPID {b['cpid']}")
            btn_c.connect("clicked", lambda _b, c=b["cpid"]: self._open_cpid_direct(c))
            btn_cp = Gtk.Button(label="📋")
            btn_cp.add_css_class("mini-btn")
            btn_cp.set_tooltip_text("Copy GRC address")
            btn_cp.connect("clicked", lambda _b, a=b["address"]: _copy_clipboard(a))
            row.append(btn_c)
            row.append(btn_cp)
            self.bcn_rows.append(row)

        if len(matched) > 200:
            self.bcn_rows.append(_make_lbl(f"Showing first 200 of {len(matched):,} matching beacons — narrow your search filter to see more.", css="muted"))

    def _open_mrc_dialog(self, *_):
        from gui.gtk_ops_dialogs import MrcClaimDialog

        MrcClaimDialog(self, self._node_cfg, summary=self._summary).present()

    def _load_protocol_async(self, force=False):
        if not force and self._proto_data is not None:
            return
        self._proto_seq += 1
        seq = self._proto_seq
        self.lbl_proto_status.set_text("Loading on-chain protocol directives (`listprotocolentries`) & network MRC stats...")

        def _worker():
            data, err = block_explorer.fetch_protocol_rules(self._node_cfg, timeout=14.0)
            GLib.idle_add(self._on_protocol_loaded, seq, data, err)

        threading.Thread(target=_worker, name="gridcoin-protocol-rules", daemon=True).start()

    def _on_protocol_loaded(self, seq, data, err):
        if seq != self._proto_seq:
            return False
        if err or not data:
            self.lbl_proto_status.set_text(f"Protocol rules unavailable: {err or 'No data'}")
            return False
        self._proto_data = data
        proto = data.get("protocol") or {}
        unit = "tGRC" if self._is_testnet else "GRC"
        self.lbl_proto_status.set_text(
            f"Active Directives: {proto.get('active_count', 0)}  •  Mag Unit: {float(data.get('magnitude_unit') or 0.25):.5f} {unit}/Mag/day"
        )
        self._render_protocol_tab(data)
        return False

    def _load_recent_net_mrc_async(self, btn):
        from core import node_ops

        btn.set_sensitive(False)
        btn.set_label("Loading 7d MRC stats…")

        def _worker():
            info, low_h, err = node_ops.fetch_recent_mrc_stats(self._node_cfg, cpid="*", lookback_days=7, timeout=20.0)
            GLib.idle_add(self._on_recent_net_mrc_loaded, info, low_h, err)

        threading.Thread(target=_worker, name="gridcoin-mrc-7d", daemon=True).start()

    def _on_recent_net_mrc_loaded(self, info, low_h, err):
        if not self._proto_data:
            return False
        self._proto_data["network_mrc"] = info
        self._proto_data["network_mrc_low_height"] = low_h
        self._proto_data["mrc_err"] = err or ""
        self._render_protocol_tab(self._proto_data)
        return False

    def _render_protocol_tab(self, data):
        clear_box(self.proto_box)
        proto = data.get("protocol") or {}
        net_mrc = data.get("network_mrc") or {}
        unit = "tGRC" if self._is_testnet else "GRC"

        # Card 1: On-Chain Protocol Governance Directives
        c1 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        c1.add_css_class("card-box")
        c1.append(_make_lbl(f"ON-CHAIN PROTOCOL DIRECTIVES (listprotocolentries — {proto.get('active_count', 0)} active)", css="section-title"))
        entries = proto.get("entries") or []
        if not entries:
            c1.append(_make_lbl(data.get("protocol_err") or "No protocol entries returned by daemon.", css="muted"))
        else:
            for idx, e in enumerate(entries):
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
                card.add_css_class("table-row")
                if idx % 2 == 1:
                    card.add_css_class("table-row-alt")

                top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                st_css = "muted" if e["is_deleted"] else "accent"
                top.append(_make_lbl(e["key"], css=(st_css, "mono"), min_width=240, selectable=True))
                top.append(_make_lbl(e["display_value"], css=("muted" if e["is_deleted"] else "status-ok", "mono"), hexpand=True, ellipsize=True, selectable=True, tooltip=e["raw_value"]))
                top.append(_make_lbl(e["status"], css="muted" if e["is_deleted"] else "status-ok", min_width=64))
                top.append(_make_lbl(e["time_utc"], css=("muted", "mono"), min_width=155))
                if e.get("tx_hash"):
                    btn_cp = Gtk.Button(label="📋")
                    btn_cp.add_css_class("mini-btn")
                    btn_cp.set_tooltip_text(f"Copy directive TxID: {e['tx_hash']}")
                    btn_cp.connect("clicked", lambda _b, h=e["tx_hash"]: _copy_clipboard(h))
                    top.append(btn_cp)
                card.append(top)

                desc_lbl = _make_lbl(e["description"], css="muted", ellipsize=True, hexpand=True, tooltip=e["description"])
                card.append(desc_lbl)
                c1.append(card)
        self.proto_box.append(c1)

        # Card 2: MRC Protocol Economics + Optional Bounded 7d Network MRC Stats
        c2 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        c2.add_css_class("card-box")
        hdr2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        hdr2.append(_make_lbl("MRC PROTOCOL ECONOMICS", css="section-title", hexpand=True))
        btn_7d = Gtk.Button(label="📊 Load Last 7d Network MRC Stats")
        btn_7d.add_css_class("mini-btn")
        btn_7d.set_tooltip_text("Runs bounded `getmrcinfo false '*' <tip-6720>` (avoids heavy full-chain V12 scan)")
        btn_7d.connect("clicked", self._load_recent_net_mrc_async)
        hdr2.append(btn_7d)
        c2.append(hdr2)
        g2 = Gtk.Grid(column_spacing=20, row_spacing=5)
        mrc_rows = [
            ("MRC Fee Protocol Rule", "Min interval: 14 days  •  Fee = 40% × (14 / days)  •  Split: 80% Foundation / 20% Staker", "accent"),
            ("Fee Examples", "14d → 40.0%  •  28d → 20.0%  •  56d → 10.0%  •  90d → 6.2%  •  180d → 3.1%", "mono"),
        ]
        if net_mrc.get("available"):
            lh = int(data.get("network_mrc_low_height") or 0)
            win_s = f" (since block #{lh:,})" if lh > 0 else ""
            mrc_rows.extend([
                (f"MRCs Paid (7d{win_s})", f"{int(net_mrc.get('total_mrcs_paid') or 0):,}  ({int(net_mrc.get('total_mrcs_fee_boosted') or 0):,} fee-boosted)", "mono"),
                ("Research Claimed (7d)", f"{float(net_mrc.get('total_research_rewards') or 0.0):,.2f} {unit}", "mono"),
                ("Net Paid to Researchers", f"{float(net_mrc.get('total_net_paid') or 0.0):,.2f} {unit}", "status-ok"),
                ("Foundation (80%) / Staker (20%)", f"{float(net_mrc.get('total_foundation_fees') or 0.0):,.2f} / {float(net_mrc.get('total_staker_fees') or 0.0):,.2f} {unit}", "status-warn"),
                ("Average Effective MRC Fee", f"{float(net_mrc.get('avg_fee_pct') or 0.0):.2f}%  (Fee Boosts: {float(net_mrc.get('total_fee_boost') or 0.0):,.2f} {unit})", "accent"),
            ])
        elif data.get("mrc_err"):
            mrc_rows.append(("7d Network MRC Stats", data["mrc_err"], "status-err"))
        else:
            mrc_rows.append(("7d Network MRC Stats", "On-demand only (click button above — avoids heavy full-chain V12 scan on daemon).", "muted"))
        for idx, (k, v, css) in enumerate(mrc_rows):
            g2.attach(_make_lbl(f"{k}:", css="muted"), 0, idx, 1, 1)
            g2.attach(_make_lbl(v, css=(css, "mono") if css != "mono" else "mono", selectable=True, hexpand=True), 1, idx, 1, 1)
        c2.append(g2)
        self.proto_box.append(c2)
