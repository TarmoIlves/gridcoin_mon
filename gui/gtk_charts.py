"""GTK 4 native Cairo Statistics & Analytics Charts dialog (zero pip dependencies).

Provides 5 interactive charts with mouse hover tooltips and timeframe switching:
  1. Staking & POR Earnings + Cumulative GRC Curve
  2. Staking Frequency & Actual vs Estimated Stake Interval
  3. UTXO Size Distribution Histogram (Mature vs Immature)
  4. Live Network Traffic (RX/TX KB/s + cumulative totals)
  5. Local Node Metrics History (Magnitude, Pending Research, Difficulty, Net Weight)
"""

import math
import threading
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk

from core import analytics, gridcoin_rpc
from gui.gtk_theme import scale_dialog_size, style_dialog_window


def _attach_escape(win):
    kc = Gtk.EventControllerKey()
    kc.connect("key-pressed", lambda _c, kv, _kc, _st: (win.close(), True)[1] if kv == Gdk.KEY_Escape else False)
    win.add_controller(kc)


def _fmt_short_num(val):
    v = float(val or 0.0)
    av = abs(v)
    if av >= 1_000_000:
        return f"{v / 1_000_000:.2f}M"
    if av >= 10_000:
        return f"{v / 1_000:.1f}k"
    if av >= 100:
        return f"{v:.0f}"
    if av >= 10:
        return f"{v:.1f}"
    return f"{v:.2f}"


class _CairoChartCanvas(Gtk.DrawingArea):
    """Reusable Cairo chart canvas with hover tracking and dark-theme styling."""

    def __init__(self, draw_callback):
        super().__init__(hexpand=True, vexpand=True)
        self._draw_cb = draw_callback
        self._hover_x = None
        self._hover_y = None
        self.set_content_width(640)
        self.set_content_height(320)
        self.set_draw_func(self._on_draw)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("leave", self._on_leave)
        self.add_controller(motion)

    def _on_motion(self, _ctrl, x, y):
        self._hover_x = x
        self._hover_y = y
        self.queue_draw()

    def _on_leave(self, *_):
        self._hover_x = None
        self._hover_y = None
        self.queue_draw()

    def _on_draw(self, _area, cr, width, height):
        # Soft dark card canvas background
        cr.set_source_rgba(0.04, 0.07, 0.12, 0.65)
        cr.rectangle(0, 0, width, height)
        cr.fill()
        self._draw_cb(cr, width, height, self._hover_x, self._hover_y)


def _draw_empty(cr, w, h, message):
    cr.set_source_rgba(0.75, 0.82, 0.90, 0.85)
    cr.select_font_face("Sans", 0, 0)
    cr.set_font_size(13)
    ext = cr.text_extents(message)
    cr.move_to((w - ext.width) / 2.0, h / 2.0)
    cr.show_text(message)


def _draw_grid_and_axes(cr, left, top, plot_w, plot_h, max_y, steps=4, right_max_y=None):
    cr.select_font_face("Monospace", 0, 0)
    cr.set_font_size(10)
    for i in range(steps + 1):
        frac = i / float(steps)
        y = top + plot_h * (1.0 - frac)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.09 if i > 0 else 0.25)
        cr.set_line_width(1.0)
        cr.move_to(left, y)
        cr.line_to(left + plot_w, y)
        cr.stroke()

        lbl = _fmt_short_num(max_y * frac)
        ext = cr.text_extents(lbl)
        cr.set_source_rgba(0.72, 0.80, 0.88, 0.85)
        cr.move_to(max(4, left - ext.width - 8), y + 4)
        cr.show_text(lbl)

        if right_max_y is not None:
            rlbl = _fmt_short_num(right_max_y * frac)
            cr.set_source_rgba(0.75, 0.58, 1.0, 0.9)
            cr.move_to(left + plot_w + 8, y + 4)
            cr.show_text(rlbl)


