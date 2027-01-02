"""GTK 4 Live On-Chain Contract Activity Feed & Supply / Emission Telemetry Dialog."""

import json
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from core import chain_feed
from gui.gtk_theme import clear_box, scale_dialog_size, style_dialog_window


def _lbl(text, xalign=0.0, css=None, ellipsize=False, hexpand=False, min_width=-1, selectable=False, wrap=False, tooltip=None):
    l = Gtk.Label(label=str(text), xalign=xalign, hexpand=hexpand, selectable=selectable, wrap=wrap)
    if ellipsize:
        l.set_ellipsize(Pango.EllipsizeMode.END)
    if min_width > 0:
        l.set_size_request(min_width, -1)
    if css:
        for c in (css if isinstance(css, (list, tuple)) else (css,)):
            l.add_css_class(c)
    if tooltip:
        l.set_tooltip_text(str(tooltip))
    return l


def _copy_clipboard(text):
    if not text:
        return
    disp = Gdk.Display.get_default()
    if disp is not None:
        disp.get_clipboard().set(str(text))


def _fmt_supply(val, unit="GRC"):
    v = float(val or 0.0)
    if v >= 1_000_000_000:
        return f"{v / 1_000_000_000.0:.2f}B {unit}"
    if v >= 1_000_000:
        return f"{v / 1_000_000.0:.2f}M {unit}"
    if v >= 1_000:
        return f"{v / 1_000.0:.1f}k {unit}"
    return f"{v:,.2f} {unit}"


