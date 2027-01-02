"""GTK 4 dialogs for Stage 2D-3:
- UtxoHealthDialog (listunspent mature/immature buckets, UTXO consolidation & Coin Control)
- AdvancedSendDialog (Multi-Recipient `sendmany` + optional manual Coin Control inputs)
- CreatePollDialog (Gridcoin Poll v2/v3 `addpoll` wizard with preview & 50 GRC fee confirmation)
"""

import json
import threading
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from core import address_book, coin_control, gridcoin_rpc, staking_calc
from gui.gtk_theme import clear_box, scale_dialog_size, style_dialog_window


def _attach_escape(win):
    kc = Gtk.EventControllerKey()
    kc.connect("key-pressed", lambda _c, kv, _kc, _st: (win.close(), True)[1] if kv == Gdk.KEY_Escape else False)
    win.add_controller(kc)


def _copy_clipboard(text):
    disp = Gdk.Display.get_default()
    if disp is None:
        return False
    try:
        disp.get_clipboard().set(str(text))
        return True
    except Exception:
        return False


class UtxoHealthDialog(Gtk.Window):
    """Inspect wallet UTXOs, maturity, Consolidate/Split UTXOs, Coin Control & Staking What-If Planner."""

    def __init__(self, parent, node_cfg, summary=None, cfg=None, on_done=None, initial_tab=0):
        w, h = scale_dialog_size(parent, 920, 630)
        is_test = bool((summary or {}).get("is_testnet")) or (node_cfg or {}).get("network") == "testnet"
        self._is_testnet = is_test
        self._unit = "tGRC" if is_test else "GRC"
        tag = " [TESTNET]" if is_test else ""
        super().__init__(
            title=f"UTXO Health, Split & Staking Planner{tag}",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._parent = parent
        self._node_cfg = dict(node_cfg or {})
        self._summary = dict(summary or {})
        self._cfg = cfg or {}
        self._on_done = on_done
        self._utxos = []
        self._checks = []
        self._busy = False
        self._live_staking_ctx = None
        self._updating_calc = False

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(14)
        self.set_child(root)

        self.nb = Gtk.Notebook()
        self.nb.set_vexpand(True)
        root.append(self.nb)

        # ---- Tab 0: UTXOs, Consolidate, Split & Coin Control ----
        utxo_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(utxo_page, f"set_margin_{m}")(12)

        # Summary card
        sum_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        sum_card.add_css_class("card-box")
        self.lbl_health = Gtk.Label(label="Loading UTXOs (`listunspent`)...", xalign=0, wrap=True)
        self.lbl_health.add_css_class("accent")
        self.lbl_buckets = Gtk.Label(label="", xalign=0, wrap=True)
        self.lbl_buckets.add_css_class("muted")
        self.lbl_advice = Gtk.Label(label="", xalign=0, wrap=True)
        self.lbl_advice.add_css_class("muted")
        sum_card.append(self.lbl_health)
        sum_card.append(self.lbl_buckets)
        sum_card.append(self.lbl_advice)
        utxo_page.append(sum_card)

        # Quick selection toolbar
        sel_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_small = Gtk.Button(label="Select Small (<100)")
        btn_small.add_css_class("mini-btn")
        btn_small.connect("clicked", lambda *_: self._select_predicate(lambda u: u["spendable"] and u["amount"] < 100.0))
        btn_mature = Gtk.Button(label="Select Mature (>16h)")
        btn_mature.add_css_class("mini-btn")
        btn_mature.connect("clicked", lambda *_: self._select_predicate(lambda u: u["spendable"] and u["mature"]))
        btn_clear = Gtk.Button(label="Clear Selection")
        btn_clear.add_css_class("mini-btn")
        btn_clear.connect("clicked", lambda *_: self._select_predicate(lambda _u: False))
        self.lbl_sel = Gtk.Label(label="Selected: 0 UTXOs", xalign=1, hexpand=True)
        self.lbl_sel.add_css_class("accent")
        for w_item in (btn_small, btn_mature, btn_clear, self.lbl_sel):
            sel_bar.append(w_item)
        utxo_page.append(sel_bar)

        # UTXO list
        sc = Gtk.ScrolledWindow(vexpand=True)
        self.list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        sc.set_child(self.list_box)
        utxo_page.append(sc)

        self.lbl_msg = Gtk.Label(label="", xalign=0, wrap=True, visible=False)
        utxo_page.append(self.lbl_msg)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_ref = Gtk.Button(label="↻ Refresh")
        self.btn_ref.connect("clicked", lambda *_: self._load_async())
        self.btn_cons = Gtk.Button(label="🔀 Consolidate")
        self.btn_cons.set_sensitive(False)
        self.btn_cons.set_tooltip_text("Merge 2 or more small UTXOs into one address")
        self.btn_cons.connect("clicked", self._on_consolidate_clicked)
        self.btn_split = Gtk.Button(label="✂ Split UTXO")
        self.btn_split.set_sensitive(False)
        self.btn_split.set_tooltip_text("Safely split oversized UTXO(s) into N equal slices to avoid 100% 16h cooldown")
        self.btn_split.connect("clicked", self._on_split_clicked)
        self.btn_spend = Gtk.Button(label="🎯 Coin Control Spend")
        self.btn_spend.add_css_class("suggested-action")
        self.btn_spend.set_sensitive(False)
        self.btn_spend.connect("clicked", self._on_spend_selected)
        spacer = Gtk.Box(hexpand=True)
        btn_close = Gtk.Button(label="Close")
        btn_close.connect("clicked", lambda *_: self.close())
        for w_item in (self.btn_ref, self.btn_cons, self.btn_split, self.btn_spend, spacer, btn_close):
            btn_row.append(w_item)
        utxo_page.append(btn_row)
        self.nb.append_page(utxo_page, Gtk.Label(label="UTXOs, Consolidate & Split"))

        # ---- Tab 1: Staking What-If & Split Planner ----
        calc_page = self._build_staking_planner_tab()
        self.nb.append_page(calc_page, Gtk.Label(label="⚖ Staking What-If Planner"))

        # ---- Tab 2: Address Balance Map (`listaddressgroupings`) ----
        from gui.gtk_address_map import AddressMapPane

        self.addr_map_pane = AddressMapPane(
            self._node_cfg,
            cfg=self._cfg,
            unit=self._unit,
            beacon_addr=str(self._summary.get("beacon_address") or ""),
        )
        self.nb.append_page(self.addr_map_pane, Gtk.Label(label="🗺 Address Balance Map"))
        self.nb.connect("switch-page", self._on_utxo_tab_switched)

        if initial_tab in (0, 1, 2):
            self.nb.set_current_page(initial_tab)

        self._load_async()
        self._load_staking_ctx_async()

    def _on_utxo_tab_switched(self, _nb, _page, page_num):
        if page_num == 2:
            self.addr_map_pane.ensure_loaded(force=False, utxos=self._utxos or None)

    def _set_msg(self, text, is_err=False):
        for c in ("status-ok", "status-err"):
            self.lbl_msg.remove_css_class(c)
        self.lbl_msg.add_css_class("status-err" if is_err else "status-ok")
        self.lbl_msg.set_text(text)
        self.lbl_msg.set_visible(True)

    def _selected_utxos(self):
        return [u for u, chk in self._checks if chk.get_active()]

    def _sync_sel_label(self, *_):
        picked = self._selected_utxos()
        tot = sum(float(u.get("amount") or 0.0) for u in picked)
        self.lbl_sel.set_text(f"Selected: {len(picked)} UTXO(s)  •  {tot:,.4f} {self._unit}")
        self.btn_cons.set_sensitive(not self._busy and len(picked) >= 2)
        self.btn_split.set_sensitive(not self._busy and len(picked) >= 1 and tot >= coin_control.MIN_SPLIT_SLICE_GRC * 2)
        self.btn_spend.set_sensitive(not self._busy and len(picked) >= 1)

    def _select_predicate(self, pred):
        cap = coin_control.MAX_CONSOLIDATION_INPUTS
        count = 0
        for u, chk in self._checks:
            want = bool(pred(u)) and count < cap
            chk.set_active(want)
            if want:
                count += 1
        self._sync_sel_label()

    def _load_async(self):
        self._busy = True
        self.btn_ref.set_sensitive(False)
        self.lbl_health.set_text("Loading UTXOs (`listunspent`)...")

        def _worker():
            utxos, err = coin_control.list_utxos(self._node_cfg, min_conf=0)
            GLib.idle_add(self._on_loaded, utxos, err)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_loaded(self, utxos, err):
        self._busy = False
        self.btn_ref.set_sensitive(True)
        clear_box(self.list_box)
        self._checks = []
        if err:
            self.lbl_health.set_text(f"Error loading UTXOs: {err}")
            self.lbl_buckets.set_text("")
            return False

        self._utxos = utxos
        s = coin_control.summarize_utxos(utxos)
        self.lbl_health.set_text(
            f"Total: {s['total_count']} UTXO(s) ({s['total_grc']:,.2f} {self._unit})  •  "
            f"Mature (>16h): {s['mature_count']} ({s['mature_grc']:,.2f} {self._unit})  •  "
            f"Immature: {s['immature_count']} ({s['immature_grc']:,.2f} {self._unit})"
        )
        b_parts = [f"{b['label']}: {b['count']} ({b['grc']:,.0f})" for b in s["buckets"]]
        self.lbl_buckets.set_text("Size buckets:  " + "   |   ".join(b_parts))
        strat = staking_calc.recommend_utxo_strategy(utxos)
        self.lbl_advice.set_text(f"Advisor ({strat['status']}): {strat['advice']}")
        self._recompute_staking_calc()

        if not utxos:
            lbl = Gtk.Label(label="No unspent outputs (UTXOs) reported by wallet.", xalign=0)
            lbl.add_css_class("muted")
            self.list_box.append(lbl)
            self._sync_sel_label()
            return False

        lmap = address_book.build_label_map(self._cfg)
        for idx, u in enumerate(utxos[:200]):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")
            chk = Gtk.CheckButton()
            chk.set_sensitive(bool(u.get("spendable", True)))
            chk.connect("toggled", self._sync_sel_label)
            lbl_amt = Gtk.Label(label=f"{u['amount']:,.4f} {self._unit}", xalign=1)
            lbl_amt.set_size_request(135, -1)
            lbl_amt.add_css_class("mono")
            lbl_amt.add_css_class("status-ok" if u["mature"] else "status-warn")
            mat_txt = f"{u['confirmations']:,} conf (Mature)" if u["mature"] else f"{u['confirmations']:,} conf (Immature)"
            lbl_c = Gtk.Label(label=mat_txt, xalign=0)
            lbl_c.set_size_request(155, -1)
            lbl_c.add_css_class("status-ok" if u["mature"] else "status-warn")
            addr_disp = u["label"] or lmap.get(u["address"]) or u["address"]
            lbl_a = Gtk.Label(label=addr_disp, xalign=0, hexpand=True)
            lbl_a.set_ellipsize(Pango.EllipsizeMode.END)
            lbl_a.set_tooltip_text(u["address"])
            lbl_a.add_css_class("mono")
            lbl_op = Gtk.Label(label=f"{u['txid_short']}:{u['vout']}", xalign=1)
            lbl_op.set_tooltip_text(u["outpoint"])
            lbl_op.add_css_class("muted")
            lbl_op.add_css_class("mono")
            for w_item in (chk, lbl_amt, lbl_c, lbl_a, lbl_op):
                row.append(w_item)
            self.list_box.append(row)
            self._checks.append((u, chk))

        self._sync_sel_label()
        return False

    def _on_consolidate_clicked(self, *_):
        picked = self._selected_utxos()
        if len(picked) < 2:
            return
        if len(picked) > coin_control.MAX_CONSOLIDATION_INPUTS:
            picked = picked[:coin_control.MAX_CONSOLIDATION_INPUTS]
        tot = sum(float(u["amount"]) for u in picked)
        fee = coin_control.DEFAULT_FEE_GRC

        dlg = Gtk.Window(
            title=f"Confirm UTXO Consolidation ({len(picked)} inputs)",
            transient_for=self,
            modal=True,
            default_width=480,
        )
        dlg.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(dlg, self)
        _attach_escape(dlg)

        b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(b, f"set_margin_{m}")(16)
        dlg.set_child(b)
        b.append(Gtk.Label(
            label=(
                f"Merge {len(picked)} selected UTXO(s) totaling {tot:,.8f} {self._unit} "
                f"into a single fresh address in your own wallet?\n\n"
                f"Network fee: {fee:.4f} {self._unit}\n"
                f"Output amount: {max(0.0, tot - fee):,.8f} {self._unit}\n\n"
                "Note: Wallet must be fully unlocked (not Locked / Staking Only). "
                "Consolidated coins require 16 hours to mature again for staking."
            ),
            xalign=0,
            wrap=True,
        ))
        r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        b_no = Gtk.Button(label="Cancel")
        b_no.connect("clicked", lambda *_: dlg.close())
        b_yes = Gtk.Button(label="🔀 Consolidate Now")
        b_yes.add_css_class("suggested-action")

        def _go(*_):
            dlg.close()
            self._run_consolidate(picked, fee)

        b_yes.connect("clicked", _go)
        r.append(b_no)
        r.append(b_yes)
        b.append(r)
        dlg.present()

    def _run_consolidate(self, picked, fee):
        self._busy = True
        self._sync_sel_label()
        self._set_msg(f"Consolidating {len(picked)} UTXOs...", is_err=False)

        def _worker():
            ok, res = coin_control.consolidate_utxos(self._node_cfg, picked, fee_grc=fee)
            GLib.idle_add(self._after_consolidate, ok, res)

        threading.Thread(target=_worker, daemon=True).start()

    def _after_consolidate(self, ok, res):
        self._busy = False
        if ok:
            _copy_clipboard(res)
            self._set_msg(f"Consolidated! TxID (copied): {res}", is_err=False)
            if self._on_done:
                self._on_done("UTXOs consolidated (TxID copied)")
            self._load_async()
        else:
            self._set_msg(str(res), is_err=True)
            self._sync_sel_label()
        return False

    def _on_split_clicked(self, *_):
        picked = self._selected_utxos()
        if not picked:
            return
        if len(picked) > coin_control.MAX_CONSOLIDATION_INPUTS:
            picked = picked[:coin_control.MAX_CONSOLIDATION_INPUTS]
        tot = sum(float(u["amount"]) for u in picked)
        max_n = min(coin_control.MAX_SPLIT_OUTPUTS, max(2, int((tot - coin_control.DEFAULT_FEE_GRC) // coin_control.MIN_SPLIT_SLICE_GRC)))
        default_n = min(max_n, max(2, min(8, int(round(tot / 3000.0)) or 2)))

        dlg = Gtk.Window(
            title=f"Safe UTXO Split ({len(picked)} input(s))",
            transient_for=self,
            modal=True,
            default_width=520,
        )
        dlg.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(dlg, self)
        _attach_escape(dlg)

        b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(b, f"set_margin_{m}")(16)
        dlg.set_child(b)

        b.append(Gtk.Label(
            label=(
                f"Split {len(picked)} selected UTXO(s) totaling {tot:,.8f} {self._unit} into equal independent "
                "UTXOs on fresh addresses in your own wallet so staking one slice does not lock 100% of your balance in 16h cooldown."
            ),
            xalign=0,
            wrap=True,
        ))

        row_n = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        row_n.append(Gtk.Label(label="Number of equal slices:", xalign=0))
        spin_n = Gtk.SpinButton.new_with_range(2, max_n, 1)
        spin_n.set_value(default_n)
        row_n.append(spin_n)
        b.append(row_n)

        lbl_prev = Gtk.Label(label="", xalign=0, wrap=True)
        lbl_prev.add_css_class("card-box")
        b.append(lbl_prev)

        btn_yes = Gtk.Button(label="✂ Split Now")
        btn_yes.add_css_class("suggested-action")

        def _update_prev(*_):
            plan, perr = coin_control.plan_utxo_split(picked, int(spin_n.get_value()))
            if perr or not plan:
                lbl_prev.set_text(f"⚠ {perr}")
                btn_yes.set_sensitive(False)
                return
            btn_yes.set_sensitive(True)
            lbl_prev.set_text(
                f"Outputs: {plan['num_slices']} × ~{plan['slice_grc']:,.4f} {self._unit}  (fresh own wallet addresses)\n"
                f"Network fee: {plan['fee_grc']:.4f} {self._unit}   •   Net kept: {plan['net_total_grc']:,.6f} {self._unit}\n"
                f"16h cooldown impact per stake: {plan['cooldown_pct_per_stake']:.1f}% of this split\n\n"
                "Note: Wallet must be fully unlocked (not Locked / Staking Only). New slices mature in 16 hours."
            )

        spin_n.connect("value-changed", _update_prev)
        _update_prev()

        r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        b_no = Gtk.Button(label="Cancel")
        b_no.connect("clicked", lambda *_: dlg.close())

        def _go(*_):
            n_val = int(spin_n.get_value())
            dlg.close()
            self._run_split(picked, n_val)

        btn_yes.connect("clicked", _go)
        r.append(b_no)
        r.append(btn_yes)
        b.append(r)
        dlg.present()

    def _run_split(self, picked, num_slices):
        self._busy = True
        self._sync_sel_label()
        self._set_msg(f"Splitting into {num_slices} UTXOs...", is_err=False)

        def _worker():
            ok, res = coin_control.split_utxo(self._node_cfg, picked, num_slices)
            GLib.idle_add(self._after_split, ok, res, num_slices)

        threading.Thread(target=_worker, daemon=True).start()

    def _after_split(self, ok, res, num_slices):
        self._busy = False
        if ok:
            _copy_clipboard(res)
            self._set_msg(f"Split into {num_slices} UTXOs! TxID (copied): {res}", is_err=False)
            if self._on_done:
                self._on_done(f"UTXO split into {num_slices} slices (TxID copied)")
            self._load_async()
        else:
            self._set_msg(str(res), is_err=True)
            self._sync_sel_label()
        return False

    def _build_staking_planner_tab(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(page, f"set_margin_{m}")(14)

        inp_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        inp_card.add_css_class("card-box")
        top_r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl_h = Gtk.Label(label="POS STAKING WHAT-IF PARAMETERS", xalign=0, hexpand=True)
        lbl_h.add_css_class("section-title")
        self.btn_fill_live = Gtk.Button(label="⚡ Fill Live Wallet")
        self.btn_fill_live.add_css_class("mini-btn")
        self.btn_fill_live.connect("clicked", lambda *_: self._apply_live_staking_ctx())
        top_r.append(lbl_h)
        top_r.append(self.btn_fill_live)
        inp_card.append(top_r)

        grid = Gtk.Grid(column_spacing=14, row_spacing=8)
        grid.attach(Gtk.Label(label=f"Staking Balance ({self._unit}):", xalign=0), 0, 0, 1, 1)
        self.spin_calc_bal = Gtk.SpinButton.new_with_range(0, 50_000_000, 1000)
        self.spin_calc_bal.set_digits(2)
        self.spin_calc_bal.set_value(max(0.0, float(self._summary.get("total") or self._summary.get("balance") or 10000.0)))
        self.spin_calc_bal.connect("value-changed", lambda *_: self._recompute_staking_calc())
        grid.attach(self.spin_calc_bal, 1, 0, 1, 1)

        grid.attach(Gtk.Label(label=f"Net Staking Weight ({self._unit}):", xalign=0), 2, 0, 1, 1)
        self.spin_calc_net = Gtk.SpinButton.new_with_range(1, 5_000_000_000, 100_000)
        self.spin_calc_net.set_digits(0)
        self.spin_calc_net.set_value(max(1.0, float(self._summary.get("net_weight") or 120_000_000.0)))
        self.spin_calc_net.connect("value-changed", lambda *_: self._recompute_staking_calc())
        grid.attach(self.spin_calc_net, 3, 0, 1, 1)

        grid.attach(Gtk.Label(label=f"PoS Block Reward CBR ({self._unit}):", xalign=0), 0, 1, 1, 1)
        self.spin_calc_cbr = Gtk.SpinButton.new_with_range(0.0, 1000.0, 0.5)
        self.spin_calc_cbr.set_digits(4)
        self.spin_calc_cbr.set_value(staking_calc.DEFAULT_BLOCK_REWARD_GRC)
        self.spin_calc_cbr.connect("value-changed", lambda *_: self._recompute_staking_calc())
        grid.attach(self.spin_calc_cbr, 1, 1, 1, 1)

        grid.attach(Gtk.Label(label="UTXO Slices (16h cooldown):", xalign=0), 2, 1, 1, 1)
        self.spin_calc_slices = Gtk.SpinButton.new_with_range(1, 100, 1)
        self.spin_calc_slices.set_value(4)
        self.spin_calc_slices.connect("value-changed", lambda *_: self._recompute_staking_calc())
        grid.attach(self.spin_calc_slices, 3, 1, 1, 1)
        inp_card.append(grid)

        self.lbl_calc_src = Gtk.Label(label="Loading live network staking weight & on-chain blockreward1…", xalign=0)
        self.lbl_calc_src.add_css_class("muted")
        inp_card.append(self.lbl_calc_src)
        page.append(inp_card)

        # KPI cards
        kpi_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10, homogeneous=True)
        self._calc_kpis = {}
        for kid, ktitle in (
            ("eta", "EXPECTED STAKE TIME"),
            ("freq", "STAKES / MONTH"),
            ("apy", "EST. POS APY (CBR)"),
            ("cool", "16H COOLDOWN / STAKE"),
        ):
            c = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            c.add_css_class("card-box")
            lt = Gtk.Label(label=ktitle, xalign=0)
            lt.add_css_class("muted")
            lv = Gtk.Label(label="-", xalign=0)
            lv.add_css_class("metric-big")
            ls = Gtk.Label(label="", xalign=0)
            ls.add_css_class("muted")
            c.append(lt)
            c.append(lv)
            c.append(ls)
            kpi_row.append(c)
            self._calc_kpis[kid] = (lv, ls)
        page.append(kpi_row)

        # Target cadence table
        cad_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, vexpand=True)
        cad_card.add_css_class("card-box")
        lbl_ct = Gtk.Label(label="BALANCE NEEDED FOR TARGET STAKING CADENCE (AT CURRENT NETWORK WEIGHT)", xalign=0)
        lbl_ct.add_css_class("section-title")
        cad_card.append(lbl_ct)
        self.cadence_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        cad_card.append(self.cadence_box)
        page.append(cad_card)

        self._recompute_staking_calc()
        return page

    def _load_staking_ctx_async(self):
        def _worker():
            ctx, err = staking_calc.fetch_staking_context(self._node_cfg, summary=self._summary)
            GLib.idle_add(self._on_staking_ctx_loaded, ctx, err)

        threading.Thread(target=_worker, name="gridcoin-staking-ctx", daemon=True).start()

    def _on_staking_ctx_loaded(self, ctx, _err):
        self._live_staking_ctx = ctx
        self._apply_live_staking_ctx()
        return False

    def _apply_live_staking_ctx(self):
        ctx = self._live_staking_ctx or {}
        self._updating_calc = True
        if ctx.get("wallet_grc", 0) > 0:
            self.spin_calc_bal.set_value(ctx["wallet_grc"])
        if ctx.get("net_staking_grc", 0) > 0:
            self.spin_calc_net.set_value(ctx["net_staking_grc"])
        if ctx.get("block_reward_grc", 0) > 0:
            self.spin_calc_cbr.set_value(ctx["block_reward_grc"])
        if self._utxos:
            self.spin_calc_slices.set_value(max(1, len(self._utxos)))
        self._updating_calc = False
        src = ctx.get("cbr_source", "default")
        self.lbl_calc_src.set_label(
            f"Live context: Net Staking {ctx.get('net_staking_grc', 0):,.0f} {self._unit}  •  "
            f"CBR {ctx.get('block_reward_grc', staking_calc.DEFAULT_BLOCK_REWARD_GRC):.4f} {self._unit} ({src})"
        )
        self._recompute_staking_calc()

    def _recompute_staking_calc(self):
        if self._updating_calc or not hasattr(self, "spin_calc_bal"):
            return
        res = staking_calc.calculate_staking_what_if(
            self.spin_calc_bal.get_value(),
            self.spin_calc_net.get_value(),
            self.spin_calc_cbr.get_value(),
            int(self.spin_calc_slices.get_value()),
        )
        self._calc_kpis["eta"][0].set_label(res["eta_str"])
        self._calc_kpis["eta"][1].set_label(f"Share: {res['network_share_pct']:.4f}% of net")
        self._calc_kpis["freq"][0].set_label(f"{res['stakes_per_month']:.2f} / mo")
        self._calc_kpis["freq"][1].set_label(f"~{res['stakes_per_year']:.1f} stakes / yr")
        self._calc_kpis["apy"][0].set_label(f"{res['pos_apy_pct']:.2f}%")
        self._calc_kpis["apy"][1].set_label(f"+{res['annual_pos_grc']:,.1f} {self._unit} / yr (PoS only)")
        self._calc_kpis["cool"][0].set_label(f"{res['cooldown_pct']:.1f}%")
        self._calc_kpis["cool"][1].set_label(f"{res['utxo_count']} × ~{res['avg_slice_grc']:,.0f} {self._unit}")

        clear_box(self.cadence_box)
        for idx, row_d in enumerate(res["cadence_rows"]):
            r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            r.add_css_class("table-row")
            if idx % 2 == 1:
                r.add_css_class("table-row-alt")
            l1 = Gtk.Label(label=row_d["label"], xalign=0)
            l1.set_size_request(175, -1)
            l2 = Gtk.Label(label=f"{row_d['needed_grc']:,.0f} {self._unit}", xalign=1)
            l2.set_size_request(175, -1)
            l2.add_css_class("mono")
            if row_d["met"]:
                l3 = Gtk.Label(label="✓ Balance meets target", xalign=0, hexpand=True)
                l3.add_css_class("status-ok")
            else:
                l3 = Gtk.Label(label=f"+{row_d['delta_grc']:,.0f} {self._unit} more needed", xalign=0, hexpand=True)
                l3.add_css_class("muted")
            for w_i in (l1, l2, l3):
                r.append(w_i)
            self.cadence_box.append(r)

    def _on_spend_selected(self, *_):
        picked = self._selected_utxos()
        if not picked:
            return
        self.close()
        AdvancedSendDialog(
            self._parent,
            self._node_cfg,
            summary=self._summary,
            cfg=self._cfg,
            selected_utxos=picked,
            on_sent=self._on_done,
        ).present()


class AdvancedSendDialog(Gtk.Window):
    """Multi-Recipient `sendmany` dialog with optional manual Coin Control UTXO inputs."""

    def __init__(self, parent, node_cfg, summary=None, cfg=None, selected_utxos=None, on_sent=None):
        w, h = scale_dialog_size(parent, 720, 520)
        is_test = bool((summary or {}).get("is_testnet")) or (node_cfg or {}).get("network") == "testnet"
        self._is_testnet = is_test
        self._unit = "tGRC" if is_test else "GRC"
        tag = " [TESTNET]" if is_test else ""
        super().__init__(
            title=f"Send Many / Coin Control{tag}",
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
        self._cfg = cfg or {}
        self._selected_utxos = list(selected_utxos or [])
        self._on_sent = on_sent
        self._contacts = address_book.list_contacts(self._cfg, is_testnet=is_test)
        self._rec_rows = []
        self._busy = False

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(16)
        self.set_child(root)

        avail = float(self._summary.get("balance") or 0.0)
        lbl_top = Gtk.Label(
            label=f"Available balance: {gridcoin_rpc.fmt_grc(avail, 6)} {self._unit}",
            xalign=0,
        )
        lbl_top.add_css_class("accent")
        root.append(lbl_top)

        if self._selected_utxos:
            in_sum = sum(float(u.get("amount") or 0.0) for u in self._selected_utxos)
            cc_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            cc_bar.add_css_class("card-box")
            lbl_cc = Gtk.Label(
                label=f"🎯 Coin Control active: {len(self._selected_utxos)} UTXO input(s) = {in_sum:,.6f} {self._unit}",
                xalign=0,
                hexpand=True,
            )
            lbl_cc.add_css_class("status-ok")
            cc_bar.append(lbl_cc)
            root.append(cc_bar)

        sc = Gtk.ScrolledWindow(vexpand=True)
        self.rows_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        sc.set_child(self.rows_box)
        root.append(sc)

        add_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_add = Gtk.Button(label="+ Add Recipient")
        btn_add.add_css_class("mini-btn")
        btn_add.connect("clicked", lambda *_: self._add_recipient_row())
        self.lbl_total = Gtk.Label(label=f"Total: 0.0000 {self._unit}", xalign=1, hexpand=True)
        self.lbl_total.add_css_class("accent")
        add_bar.append(btn_add)
        add_bar.append(self.lbl_total)
        root.append(add_bar)

        opt_grid = Gtk.Grid(column_spacing=10, row_spacing=6)
        self.e_comment = Gtk.Entry(placeholder_text="Optional local wallet comment (sendmany)", hexpand=True)
        opt_grid.attach(Gtk.Label(label="Comment:", xalign=0), 0, 0, 1, 1)
        opt_grid.attach(self.e_comment, 1, 0, 1, 1)
        self.e_fee = None
        self.e_change = None
        if self._selected_utxos:
            self.e_fee = Gtk.Entry(text=f"{coin_control.DEFAULT_FEE_GRC:.4f}")
            self.e_change = Gtk.Entry(placeholder_text="Optional change address (blank = auto)", hexpand=True)
            opt_grid.attach(Gtk.Label(label=f"Fee ({self._unit}):", xalign=0), 0, 1, 1, 1)
            opt_grid.attach(self.e_fee, 1, 1, 1, 1)
            opt_grid.attach(Gtk.Label(label="Change Address:", xalign=0), 0, 2, 1, 1)
            opt_grid.attach(self.e_change, 1, 2, 1, 1)
        root.append(opt_grid)

        self.lbl_msg = Gtk.Label(label="", xalign=0, wrap=True, visible=False)
        root.append(self.lbl_msg)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_cancel = Gtk.Button(label="Cancel")
        btn_cancel.connect("clicked", lambda *_: self.close())
        self.btn_send = Gtk.Button(label="Review & Send…")
        self.btn_send.add_css_class("suggested-action")
        self.btn_send.connect("clicked", self._on_review)
        btn_row.append(btn_cancel)
        btn_row.append(self.btn_send)
        root.append(btn_row)

        self._add_recipient_row()
        if not self._selected_utxos:
            self._add_recipient_row()

    def _add_recipient_row(self):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        e_addr = Gtk.Entry(placeholder_text="Recipient Gridcoin address", hexpand=True)
        e_amt = Gtk.Entry(placeholder_text=f"Amount ({self._unit})")
        e_amt.set_size_request(130, -1)
        e_amt.connect("changed", self._update_total)

        if self._contacts:
            dd = Gtk.DropDown.new_from_strings(["📒"] + [c["label"] for c in self._contacts])
            dd.set_tooltip_text("Pick from Address Book")

            def _pick(_d, _p, entry=e_addr, drop=dd):
                i = drop.get_selected()
                if 1 <= i <= len(self._contacts):
                    entry.set_text(self._contacts[i - 1]["address"])

            dd.connect("notify::selected", _pick)
            row.append(dd)

        btn_rm = Gtk.Button(label="✕")
        btn_rm.add_css_class("mini-btn")

        rec = (row, e_addr, e_amt)
        self._rec_rows.append(rec)

        def _remove(*_):
            if len(self._rec_rows) <= 1:
                return
            self._rec_rows.remove(rec)
            self.rows_box.remove(row)
            self._update_total()

        btn_rm.connect("clicked", _remove)
        row.append(e_addr)
        row.append(e_amt)
        row.append(btn_rm)
        self.rows_box.append(row)

    def _collect_recipients(self):
        out = []
        for _row, e_addr, e_amt in self._rec_rows:
            a = e_addr.get_text().strip()
            v = e_amt.get_text().strip().replace(",", ".")
            if not a and not v:
                continue
            if not a:
                raise ValueError("One of the recipient rows is missing an address.")
            amt = round(float(v), 8)
            if amt <= 0:
                raise ValueError(f"Amount for {a} must be positive.")
            out.append((a, amt))
        if not out:
            raise ValueError("Enter at least one recipient and amount.")
        return out

    def _update_total(self, *_):
        tot = 0.0
        for _row, _ea, e_amt in self._rec_rows:
            try:
                v = float(e_amt.get_text().strip().replace(",", "."))
                if v > 0:
                    tot += v
            except ValueError:
                pass
        self.lbl_total.set_text(f"Total: {tot:,.4f} {self._unit}")

    def _set_msg(self, text, is_err=False):
        for c in ("status-ok", "status-err"):
            self.lbl_msg.remove_css_class(c)
        self.lbl_msg.add_css_class("status-err" if is_err else "status-ok")
        self.lbl_msg.set_text(text)
        self.lbl_msg.set_visible(True)

    def _on_review(self, *_):
        if self._busy:
            return
        try:
            recs = self._collect_recipients()
            fee = float(self.e_fee.get_text().strip().replace(",", ".")) if self.e_fee else coin_control.DEFAULT_FEE_GRC
        except ValueError as exc:
            self._set_msg(str(exc), is_err=True)
            return

        tot = sum(a for _, a in recs)
        lines = [f"  • {addr}  →  {amt:.8f} {self._unit}" for addr, amt in recs]
        mode_s = f"Coin Control ({len(self._selected_utxos)} UTXOs, fee {fee:.4f} {self._unit})" if self._selected_utxos else "sendmany"
        dlg = Gtk.Window(
            title=f"Confirm Multi-Recipient Transfer ({len(recs)})",
            transient_for=self,
            modal=True,
            default_width=540,
        )
        dlg.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(dlg, self)
        _attach_escape(dlg)
        b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(b, f"set_margin_{m}")(16)
        dlg.set_child(b)
        b.append(Gtk.Label(
            label=f"Mode: {mode_s}\nTotal: {tot:,.8f} {self._unit}\n\n" + "\n".join(lines),
            xalign=0,
            wrap=True,
            selectable=True,
        ))
        r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        b_no = Gtk.Button(label="Back")
        b_no.connect("clicked", lambda *_: dlg.close())
        b_yes = Gtk.Button(label=f"Confirm & Broadcast ({tot:,.4f} {self._unit})")
        b_yes.add_css_class("suggested-action")

        def _go(*_):
            dlg.close()
            self._execute(recs, fee)

        b_yes.connect("clicked", _go)
        r.append(b_no)
        r.append(b_yes)
        b.append(r)
        dlg.present()

    def _execute(self, recs, fee):
        self._busy = True
        self.btn_send.set_sensitive(False)
        self._set_msg("Validating & broadcasting transaction...", is_err=False)
        comment = self.e_comment.get_text().strip()
        chg = self.e_change.get_text().strip() if self.e_change else ""

        def _worker():
            if self._selected_utxos:
                ok, res = coin_control.send_raw_coin_control(
                    self._node_cfg, self._selected_utxos, recs, change_address=chg, fee_grc=fee
                )
            else:
                ok, res = coin_control.send_many_grc(self._node_cfg, recs, comment=comment)
            GLib.idle_add(self._after_send, ok, res, sum(a for _, a in recs))

        threading.Thread(target=_worker, daemon=True).start()

    def _after_send(self, ok, res, tot):
        self._busy = False
        self.btn_send.set_sensitive(True)
        if ok:
            _copy_clipboard(res)
            if self._on_sent:
                self._on_sent(f"Sent {tot:.4f} {self._unit} (TxID copied)")
            self.close()
        else:
            self._set_msg(str(res), is_err=True)
        return False


class CreatePollDialog(Gtk.Window):
    """Guided Gridcoin Poll v2/v3 `addpoll` dialog with preview & fee confirmation."""

    def __init__(self, parent, node_cfg, summary=None, on_created=None):
        w, h = scale_dialog_size(parent, 700, 620)
        is_test = bool((summary or {}).get("is_testnet")) or (node_cfg or {}).get("network") == "testnet"
        self._unit = "tGRC" if is_test else "GRC"
        tag = " [TESTNET]" if is_test else ""
        super().__init__(
            title=f"Create Gridcoin Poll (`addpoll`){tag}",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._node_cfg = dict(node_cfg or {})
        self._on_created = on_created
        self._busy = False

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(16)
        self.set_child(root)

        lbl_req = Gtk.Label(
            label=(
                f"Requirements: ≥ 100,000 {self._unit} wallet balance  •  Costs 50 {self._unit} burn fee  •  "
                "Wallet must be synced and fully unlocked."
            ),
            xalign=0,
            wrap=True,
        )
        lbl_req.add_css_class("status-warn")
        root.append(lbl_req)

        grid = Gtk.Grid(column_spacing=12, row_spacing=8)
        self.dd_type = Gtk.DropDown.new_from_strings(list(gridcoin_rpc.POLL_TYPES))
        self.e_title = Gtk.Entry(placeholder_text="Unique poll title", hexpand=True)
        self.spin_days = Gtk.SpinButton.new_with_range(7, 180, 1)
        self.spin_days.set_value(14)
        self.e_question = Gtk.Entry(placeholder_text="Clear question voters will answer", hexpand=True)
        self.dd_resp = Gtk.DropDown.new_from_strings([lbl for _i, lbl in gridcoin_rpc.POLL_RESPONSE_TYPES])
        self.dd_resp.connect("notify::selected", self._sync_choices_state)
        self.dd_weight = Gtk.DropDown.new_from_strings([lbl for _i, lbl in gridcoin_rpc.POLL_WEIGHT_TYPES])
        self.dd_weight.set_selected(1)  # Magnitude + Balance default
        self.e_choices = Gtk.Entry(
            placeholder_text="Semicolon-separated choices (e.g. Option A;Option B;Abstain)",
            hexpand=True,
        )
        self.e_choices.set_sensitive(False)
        self.e_url = Gtk.Entry(placeholder_text="https://github.com/gridcoin-community/...", hexpand=True)
        self.e_req_fields = Gtk.Entry(
            placeholder_text="Optional semicolon name=value (e.g. project_url=https://... for project polls)",
            hexpand=True,
        )
        self.e_fee_op = Gtk.Entry(placeholder_text="Optional fee UTXO outpoint (<txid>:<vout>)", hexpand=True)

        rows = [
            ("Poll Type:", self.dd_type),
            ("Title:", self.e_title),
            ("Duration (days):", self.spin_days),
            ("Question:", self.e_question),
            ("Response Mode:", self.dd_resp),
            ("Vote Weight:", self.dd_weight),
            ("Choices (;):", self.e_choices),
            ("Discussion URL:", self.e_url),
            ("Required Fields:", self.e_req_fields),
            ("Fee Outpoint:", self.e_fee_op),
        ]
        for r_i, (lbl, widget) in enumerate(rows):
            grid.attach(Gtk.Label(label=lbl, xalign=0), 0, r_i, 1, 1)
            grid.attach(widget, 1, r_i, 1, 1)
        root.append(grid)

        self.chk_confirm = Gtk.CheckButton(
            label=f"I confirm broadcasting this poll on-chain (costs 50 {self._unit} and cannot be undone)."
        )
        self.chk_confirm.connect("toggled", self._sync_submit)
        root.append(self.chk_confirm)

        self.lbl_msg = Gtk.Label(label="", xalign=0, wrap=True, visible=False)
        root.append(self.lbl_msg)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_cancel = Gtk.Button(label="Cancel")
        btn_cancel.connect("clicked", lambda *_: self.close())
        self.btn_create = Gtk.Button(label=f"🗳 Create Poll (50 {self._unit})")
        self.btn_create.add_css_class("suggested-action")
        self.btn_create.set_sensitive(False)
        self.btn_create.connect("clicked", self._on_create)
        btn_row.append(btn_cancel)
        btn_row.append(self.btn_create)
        root.append(btn_row)

    def _sync_choices_state(self, *_):
        rtype = gridcoin_rpc.POLL_RESPONSE_TYPES[self.dd_resp.get_selected()][0]
        self.e_choices.set_sensitive(rtype != 1)

    def _sync_submit(self, *_):
        self.btn_create.set_sensitive(not self._busy and self.chk_confirm.get_active())

    def _set_msg(self, text, is_err=False):
        for c in ("status-ok", "status-err"):
            self.lbl_msg.remove_css_class(c)
        self.lbl_msg.add_css_class("status-err" if is_err else "status-ok")
        self.lbl_msg.set_text(text)
        self.lbl_msg.set_visible(True)

    def _on_create(self, *_):
        ptype = gridcoin_rpc.POLL_TYPES[self.dd_type.get_selected()]
        wtype = gridcoin_rpc.POLL_WEIGHT_TYPES[self.dd_weight.get_selected()][0]
        rtype = gridcoin_rpc.POLL_RESPONSE_TYPES[self.dd_resp.get_selected()][0]
        title = self.e_title.get_text().strip()
        days = int(self.spin_days.get_value())
        question = self.e_question.get_text().strip()
        choices = "" if rtype == 1 else self.e_choices.get_text().strip()
        url = self.e_url.get_text().strip()
        req_f = self.e_req_fields.get_text().strip()
        fee_op = self.e_fee_op.get_text().strip()

        self._busy = True
        self._sync_submit()
        self._set_msg("Broadcasting poll via `addpoll`...", is_err=False)

        def _worker():
            ok, res = gridcoin_rpc.create_poll(
                self._node_cfg,
                poll_type=ptype,
                title=title,
                duration_days=days,
                question=question,
                answers=choices,
                weight_type=wtype,
                response_type=rtype,
                url=url,
                required_fields=req_f,
                fee_outpoint=fee_op,
            )
            GLib.idle_add(self._after_create, ok, res)

        threading.Thread(target=_worker, daemon=True).start()

    def _after_create(self, ok, res):
        self._busy = False
        self._sync_submit()
        if ok:
            pid = res.get("id", "") if isinstance(res, dict) else str(res)
            if pid:
                _copy_clipboard(pid)
            if self._on_created:
                self._on_created("Poll created & broadcast!")
            self.close()
        else:
            self._set_msg(str(res), is_err=True)
        return False
