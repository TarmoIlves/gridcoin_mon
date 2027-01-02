"""GTK 4 Real-Time Mempool & Pending MRC / Transaction Inspector Dialog."""

import datetime
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk

from core import block_explorer, mempool
from gui.gtk_theme import clear_box, scale_dialog_size, style_dialog_window


def _fmt_kb(num_bytes):
    b = max(0, int(num_bytes or 0))
    if b < 1024:
        return f"{b} B"
    if b < 1024 * 1024:
        return f"{b / 1024.0:.1f} KB"
    return f"{b / (1024.0 * 1024.0):.2f} MB"


class MempoolDialog(Gtk.Window):
    """Live pure on-chain Mempool & Pending MRC inspector with filters, search & TX decode."""

    def __init__(self, parent, node_cfg, is_testnet=False, on_open_block=None, on_open_cpid=None):
        w, h = scale_dialog_size(parent, 1080, 680)
        net_tag = " [TESTNET]" if is_testnet else ""
        super().__init__(
            title=f"Mempool & Pending MRC{net_tag}",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)

        self._node_cfg = node_cfg
        self._is_testnet = bool(is_testnet)
        self._unit = "tGRC" if self._is_testnet else "GRC"
        self._on_open_block = on_open_block
        self._on_open_cpid = on_open_cpid
        self._closing = False
        self._inflight = False
        self._snapshot = None
        self._filter_mode = "all"
        self._auto_timer_id = None

        kc = Gtk.EventControllerKey()
        kc.connect("key-pressed", self._on_key)
        self.add_controller(kc)
        self.connect("close-request", self._on_close)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(14)
        self.set_child(root)

        # ---- Top Controls Bar ----
        top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._filter_btns = {}
        for fkey, flbl in mempool.FILTER_MODES:
            btn = Gtk.ToggleButton(label=flbl)
            btn.add_css_class("mini-btn")
            btn.set_active(fkey == "all")
            btn.connect("toggled", self._on_filter_toggled, fkey)
            top_bar.append(btn)
            self._filter_btns[fkey] = btn

        self.search_entry = Gtk.SearchEntry(placeholder_text="Search TxID, type, CPID or details…", hexpand=True)
        self.search_entry.connect("search-changed", lambda *_: self._render_rows())
        top_bar.append(self.search_entry)

        self.chk_auto = Gtk.CheckButton(label="Auto (5s)", active=True)
        self.chk_auto.set_tooltip_text("Automatically refresh live mempool every 5 seconds")
        self.chk_auto.connect("toggled", self._on_auto_toggled)
        top_bar.append(self.chk_auto)

        self.btn_refresh = Gtk.Button(label="↻ Refresh")
        self.btn_refresh.add_css_class("suggested-action")
        self.btn_refresh.connect("clicked", lambda *_: self._refresh_async())
        top_bar.append(self.btn_refresh)
        root.append(top_bar)

        # ---- KPI Summary Strip ----
        kpi_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10, homogeneous=True)
        self._kpi_vals = {}
        for k_id, k_title in (
            ("total", "UNCONFIRMED TXs"),
            ("mrc", "PENDING MRC"),
            ("contracts", "CONTRACTS"),
            ("size", "MEMPOOL SIZE"),
            ("fees", "TOTAL FEES"),
        ):
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            card.add_css_class("card-box")
            lbl_t = Gtk.Label(label=k_title, xalign=0)
            lbl_t.add_css_class("muted")
            lbl_v = Gtk.Label(label="…", xalign=0)
            lbl_v.add_css_class("metric-big")
            card.append(lbl_t)
            card.append(lbl_v)
            kpi_row.append(card)
            self._kpi_vals[k_id] = lbl_v
        root.append(kpi_row)

        self.lbl_status = Gtk.Label(label="Loading live mempool via getrawmempool…", xalign=0, wrap=True)
        self.lbl_status.add_css_class("muted")
        root.append(self.lbl_status)

        # ---- Table Frame ----
        table_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, vexpand=True)
        table_card.add_css_class("card-box")

        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        hdr.add_css_class("table-header-row")
        for title, width, xalign in (
            ("AGE", 76, 0.0),
            ("TYPE", 96, 0.0),
            (f"AMOUNT ({self._unit})", 126, 1.0),
            ("FEE", 100, 1.0),
            ("SIZE", 72, 1.0),
            ("TXID", 156, 0.0),
            ("DETAILS", -1, 0.0),
            ("", 74, 1.0),
        ):
            lbl = Gtk.Label(label=title, xalign=xalign, hexpand=(width < 0))
            lbl.add_css_class("muted")
            if width > 0:
                lbl.set_size_request(width, -1)
            hdr.append(lbl)
        table_card.append(hdr)
        table_card.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        sc = Gtk.ScrolledWindow(vexpand=True)
        self.rows_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        sc.set_child(self.rows_box)
        table_card.append(sc)
        root.append(table_card)

        # ---- Bottom Bar ----
        bot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.lbl_hint = Gtk.Label(
            label="Tip: Click Inspect on any row to decode inputs, outputs, contracts, or jump to its CPID.",
            xalign=0,
            hexpand=True,
        )
        self.lbl_hint.add_css_class("muted")
        btn_close = Gtk.Button(label="Close")
        btn_close.connect("clicked", lambda *_: self.close())
        bot.append(self.lbl_hint)
        bot.append(btn_close)
        root.append(bot)

        self._refresh_async()
        self._start_auto_timer()

    def _on_key(self, _ctrl, kv, _kc, _st):
        if kv == Gdk.KEY_Escape:
            self.close()
            return True
        if kv in (Gdk.KEY_F5, Gdk.KEY_r):
            self._refresh_async()
            return True
        return False

    def _on_close(self, *_):
        self._closing = True
        self._stop_auto_timer()
        return False

    def _start_auto_timer(self):
        self._stop_auto_timer()
        if self.chk_auto.get_active() and not self._closing:
            self._auto_timer_id = GLib.timeout_add_seconds(5, self._on_auto_tick)

    def _stop_auto_timer(self):
        if self._auto_timer_id is not None:
            try:
                GLib.source_remove(self._auto_timer_id)
            except Exception:
                pass
            self._auto_timer_id = None

    def _on_auto_toggled(self, *_):
        if self.chk_auto.get_active():
            self._start_auto_timer()
        else:
            self._stop_auto_timer()

    def _on_auto_tick(self):
        if self._closing or not self.chk_auto.get_active():
            self._auto_timer_id = None
            return False
        self._refresh_async()
        return True

    def _on_filter_toggled(self, btn, fkey):
        if not btn.get_active():
            if self._filter_mode == fkey:
                btn.set_active(True)
            return
        self._filter_mode = fkey
        for k, other in self._filter_btns.items():
            if k != fkey and other.get_active():
                other.set_active(False)
        self._render_rows()

    def _refresh_async(self):
        if self._inflight or self._closing:
            return
        self._inflight = True
        self.btn_refresh.set_sensitive(False)

        def _worker():
            snap, err = mempool.fetch_mempool(self._node_cfg)
            GLib.idle_add(self._on_loaded, snap, err)

        threading.Thread(target=_worker, name="gridcoin-mempool-fetch", daemon=True).start()

    def _on_loaded(self, snap, err):
        self._inflight = False
        if self._closing:
            return False
        self.btn_refresh.set_sensitive(True)
        if err or snap is None:
            self.lbl_status.set_label(f"⚠ Failed to query mempool: {err or 'unknown error'}")
            self.lbl_status.remove_css_class("muted")
            self.lbl_status.add_css_class("status-err")
            return False

        self.lbl_status.remove_css_class("status-err")
        self.lbl_status.add_css_class("muted")
        self._snapshot = snap

        self._kpi_vals["total"].set_label(f"{snap['total_count']:,}")
        mrc_lbl = self._kpi_vals["mrc"]
        mrc_lbl.set_label(f"{snap['mrc_count']:,}")
        mrc_lbl.remove_css_class("status-warn")
        if snap["mrc_count"] > 0:
            mrc_lbl.add_css_class("status-warn")

        self._kpi_vals["contracts"].set_label(f"{snap['contract_count']:,}")
        self._kpi_vals["size"].set_label(_fmt_kb(snap["total_bytes"]))
        fee_s = f"{snap['total_fee_grc']:,.4f} {self._unit}"
        if snap["mine_count"] > 0:
            fee_s += f"  (★ {snap['mine_count']} mine)"
        self._kpi_vals["fees"].set_label(fee_s)

        now_hms = datetime.datetime.now().strftime("%H:%M:%S")
        parts = [
            f"Updated {now_hms}",
            f"Decoded {snap['decoded_count']}/{snap['total_count']} transaction(s)",
        ]
        if snap.get("truncated"):
            parts.append(f"top {mempool.MAX_DECODE_TXS} decoded automatically; click Inspect on any row to decode on demand")
        if snap.get("min_relay_fee") is not None:
            parts.append(f"Min relay fee: {snap['min_relay_fee']:.6f} {self._unit}/kB")
        self.lbl_status.set_label("  •  ".join(parts))

        self._render_rows()
        return False

    def _render_rows(self):
        clear_box(self.rows_box)
        if not self._snapshot:
            return
        entries = self._snapshot.get("entries") or []
        shown = mempool.filter_mempool_entries(entries, self._filter_mode, self.search_entry.get_text())
        if not shown:
            msg = (
                "Mempool is currently empty — Gridcoin blocks clear every ~90s (keep Auto 5s enabled to watch live arrivals)."
                if not entries
                else "No unconfirmed transactions match the active filter / search."
            )
            lbl_empty = Gtk.Label(label=msg, xalign=0)
            lbl_empty.add_css_class("muted")
            lbl_empty.set_margin_top(14)
            lbl_empty.set_margin_start(8)
            self.rows_box.append(lbl_empty)
            return

        for idx, item in enumerate(shown):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")

            lbl_age = Gtk.Label(label=item["age_str"], xalign=0)
            lbl_age.set_size_request(76, -1)
            lbl_age.add_css_class("muted")

            cat = item["category"]
            cat_txt = f"★ {cat}" if item["is_mine"] else cat
            lbl_cat = Gtk.Label(label=cat_txt, xalign=0)
            lbl_cat.set_size_request(96, -1)
            if item["is_mrc"]:
                lbl_cat.add_css_class("status-warn")
            elif item["is_mine"]:
                lbl_cat.add_css_class("status-ok")
            elif item["is_contract"]:
                lbl_cat.add_css_class("accent")
            else:
                lbl_cat.add_css_class("muted")

            amt_txt = f"{item['amount_grc']:,.4f}" if item["amount_grc"] > 0 else "-"
            lbl_amt = Gtk.Label(label=amt_txt, xalign=1)
            lbl_amt.set_size_request(126, -1)

            fee_txt = f"{item['fee_grc']:,.4f}" if item["fee_grc"] > 0 else "-"
            lbl_fee = Gtk.Label(label=fee_txt, xalign=1)
            lbl_fee.set_size_request(100, -1)
            if item["is_mrc"] and item["fee_grc"] > 0:
                lbl_fee.add_css_class("status-warn")
            else:
                lbl_fee.add_css_class("muted")

            sz_txt = f"{item['size_bytes']} B" if item["size_bytes"] > 0 else "-"
            lbl_sz = Gtk.Label(label=sz_txt, xalign=1)
            lbl_sz.set_size_request(72, -1)
            lbl_sz.add_css_class("muted")

            lbl_tx = Gtk.Label(label=item["txid_short"], xalign=0, selectable=True)
            lbl_tx.set_size_request(156, -1)
            lbl_tx.set_tooltip_text(item["txid"])

            lbl_det = Gtk.Label(label=item["summary"], xalign=0, hexpand=True, ellipsize=3)
            lbl_det.set_tooltip_text(item["summary"])

            btn_ins = Gtk.Button(label="Inspect")
            btn_ins.add_css_class("mini-btn")
            btn_ins.set_size_request(74, -1)
            btn_ins.connect("clicked", lambda _b, it=item: self._inspect_entry(it))

            for w in (lbl_age, lbl_cat, lbl_amt, lbl_fee, lbl_sz, lbl_tx, lbl_det, btn_ins):
                row.append(w)
            self.rows_box.append(row)

    def _inspect_entry(self, item):
        from gui.gtk_block_explorer import DecodedTxDialog

        if item.get("decoded_summary"):
            DecodedTxDialog(
                self,
                item["decoded_summary"],
                is_testnet=self._is_testnet,
                on_open_block=self._on_open_block,
                on_open_cpid=self._on_open_cpid,
            ).present()
            return

        txid = item["txid"]
        self.lbl_status.set_label(f"Decoding transaction {txid[:16]}…")

        def _worker():
            tx_sum, err = block_explorer.fetch_decoded_tx(self._node_cfg, txid)
            GLib.idle_add(self._on_decoded_ready, tx_sum, err)

        threading.Thread(target=_worker, name="gridcoin-mempool-tx", daemon=True).start()

    def _on_decoded_ready(self, tx_sum, err):
        if self._closing:
            return False
        if err or not tx_sum:
            self.lbl_status.set_label(f"⚠ Could not decode TX: {err or 'not found'}")
            return False
        from gui.gtk_block_explorer import DecodedTxDialog

        DecodedTxDialog(
            self,
            tx_sum,
            is_testnet=self._is_testnet,
            on_open_block=self._on_open_block,
            on_open_cpid=self._on_open_cpid,
        ).present()
        return False