class ChainFeedDialog(Gtk.Window):
    """On-chain contract activity feed (MRC, Beacons, Polls/Votes, Protocol) & Supply/Emission telemetry."""

    def __init__(self, parent, node_cfg, is_testnet=False, on_open_block=None, on_open_cpid=None):
        w, h = scale_dialog_size(parent, 1080, 700)
        net_tag = " [TESTNET]" if is_testnet else ""
        super().__init__(
            title=f"On-Chain Contract Feed & Supply Telemetry{net_tag}",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)

        self._node_cfg = dict(node_cfg or {})
        self._is_testnet = bool(is_testnet)
        self._unit = "tGRC" if self._is_testnet else "GRC"
        self._on_open_block = on_open_block
        self._on_open_cpid = on_open_cpid
        self._window = 100
        self._filter_cat = "all"
        self._seq = 0
        self._data = None
        self._raw_json = ""

        kc = Gtk.EventControllerKey()
        kc.connect("key-pressed", lambda _c, kv, _kc, _st: (self.close(), True)[1] if kv == Gdk.KEY_Escape else False)
        self.add_controller(kc)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(14)
        self.set_child(root)

        # ---- Top Controls ----
        top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        top_bar.append(_lbl("Feed Window:", css="muted"))
        grp = None
        for win in chain_feed.FEED_WINDOW_CHOICES:
            tb = Gtk.ToggleButton(label=f"{win} blks")
            tb.set_valign(Gtk.Align.CENTER)
            tb.set_active(win == self._window)
            if grp is None:
                grp = tb
            else:
                tb.set_group(grp)
            tb.connect("toggled", self._on_window_toggled, win)
            top_bar.append(tb)

        self.lbl_status = _lbl("Loading 24h supply telemetry & scanning recent contracts...", css="accent", ellipsize=True, hexpand=True)
        self.lbl_status.set_valign(Gtk.Align.CENTER)
        self.btn_refresh = Gtk.Button(label="↻ Refresh")
        self.btn_refresh.set_valign(Gtk.Align.CENTER)
        self.btn_refresh.connect("clicked", lambda *_: self._load_async())
        top_bar.append(self.lbl_status)
        top_bar.append(self.btn_refresh)
        root.append(top_bar)

        # ---- KPI Strip ----
        self.kpi_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        root.append(self.kpi_row)

        # ---- Notebook ----
        self.nb = Gtk.Notebook(vexpand=True)
        root.append(self.nb)

        # Tab 1: Contract Activity Feed
        feed_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        for m in ("top", "bottom", "start", "end"):
            getattr(feed_wrap, f"set_margin_{m}")(10)

        filt_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._cat_buttons = {}
        fgrp = None
        for fkey, flbl in chain_feed.FEED_CATEGORIES:
            tb = Gtk.ToggleButton(label=flbl)
            tb.set_valign(Gtk.Align.CENTER)
            tb.set_active(fkey == "all")
            if fgrp is None:
                fgrp = tb
            else:
                tb.set_group(fgrp)
            tb.connect("toggled", self._on_cat_toggled, fkey)
            self._cat_buttons[fkey] = tb
            filt_bar.append(tb)

        self.e_search = Gtk.Entry(hexpand=True)
        self.e_search.set_valign(Gtk.Align.CENTER)
        self.e_search.set_placeholder_text("Filter by CPID, TxID, poll title, project, key…")
        self.e_search.connect("changed", lambda *_: self._render_feed_rows())
        filt_bar.append(self.e_search)
        feed_wrap.append(filt_bar)

        self.feed_hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.feed_hdr.add_css_class("table-header-row")
        feed_wrap.append(self.feed_hdr)
        feed_wrap.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        sc_feed = Gtk.ScrolledWindow(vexpand=True)
        self.feed_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        sc_feed.set_child(self.feed_rows)
        feed_wrap.append(sc_feed)
        self.lbl_feed_tab = Gtk.Label(label="⚡ Contract Activity")
        self.nb.append_page(feed_wrap, self.lbl_feed_tab)

        # Tab 2: Supply, Emission & 24h Telemetry
        sc_sup = Gtk.ScrolledWindow(vexpand=True)
        self.sup_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(self.sup_box, f"set_margin_{m}")(10)
        sc_sup.set_child(self.sup_box)
        self.nb.append_page(sc_sup, Gtk.Label(label="💰 Supply & 24h Emission"))

        # Tab 3: Raw JSON
        sc_raw = Gtk.ScrolledWindow(vexpand=True)
        self.tv_raw = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.tv_raw.add_css_class("log-view")
        sc_raw.set_child(self.tv_raw)
        self.nb.append_page(sc_raw, Gtk.Label(label="Raw JSON"))

        # ---- Bottom Bar ----
        bot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_copy = Gtk.Button(label="📋 Copy JSON")
        btn_copy.connect("clicked", lambda *_: _copy_clipboard(self._raw_json))
        btn_close = Gtk.Button(label="Close")
        btn_close.add_css_class("suggested-action")
        btn_close.connect("clicked", lambda *_: self.close())
        bot.append(btn_copy)
        bot.append(Gtk.Box(hexpand=True))
        bot.append(btn_close)
        root.append(bot)

        self._load_async()

    def _on_window_toggled(self, btn, win):
        if not btn.get_active() or win == self._window:
            return
        self._window = win
        self._load_async()

    def _on_cat_toggled(self, btn, fkey):
        if not btn.get_active() or fkey == self._filter_cat:
            return
        self._filter_cat = fkey
        self._render_feed_rows()

    def _set_status(self, text, css="muted"):
        for c in ("muted", "accent", "status-ok", "status-warn", "status-err"):
            self.lbl_status.remove_css_class(c)
        if css:
            self.lbl_status.add_css_class(css)
        self.lbl_status.set_text(str(text))
        self.lbl_status.set_tooltip_text(str(text))

    def _load_async(self):
        self._seq += 1
        seq = self._seq
        self.btn_refresh.set_sensitive(False)
        self._set_status(f"Querying 24h block stats & scanning last {self._window} blocks for contracts...", "accent")

        def _worker():
            data, err = chain_feed.fetch_chain_feed(self._node_cfg, window=self._window, timeout=20.0)
            GLib.idle_add(self._on_loaded, seq, data, err)

        threading.Thread(target=_worker, name="gridcoin-chain-feed", daemon=True).start()

    def _on_loaded(self, seq, data, err):
        if seq != self._seq:
            return False
        self.btn_refresh.set_sensitive(True)
        if err or not data:
            self._set_status(f"Failed: {err or 'No data'}", "status-err")
            clear_box(self.kpi_row)
            clear_box(self.feed_rows)
            self.feed_rows.append(_lbl(err or "Could not load chain feed.", css="status-err", wrap=True))
            return False

        self._data = data
        cnt_all = len(data.get("events") or [])
        self._set_status(
            f"Tip #{data['tip_height']:,}  •  {cnt_all} contract/SB events in {data['blocks_scanned']} blks ({data['non_empty_blocks']} non-empty decoded)",
            "status-ok",
        )
        self._raw_json = json.dumps(data.get("raw") or {}, indent=2, default=str)
        self.tv_raw.get_buffer().set_text(self._raw_json)
        self._render_kpis(data)
        self._render_feed_rows()
        self._render_supply(data)
        return False

    def _kpi_card(self, title, primary, secondary, primary_css="accent"):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True)
        card.add_css_class("card-box")
        card.append(_lbl(title, css="section-title"))
        card.append(_lbl(primary, css=(primary_css, "mono"), selectable=True, ellipsize=True, tooltip=primary))
        card.append(_lbl(secondary, css="muted", ellipsize=True, tooltip=secondary))
        return card

    def _render_kpis(self, d):
        clear_box(self.kpi_row)
        s = d["supply"]
        u = self._unit

        inf_s = f"~{s['annual_inflation_pct']:.2f}% annualized" if s.get("annual_inflation_pct") is not None else "Inflation N/A"
        self.kpi_row.append(
            self._kpi_card("MONEY SUPPLY", _fmt_supply(s["moneysupply"], u), inf_s, primary_css="accent")
        )

        em_pri = f"+{_fmt_supply(s['total_mint_24h'], u)}/24h"
        em_sec = f"{s['pos_share_pct']:.0f}% PoS (CBR) / {s['research_share_pct']:.0f}% Research"
        self.kpi_row.append(self._kpi_card("24H EMISSION SPLIT", em_pri, em_sec, primary_css="status-ok"))

        sp = s.get("avg_spacing_sec")
        sp_pri = f"{sp:.1f}s (target 90s)" if sp is not None else "N/A"
        sp_css = "status-ok" if (sp is not None and abs(sp - 90.0) <= 15.0) else "status-warn"
        bpd = f"{s['blocks_per_day']:.0f} blks/d" if s.get("blocks_per_day") else "-"
        self.kpi_row.append(
            self._kpi_card("BLOCK SPACING (24H)", sp_pri, f"{bpd} • {s['empty_block_pct']:.0f}% empty", primary_css=sp_css)
        )

        c = d.get("counts_by_type") or {}
        ev_pri = f"{c.get('all', 0)} events ({d['blocks_scanned']} blks)"
        ev_sec = f"MRC:{c.get('mrc', 0)} • Bcn:{c.get('beacon', 0)} • Gov:{c.get('governance', 0)} • Proto:{c.get('protocol', 0)}"
        self.kpi_row.append(self._kpi_card("CONTRACT ACTIVITY", ev_pri, ev_sec, primary_css="accent"))

    def _render_feed_rows(self):
        clear_box(self.feed_hdr)
        clear_box(self.feed_rows)
        if not self._data:
            return

        counts = self._data.get("counts_by_type") or {}
        for fkey, flbl in chain_feed.FEED_CATEGORIES:
            btn = self._cat_buttons.get(fkey)
            if btn is not None:
                n = counts.get(fkey, 0)
                btn.set_label(f"{flbl} ({n})" if n > 0 or fkey == "all" else flbl)

        events = self._data.get("events") or []
        self.lbl_feed_tab.set_text(f"⚡ Contract Activity ({len(events)})")

        q = self.e_search.get_text().strip().lower()
        matched = []
        for ev in events:
            if self._filter_cat != "all" and ev["category"] != self._filter_cat:
                continue
            if q:
                hay = f"{ev['height']} {ev['type_label']} {ev['summary']} {ev['txid']} {ev['cpid']}".lower()
                if q not in hay:
                    continue
            matched.append(ev)

        cols = [
            ("HEIGHT", 1.0, 92, False),
            ("TIME (UTC)", 0.0, 155, False),
            ("TYPE", 0.0, 102, False),
            ("CONTRACT SUMMARY", 0.0, 320, True),
            ("TX / HASH", 0.0, 145, False),
        ]
        sgs = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in cols]
        for idx, (t, xa, mw, hx) in enumerate(cols):
            l = _lbl(t, xalign=xa, css="muted", hexpand=hx, min_width=mw)
            sgs[idx].add_widget(l)
            self.feed_hdr.append(l)
        self.feed_hdr.append(_lbl("", min_width=76))

        if not matched:
            self.feed_rows.append(
                _lbl(
                    f"No matching contract events in the last {self._data['blocks_scanned']} blocks — try expanding the window to 200 or 400 blocks.",
                    css="muted",
                )
            )
            return

        type_css_map = {
            "mrc": "status-ok",
            "beacon": "accent",
            "governance": "status-warn",
            "protocol": "status-warn",
            "superblock": "accent",
        }
        for idx, ev in enumerate(matched[:150]):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")

            t_css = type_css_map.get(ev["category"], "muted")
            cells = [
                (f"#{ev['height']:,}", "mono"),
                (ev["time_str"], ("muted", "mono")),
                (ev["type_label"], (t_css, "mono")),
                (ev["summary"], "mono"),
                (ev["txid_short"], ("muted", "mono")),
            ]
            for c_i, (txt, css) in enumerate(cells):
                _t, xa, mw, hx = cols[c_i]
                l = _lbl(txt, xalign=xa, css=css, ellipsize=hx, hexpand=hx, min_width=mw, tooltip=txt if c_i in (3, 4) else None)
                sgs[c_i].add_widget(l)
                row.append(l)

            if self._on_open_block:
                target = ev["txid"] or ev["block_hash"] or str(ev["height"])
                b_in = Gtk.Button(label="🧱")
                b_in.add_css_class("mini-btn")
                b_in.set_tooltip_text(f"Inspect {'Tx' if ev['txid'] else 'Block'} in Explorer")
                b_in.connect("clicked", lambda _b, q_t=target: self._on_open_block(q_t))
                row.append(b_in)
            if self._on_open_cpid and ev.get("cpid"):
                b_cp = Gtk.Button(label="🔬")
                b_cp.add_css_class("mini-btn")
                b_cp.set_tooltip_text(f"Inspect CPID {ev['cpid']}")
                b_cp.connect("clicked", lambda _b, c_t=ev["cpid"]: self._on_open_cpid(c_t))
                row.append(b_cp)
            self.feed_rows.append(row)

    def _render_supply(self, d):
        clear_box(self.sup_box)
        s = d["supply"]
        u = self._unit

        # Card 1: PoS (CBR) vs Research Emission Ratio
        c1 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        c1.add_css_class("card-box")
        c1.append(_lbl(f"DAILY EMISSION RATIO (getblockstats — {s['blocks_sample']} blocks / {s['time_span_hours']:.1f}h normalized to 24h)", css="section-title"))
        for lbl_t, amt, pct in (
            ("Research Rewards (BOINC)", s["research_24h"], s["research_share_pct"]),
            ("PoS Block Rewards (CBR)", s["pos_cbr_24h"], s["pos_share_pct"]),
        ):
            line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            line.add_css_class("table-row")
            line.append(_lbl(lbl_t, css="mono", min_width=210))
            pb = Gtk.ProgressBar(hexpand=True)
            pb.set_valign(Gtk.Align.CENTER)
            pb.set_fraction(max(0.0, min(1.0, pct / 100.0)))
            line.append(pb)
            line.append(_lbl(f"{pct:5.1f}%  •  {amt:,.1f} {u}/24h", xalign=1.0, css="mono", min_width=210))
            c1.append(line)
        self.sup_box.append(c1)

        # Card 2: Chain & Supply Telemetry Grid
        c2 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        c2.add_css_class("card-box")
        c2.append(_lbl("SUPPLY, BLOCK SPACING & DIFFICULTY TELEMETRY", css="section-title"))
        g2 = Gtk.Grid(column_spacing=24, row_spacing=5)
        inf_txt = f"{s['annual_inflation_pct']:.2f}% / year" if s.get("annual_inflation_pct") is not None else "N/A"
        sp_txt = (
            f"{s['avg_spacing_sec']:.1f}s  ({s['spacing_delta_sec']:+.1f}s vs 90.0s target  •  {s['blocks_per_day']:.0f} blocks/day)"
            if s.get("avg_spacing_sec") is not None
            else "N/A"
        )
        rows = [
            ("Circulating Money Supply", f"{s['moneysupply']:,.2f} {u}", "accent"),
            ("Total 24h Emission (Mint)", f"+{s['total_mint_24h']:,.2f} {u}/day  (Annualized: {inf_txt})", "status-ok"),
            ("24h PoS (CBR) / Research", f"{s['pos_cbr_24h']:,.2f} {u} PoS (CBR)  •  {s['research_24h']:,.2f} {u} Research", "mono"),
            ("24h Transaction Fees", f"{s['fees_24h']:,.4f} {u}  ({s['tx_count_sample']:,} user txs in sample)", "mono"),
            ("Average Block Spacing", sp_txt, "status-ok" if abs(s.get("spacing_delta_sec") or 0) <= 15 else "status-warn"),
            ("Block Composition", f"{s['research_block_pct']:.1f}% Research-rewarded  •  {s['empty_block_pct']:.1f}% Empty (no user txs)  •  {s['superblocks_sample']} Superblock(s)", "mono"),
            ("Block Size (Avg / Max)", f"{s['avg_block_size_kb']:.2f} KB avg  •  {s['max_block_size_kb']:.2f} KB max", "mono"),
            ("PoS Difficulty (Min / Avg / Max)", f"{s['min_pos_diff']:.3f}  /  {s['avg_pos_diff']:.3f}  /  {s['max_pos_diff']:.3f}", "mono"),
        ]
        for idx, (k, v, css) in enumerate(rows):
            g2.attach(_lbl(f"{k}:", css="muted"), 0, idx, 1, 1)
            g2.attach(_lbl(v, css=(css, "mono") if css != "mono" else "mono", selectable=True, hexpand=True), 1, idx, 1, 1)
        c2.append(g2)
        self.sup_box.append(c2)

        # Card 3: Top Stakers in Last 24h (`getblockstats.cpids`)
        stakers = s.get("top_stakers") or []
        if stakers:
            c3 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            c3.add_css_class("card-box")
            c3.append(_lbl(f"TOP STAKING CPIDS (LAST {s['blocks_sample']} BLOCKS — NONCRUNCHER/Investor: {s['noncruncher_pct']:.1f}%)", css="section-title"))
            for st in stakers[:10]:
                line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                line.add_css_class("table-row")
                cid = st["cpid"]
                disp = "Investor / Non-Cruncher" if st["is_noncruncher"] else (cid[:12] + "…" + cid[-6:] if len(cid) > 20 else cid)
                line.append(_lbl(disp, css=("muted" if st["is_noncruncher"] else "mono",), min_width=200, tooltip=cid))
                pb = Gtk.ProgressBar(hexpand=True)
                pb.set_valign(Gtk.Align.CENTER)
                pb.set_fraction(max(0.0, min(1.0, st["pct"] / 100.0)))
                line.append(pb)
                line.append(_lbl(f"{st['pct']:5.1f}%  (~{st['est_blocks']} blks)", xalign=1.0, css="mono", min_width=135))
                if self._on_open_cpid and (not st["is_noncruncher"]) and len(cid) == 32:
                    bc = Gtk.Button(label="🔬")
                    bc.add_css_class("mini-btn")
                    bc.set_tooltip_text(f"Inspect CPID {cid}")
                    bc.connect("clicked", lambda _b, c_id=cid: self._on_open_cpid(c_id))
                    line.append(bc)
                c3.append(line)
            self.sup_box.append(c3)
