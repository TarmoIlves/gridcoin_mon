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

from core import address_book, coin_control, gridcoin_rpc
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
    """Inspect wallet UTXOs, maturity, size distribution, consolidate small coins, or spend via Coin Control."""

    def __init__(self, parent, node_cfg, summary=None, cfg=None, on_done=None):
        w, h = scale_dialog_size(parent, 860, 580)
        is_test = bool((summary or {}).get("is_testnet")) or (node_cfg or {}).get("network") == "testnet"
        self._is_testnet = is_test
        self._unit = "tGRC" if is_test else "GRC"
        tag = " [TESTNET]" if is_test else ""
        super().__init__(
            title=f"UTXO Health & Coin Control{tag}",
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

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(16)
        self.set_child(root)

        # Summary card
        sum_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        sum_card.add_css_class("card-box")
        self.lbl_health = Gtk.Label(label="Loading UTXOs (`listunspent`)...", xalign=0, wrap=True)
        self.lbl_health.add_css_class("accent")
        self.lbl_buckets = Gtk.Label(label="", xalign=0, wrap=True)
        self.lbl_buckets.add_css_class("muted")
        sum_card.append(self.lbl_health)
        sum_card.append(self.lbl_buckets)
        root.append(sum_card)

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
        root.append(sel_bar)

        # UTXO list
        sc = Gtk.ScrolledWindow(vexpand=True)
        self.list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        sc.set_child(self.list_box)
        root.append(sc)

        self.lbl_msg = Gtk.Label(label="", xalign=0, wrap=True, visible=False)
        root.append(self.lbl_msg)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_ref = Gtk.Button(label="↻ Refresh")
        self.btn_ref.connect("clicked", lambda *_: self._load_async())
        self.btn_cons = Gtk.Button(label="🔀 Consolidate Selected")
        self.btn_cons.set_sensitive(False)
        self.btn_cons.connect("clicked", self._on_consolidate_clicked)
        self.btn_spend = Gtk.Button(label="🎯 Spend Selected (Coin Control)")
        self.btn_spend.add_css_class("suggested-action")
        self.btn_spend.set_sensitive(False)
        self.btn_spend.connect("clicked", self._on_spend_selected)
        spacer = Gtk.Box(hexpand=True)
        btn_close = Gtk.Button(label="Close")
        btn_close.connect("clicked", lambda *_: self.close())
        for w_item in (self.btn_ref, self.btn_cons, self.btn_spend, spacer, btn_close):
            btn_row.append(w_item)
        root.append(btn_row)

        self._load_async()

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