def _draw_tooltip(cr, w, h, anchor_x, anchor_y, lines):
    if not lines:
        return
    cr.select_font_face("Monospace", 0, 0)
    cr.set_font_size(11)
    pad_x, pad_y = 9, 7
    line_h = 16
    box_w = max(cr.text_extents(ln).width for ln in lines) + 2 * pad_x
    box_h = len(lines) * line_h + 2 * pad_y - 3
    tx = anchor_x + 14
    if tx + box_w > w - 8:
        tx = anchor_x - box_w - 14
    tx = max(8, min(tx, w - box_w - 8))
    ty = max(8, min(anchor_y - box_h / 2.0, h - box_h - 8))

    cr.set_source_rgba(0.05, 0.08, 0.14, 0.94)
    cr.rectangle(tx, ty, box_w, box_h)
    cr.fill()
    cr.set_source_rgba(0.0, 0.84, 1.0, 0.85)
    cr.set_line_width(1.2)
    cr.rectangle(tx, ty, box_w, box_h)
    cr.stroke()

    cr.set_source_rgba(0.95, 0.97, 1.0, 1.0)
    for idx, ln in enumerate(lines):
        cr.move_to(tx + pad_x, ty + pad_y + 11 + idx * line_h)
        cr.show_text(ln)


class StatisticsDialog(Gtk.Window):
    """Interactive Statistics & Analytics Charts window (GTK 4 Cairo)."""

    def __init__(self, parent, node_cfg, summary=None):
        w, h = scale_dialog_size(parent, 920, 620)
        node_name = (node_cfg or {}).get("name") or (node_cfg or {}).get("host") or "Node"
        is_test = bool((summary or {}).get("is_testnet")) or (node_cfg or {}).get("network") == "testnet"
        tag = " [TESTNET]" if is_test else ""
        super().__init__(
            title=f"Statistics & Analytics — {node_name}{tag}",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)
        self.connect("close-request", self._on_close)

        self._node_cfg = dict(node_cfg or {})
        self._summary = dict(summary or {})
        self._tf = "30d"
        self._bundle = None
        self._metrics = None
        self._trend_metric = "magnitude"
        self._traffic_timer_id = None
        self._closing = False

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(14)
        self.set_child(root)

        # Top control bar (Timeframe selector + Refresh)
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.lbl_status = Gtk.Label(label="Loading wallet & network analytics...", xalign=0, hexpand=True, wrap=True)
        self.lbl_status.add_css_class("accent")
        top.append(self.lbl_status)

        self._tf_buttons = {}
        tf_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        tf_box.add_css_class("linked")
        for key, lbl in (("7d", "7d"), ("30d", "30d"), ("90d", "90d"), ("all", "All")):
            b = Gtk.ToggleButton(label=lbl)
            b.set_active(key == self._tf)
            b.connect("toggled", self._on_tf_toggled, key)
            tf_box.append(b)
            self._tf_buttons[key] = b
        top.append(tf_box)

        self.btn_refresh = Gtk.Button(label="↻ Refresh")
        self.btn_refresh.connect("clicked", lambda *_: self._load_async())
        top.append(self.btn_refresh)
        root.append(top)

        # Notebook with 5 Cairo chart tabs
        self.nb = Gtk.Notebook(vexpand=True)
        root.append(self.nb)

        # Tab 1: Earnings & Cumulative
        self.lbl_earn_kpi = Gtk.Label(label="", xalign=0, wrap=True)
        self.lbl_earn_kpi.add_css_class("muted")
        self.cv_earnings = _CairoChartCanvas(self._draw_earnings)
        self.nb.append_page(self._wrap_tab(self.lbl_earn_kpi, self.cv_earnings), Gtk.Label(label="💰 Earnings"))

        # Tab 2: Staking Frequency
        self.lbl_freq_kpi = Gtk.Label(label="", xalign=0, wrap=True)
        self.lbl_freq_kpi.add_css_class("muted")
        self.cv_freq = _CairoChartCanvas(self._draw_frequency)
        self.nb.append_page(self._wrap_tab(self.lbl_freq_kpi, self.cv_freq), Gtk.Label(label="⏱ Staking Freq"))

        # Tab 3: UTXO Histogram
        self.lbl_utxo_kpi = Gtk.Label(label="", xalign=0, wrap=True)
        self.lbl_utxo_kpi.add_css_class("muted")
        self.cv_utxo = _CairoChartCanvas(self._draw_utxo)
        self.nb.append_page(self._wrap_tab(self.lbl_utxo_kpi, self.cv_utxo), Gtk.Label(label="🪙 UTXOs"))

        # Tab 4: Live Network Traffic
        self.lbl_traf_kpi = Gtk.Label(label="", xalign=0, wrap=True)
        self.lbl_traf_kpi.add_css_class("muted")
        self.cv_traffic = _CairoChartCanvas(self._draw_traffic)
        self.nb.append_page(self._wrap_tab(self.lbl_traf_kpi, self.cv_traffic), Gtk.Label(label="📡 Net Traffic"))

        # Tab 5: Local Node Trends (metrics_history.jsonl)
        trend_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.lbl_trend_kpi = Gtk.Label(label="", xalign=0, hexpand=True, wrap=True)
        self.lbl_trend_kpi.add_css_class("muted")
        self.dd_trend = Gtk.DropDown.new_from_strings([
            "Magnitude",
            "Pending Research (Sawtooth)",
            "Network Difficulty",
            "Net Weight (GRC)",
        ])
        self._trend_keys = ["magnitude", "pending_reward", "difficulty", "net_weight"]
        self.dd_trend.connect("notify::selected", self._on_trend_changed)
        trend_bar.append(self.lbl_trend_kpi)
        trend_bar.append(self.dd_trend)
        self.cv_trends = _CairoChartCanvas(self._draw_trends)
        self.nb.append_page(self._wrap_tab(trend_bar, self.cv_trends), Gtk.Label(label="📈 Node Trends"))

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_close = Gtk.Button(label="Close")
        btn_close.connect("clicked", lambda *_: self.close())
        btn_row.append(btn_close)
        root.append(btn_row)

        self._load_async()
        self._traffic_timer_id = GLib.timeout_add_seconds(5, self._poll_traffic_tick)

    def _wrap_tab(self, header_widget, canvas):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for m in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{m}")(10)
        box.append(header_widget)
        box.append(canvas)
        return box

    def _on_close(self, *_):
        self._closing = True
        if self._traffic_timer_id is not None:
            try:
                GLib.source_remove(self._traffic_timer_id)
            except Exception:
                pass
            self._traffic_timer_id = None
        return False

    def _on_tf_toggled(self, btn, key):
        if not btn.get_active():
            if self._tf == key:
                btn.set_active(True)
            return
        if self._tf == key:
            return
        self._tf = key
        for k, b in self._tf_buttons.items():
            if k != key and b.get_active():
                b.set_active(False)
        self._refresh_views()

    def _on_trend_changed(self, *_):
        idx = self.dd_trend.get_selected()
        if 0 <= idx < len(self._trend_keys):
            self._trend_metric = self._trend_keys[idx]
            self.cv_trends.queue_draw()

    def _load_async(self):
        self.btn_refresh.set_sensitive(False)
        self.lbl_status.set_text("Fetching transactions, UTXOs & network totals...")

        def _worker():
            bundle, err = analytics.fetch_analytics_bundle(self._node_cfg, tx_limit=1000)
            GLib.idle_add(self._on_loaded, bundle, err)

        threading.Thread(target=_worker, name="gridcoin-charts", daemon=True).start()

    def _on_loaded(self, bundle, err):
        if self._closing:
            return False
        self.btn_refresh.set_sensitive(True)
        if err or not bundle:
            self.lbl_status.set_text(f"Analytics error: {err or 'No data'}")
            return False
        self._bundle = bundle
        self._refresh_views()
        return False

    def _poll_traffic_tick(self):
        if self._closing or not self._bundle:
            return not self._closing
        # Only sample live traffic when user is viewing Network Traffic tab (page 3)
        if self.nb.get_current_page() != 3:
            return True

        def _worker():
            try:
                nt = gridcoin_rpc.rpc_call(self._node_cfg, "getnettotals", [], timeout=4.0)
            except Exception:
                return
            if not isinstance(nt, dict):
                return
            chain = self._bundle.get("chain") or "main"
            nkey = analytics.node_metrics_key(self._node_cfg, chain=chain)
            samples = analytics.record_traffic_sample(nkey, nt.get("totalbytesrecv", 0), nt.get("totalbytessent", 0))
            GLib.idle_add(self._on_traffic_updated, nt, samples)

        threading.Thread(target=_worker, daemon=True).start()
        return True

    def _on_traffic_updated(self, nt, samples):
        if self._closing or not self._bundle:
            return False
        self._bundle["bytes_recv"] = int(nt.get("totalbytesrecv") or 0)
        self._bundle["bytes_sent"] = int(nt.get("totalbytessent") or 0)
        self._bundle["traffic"] = samples
        self._update_traffic_kpi()
        self.cv_traffic.queue_draw()
        return False

    def _days(self):
        return analytics.TIMEFRAME_DAYS.get(self._tf)

    def _refresh_views(self):
        if not self._bundle:
            return
        days = self._days()
        unit = self._bundle["unit"]
        chain = self._bundle["chain"]

        self._earn = analytics.build_earnings_series(self._bundle["txs"], days=days)
        self._freq = analytics.build_stake_frequency(
            self._bundle["txs"], days=days, expected_time_sec=self._bundle.get("expected_time")
        )
        self._utxo_hist = analytics.build_utxo_histogram(self._bundle["utxos"])
        self._metrics = analytics.load_metrics_series(self._node_cfg, chain=chain, days=days)

        tf_lbl = self._tf.upper()
        self.lbl_status.set_text(
            f"Timeframe: {tf_lbl}  •  Loaded {len(self._bundle['txs'])} txs & {len(self._bundle['utxos'])} UTXOs"
        )
        self.lbl_earn_kpi.set_text(
            f"Total Earned ({tf_lbl}): +{self._earn['total_grc']:,.2f} {unit}  •  "
            f"Stakes: {self._earn['total_stakes']}  •  Avg/day: +{self._earn['avg_per_day']:,.2f} {unit}  •  "
            f"Bars: Staked (cyan) / POR (gold)  |  Line: Cumulative {unit} (purple)"
        )
        self.lbl_freq_kpi.set_text(
            f"Stakes ({tf_lbl}): {self._freq['total_stakes']}  •  "
            f"Actual Avg Interval: {self._freq['avg_interval_str']}  •  "
            f"Median: {self._freq['median_interval_str']}  •  "
            f"Daemon Est. Time-to-Stake: {self._freq['expected_time_str']}"
        )
        us = self._utxo_hist["summary"]
        self.lbl_utxo_kpi.set_text(
            f"Total: {us['total_count']} UTXOs ({us['total_grc']:,.2f} {unit})  •  "
            f"Mature (>16h, green): {us['mature_count']} ({us['mature_grc']:,.2f})  •  "
            f"Immature (amber): {us['immature_count']} ({us['immature_grc']:,.2f})"
        )
        self._update_traffic_kpi()
        self.lbl_trend_kpi.set_text(
            f"Recorded local history samples ({tf_lbl}): {self._metrics['count']}  "
            f"(metrics_history.jsonl, sampled every 15 min)"
        )

        for cv in (self.cv_earnings, self.cv_freq, self.cv_utxo, self.cv_traffic, self.cv_trends):
            cv.queue_draw()

    def _update_traffic_kpi(self):
        if not self._bundle:
            return
        tr = self._bundle.get("traffic") or []
        last = tr[-1] if tr else {"rx_kbs": 0.0, "tx_kbs": 0.0}
        self.lbl_traf_kpi.set_text(
            f"Total Recv: {gridcoin_rpc.fmt_bytes(self._bundle['bytes_recv'])}  •  "
            f"Total Sent: {gridcoin_rpc.fmt_bytes(self._bundle['bytes_sent'])}  •  "
            f"Live RX (cyan): {last['rx_kbs']:.2f} KB/s  •  TX (amber): {last['tx_kbs']:.2f} KB/s  (auto-samples every 5s)"
        )

    # ---- Cairo Chart Drawing Functions ----

    def _draw_earnings(self, cr, w, h, hx, hy):
        data = getattr(self, "_earn", None)
        if not data or not data["labels"]:
            _draw_empty(cr, w, h, "No confirmed staking / POR earnings in this timeframe.")
            return
        unit = self._bundle["unit"]
        left, right, top, bottom = 64, 68, 22, 34
        pw, ph = max(40, w - left - right), max(40, h - top - bottom)
        n = len(data["labels"])
        max_bar = max(max(data["total_vals"], default=0.0), 1.0) * 1.15
        max_cum = max(max(data["cumulative_vals"], default=0.0), 1.0) * 1.10
        _draw_grid_and_axes(cr, left, top, pw, ph, max_bar, steps=4, right_max_y=max_cum)

        slot_w = pw / float(n)
        bar_w = max(2.0, slot_w * 0.72)
        hover_idx = None
        if hx is not None and left <= hx <= left + pw and top <= hy <= top + ph:
            hover_idx = max(0, min(n - 1, int((hx - left) / slot_w)))

        # Stacked bars (Staked cyan + POR gold)
        for i in range(n):
            x = left + i * slot_w + (slot_w - bar_w) / 2.0
            st_v = data["stake_vals"][i]
            por_v = data["por_vals"][i]
            st_h = (st_v / max_bar) * ph
            por_h = (por_v / max_bar) * ph
            alpha = 1.0 if i == hover_idx else 0.78
            if st_h > 0:
                cr.set_source_rgba(0.0, 0.82, 1.0, alpha)
                cr.rectangle(x, top + ph - st_h, bar_w, st_h)
                cr.fill()
            if por_h > 0:
                cr.set_source_rgba(1.0, 0.78, 0.20, alpha)
                cr.rectangle(x, top + ph - st_h - por_h, bar_w, por_h)
                cr.fill()

        # Cumulative curve (purple line)
        cr.set_source_rgba(0.75, 0.55, 1.0, 0.95)
        cr.set_line_width(2.2)
        for i, cv in enumerate(data["cumulative_vals"]):
            px = left + (i + 0.5) * slot_w
            py = top + ph - (cv / max_cum) * ph
            if i == 0:
                cr.move_to(px, py)
            else:
                cr.line_to(px, py)
        cr.stroke()

        # X labels (spaced cleanly)
        cr.select_font_face("Monospace", 0, 0)
        cr.set_font_size(10)
        cr.set_source_rgba(0.72, 0.80, 0.88, 0.85)
        step = max(1, int(math.ceil(n / max(2.0, pw / 62.0))))
        for i in range(0, n, step):
            lbl = data["labels"][i]
            px = left + (i + 0.5) * slot_w - cr.text_extents(lbl).width / 2.0
            cr.move_to(px, top + ph + 18)
            cr.show_text(lbl)

        if hover_idx is not None:
            px = left + (hover_idx + 0.5) * slot_w
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.28)
            cr.set_line_width(1.0)
            cr.move_to(px, top)
            cr.line_to(px, top + ph)
            cr.stroke()
            lines = [
                f"Date: {data['full_dates'][hover_idx]} ({data['granularity']})",
                f"Earned: +{data['total_vals'][hover_idx]:,.4f} {unit}",
                f"Stakes: {data['stake_counts'][hover_idx]}",
                f"Cumulative: {data['cumulative_vals'][hover_idx]:,.2f} {unit}",
            ]
            _draw_tooltip(cr, w, h, hx, hy, lines)

    def _draw_frequency(self, cr, w, h, hx, hy):
        data = getattr(self, "_freq", None)
        if not data or not data["labels"]:
            _draw_empty(cr, w, h, "No confirmed stakes in this timeframe.")
            return
        left, right, top, bottom = 54, 24, 22, 34
        pw, ph = max(40, w - left - right), max(40, h - top - bottom)
        n = len(data["labels"])
        max_c = max(max(data["counts"], default=0), 1) * 1.2
        _draw_grid_and_axes(cr, left, top, pw, ph, max_c, steps=4)

        slot_w = pw / float(n)
        bar_w = max(2.0, slot_w * 0.72)
        hover_idx = None
        if hx is not None and left <= hx <= left + pw and top <= hy <= top + ph:
            hover_idx = max(0, min(n - 1, int((hx - left) / slot_w)))

        for i, cnt in enumerate(data["counts"]):
            x = left + i * slot_w + (slot_w - bar_w) / 2.0
            bh = (cnt / max_c) * ph
            if bh > 0:
                cr.set_source_rgba(0.28, 0.88, 0.56, 1.0 if i == hover_idx else 0.78)
                cr.rectangle(x, top + ph - bh, bar_w, bh)
                cr.fill()

        cr.select_font_face("Monospace", 0, 0)
        cr.set_font_size(10)
        cr.set_source_rgba(0.72, 0.80, 0.88, 0.85)
        step = max(1, int(math.ceil(n / max(2.0, pw / 62.0))))
        for i in range(0, n, step):
            lbl = data["labels"][i]
            px = left + (i + 0.5) * slot_w - cr.text_extents(lbl).width / 2.0
            cr.move_to(px, top + ph + 18)
            cr.show_text(lbl)

        if hover_idx is not None:
            _draw_tooltip(cr, w, h, hx, hy, [
                f"Period: {data['labels'][hover_idx]} ({data['granularity']})",
                f"Stakes: {data['counts'][hover_idx]}",
            ])

    def _draw_utxo(self, cr, w, h, hx, hy):
        data = getattr(self, "_utxo_hist", None)
        if not data or not data["buckets"]:
            _draw_empty(cr, w, h, "No UTXOs reported by wallet.")
            return
        unit = self._bundle["unit"]
        buckets = data["buckets"]
        left, right, top, bottom = 54, 24, 22, 38
        pw, ph = max(40, w - left - right), max(40, h - top - bottom)
        n = len(buckets)
        max_cnt = max(max(b["total_count"] for b in buckets), 1) * 1.2
        _draw_grid_and_axes(cr, left, top, pw, ph, max_cnt, steps=4)

        slot_w = pw / float(n)
        bar_w = min(90.0, max(20.0, slot_w * 0.58))
        hover_idx = None
        if hx is not None and left <= hx <= left + pw and top <= hy <= top + ph:
            hover_idx = max(0, min(n - 1, int((hx - left) / slot_w)))

        cr.select_font_face("Monospace", 0, 0)
        cr.set_font_size(11)
        for i, b in enumerate(buckets):
            x = left + i * slot_w + (slot_w - bar_w) / 2.0
            mh = (b["mature_count"] / max_cnt) * ph
            ih = (b["immature_count"] / max_cnt) * ph
            alpha = 1.0 if i == hover_idx else 0.82
            if mh > 0:
                cr.set_source_rgba(0.28, 0.88, 0.56, alpha)
                cr.rectangle(x, top + ph - mh, bar_w, mh)
                cr.fill()
            if ih > 0:
                cr.set_source_rgba(1.0, 0.72, 0.22, alpha)
                cr.rectangle(x, top + ph - mh - ih, bar_w, ih)
                cr.fill()

            # Count label above bar
            if b["total_count"] > 0:
                clbl = str(b["total_count"])
                ext = cr.text_extents(clbl)
                cr.set_source_rgba(0.92, 0.96, 1.0, 0.95)
                cr.move_to(x + (bar_w - ext.width) / 2.0, top + ph - mh - ih - 6)
                cr.show_text(clbl)

            # X label
            xlbl = b["label"]
            ext = cr.text_extents(xlbl)
            cr.set_source_rgba(0.75, 0.83, 0.91, 0.9)
            cr.move_to(x + (bar_w - ext.width) / 2.0, top + ph + 20)
            cr.show_text(xlbl)

        if hover_idx is not None:
            b = buckets[hover_idx]
            _draw_tooltip(cr, w, h, hx, hy, [
                f"Bucket: {b['label']} {unit}",
                f"Mature (>16h): {b['mature_count']} ({b['mature_grc']:,.2f} {unit})",
                f"Immature:      {b['immature_count']} ({b['immature_grc']:,.2f} {unit})",
            ])

    def _draw_traffic(self, cr, w, h, hx, hy):
        samples = (self._bundle or {}).get("traffic") or []
        if len(samples) < 2:
            _draw_empty(cr, w, h, "Sampling live network throughput (updates every 5 seconds)...")
            return
        left, right, top, bottom = 60, 24, 22, 34
        pw, ph = max(40, w - left - right), max(40, h - top - bottom)
        n = len(samples)
        max_kbs = max(max(s["rx_kbs"] for s in samples), max(s["tx_kbs"] for s in samples), 1.0) * 1.2
        _draw_grid_and_axes(cr, left, top, pw, ph, max_kbs, steps=4)

        def _plot_line(key, rgba):
            cr.set_source_rgba(*rgba)
            cr.set_line_width(2.0)
            for i, s in enumerate(samples):
                px = left + (i / float(max(1, n - 1))) * pw
                py = top + ph - (s[key] / max_kbs) * ph
                if i == 0:
                    cr.move_to(px, py)
                else:
                    cr.line_to(px, py)
            cr.stroke()

        _plot_line("rx_kbs", (0.0, 0.84, 1.0, 0.95))
        _plot_line("tx_kbs", (1.0, 0.72, 0.22, 0.95))

        if hx is not None and left <= hx <= left + pw and top <= hy <= top + ph:
            idx = max(0, min(n - 1, int(round(((hx - left) / pw) * (n - 1)))))
            s = samples[idx]
            _draw_tooltip(cr, w, h, hx, hy, [
                f"Time: {s['time_lbl']}",
                f"RX: {s['rx_kbs']:.2f} KB/s",
                f"TX: {s['tx_kbs']:.2f} KB/s",
            ])

    def _draw_trends(self, cr, w, h, hx, hy):
        m = self._metrics
        if not m or m["count"] < 2:
            _draw_empty(
                cr,
                w,
                h,
                "Collecting local history in metrics_history.jsonl (needs ≥ 2 samples, every 15 min).",
            )
            return
        vals = m.get(self._trend_metric) or []
        labels = m.get("labels") or []
        n = len(vals)
        left, right, top, bottom = 68, 24, 22, 34
        pw, ph = max(40, w - left - right), max(40, h - top - bottom)
        max_v = max(max(vals, default=0.0), 0.0001) * 1.15
        _draw_grid_and_axes(cr, left, top, pw, ph, max_v, steps=4)

        # Area fill + stroke
        pts = [
            (left + (i / float(max(1, n - 1))) * pw, top + ph - (v / max_v) * ph)
            for i, v in enumerate(vals)
        ]
        cr.set_source_rgba(0.0, 0.84, 1.0, 0.16)
        cr.move_to(pts[0][0], top + ph)
        for px, py in pts:
            cr.line_to(px, py)
        cr.line_to(pts[-1][0], top + ph)
        cr.close_path()
        cr.fill()

        cr.set_source_rgba(0.0, 0.84, 1.0, 0.95)
        cr.set_line_width(2.2)
        for i, (px, py) in enumerate(pts):
            if i == 0:
                cr.move_to(px, py)
            else:
                cr.line_to(px, py)
        cr.stroke()

        cr.select_font_face("Monospace", 0, 0)
        cr.set_font_size(10)
        cr.set_source_rgba(0.72, 0.80, 0.88, 0.85)
        step = max(1, int(math.ceil(n / max(2.0, pw / 96.0))))
        for i in range(0, n, step):
            lbl = labels[i]
            px = pts[i][0] - cr.text_extents(lbl).width / 2.0
            cr.move_to(max(left, min(px, left + pw - 60)), top + ph + 18)
            cr.show_text(lbl)

        if hx is not None and left <= hx <= left + pw and top <= hy <= top + ph:
            idx = max(0, min(n - 1, int(round(((hx - left) / pw) * (n - 1)))))
            _draw_tooltip(cr, w, h, hx, hy, [
                f"UTC: {labels[idx]}",
                f"{self._trend_metric}: {vals[idx]:,.4f}",
            ])
