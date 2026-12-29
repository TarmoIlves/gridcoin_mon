"""GTK 4 wallet control dialogs: Unlock/Lock, Receive, Send GRC, Beacon, and Backup."""

import json
import threading
import time
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from core import gridcoin_rpc, wallet_actions
from gui.gtk_theme import clear_box, scale_dialog_size, style_dialog_window


def _attach_escape(win):
    kc = Gtk.EventControllerKey()
    kc.connect("key-pressed", lambda _c, kv, _kc, _st: (win.close(), True)[1] if kv == Gdk.KEY_Escape else False)
    win.add_controller(kc)


def _copy_clipboard(text):
    disp = Gdk.Display.get_default()
    if disp is not None:
        disp.get_clipboard().set(str(text))
        return True
    return False


class WalletUnlockDialog(Gtk.Window):
    """Unlock (Staking Only or Full) or Lock an encrypted Gridcoin wallet."""

    def __init__(self, parent, node_cfg, summary, on_done):
        w, _ = scale_dialog_size(parent, 520, -1)
        super().__init__(title="Wallet Lock / Unlock", transient_for=parent, modal=True, default_width=w)
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._node_cfg = dict(node_cfg)
        self._summary = dict(summary or {})
        self._on_done = on_done
        self._busy = False

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{m}")(16)
        self.set_child(box)

        lock_state = self._summary.get("lock_state", "locked")
        until_ts = int(self._summary.get("unlocked_until") or 0)
        rem_txt = ""
        if until_ts > 0:
            rem = max(0, until_ts - int(time.time()))
            rem_txt = f" ({gridcoin_rpc.fmt_duration(rem)} remaining)" if rem < 50_000_000 else " (indefinite)"

        status_map = {
            "locked": "Current state: 🔒 Locked",
            "staking": f"Current state: 🔓 Unlocked for Staking Only{rem_txt}",
            "unlocked": f"Current state: 🔓 Fully Unlocked{rem_txt}",
            "unencrypted": "Current state: ⚠ Wallet is unencrypted (cannot lock/unlock)",
        }
        lbl_st = Gtk.Label(label=status_map.get(lock_state, "Current state: Unknown"), xalign=0, wrap=True)
        lbl_st.add_css_class("accent" if lock_state != "unencrypted" else "status-warn")
        box.append(lbl_st)

        self.lbl_msg = Gtk.Label(label="", xalign=0, wrap=True, visible=False)
        box.append(self.lbl_msg)

        if lock_state == "unencrypted":
            btn_close = Gtk.Button(label="Close", halign=Gtk.Align.END)
            btn_close.connect("clicked", lambda *_: self.close())
            box.append(btn_close)
            return

        if lock_state in ("staking", "unlocked"):
            lbl_info = Gtk.Label(
                label="Lock the wallet immediately, or lock it first to switch between Staking Only and Full unlock.",
                xalign=0,
                wrap=True,
            )
            lbl_info.add_css_class("muted")
            box.append(lbl_info)

            btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
            btn_cancel = Gtk.Button(label="Close")
            btn_cancel.connect("clicked", lambda *_: self.close())
            self.btn_lock = Gtk.Button(label="🔒 Lock Wallet Now")
            self.btn_lock.add_css_class("suggested-action")
            self.btn_lock.connect("clicked", self._on_lock_clicked)
            btn_row.append(btn_cancel)
            btn_row.append(self.btn_lock)
            box.append(btn_row)
            return

        # Locked wallet unlock form
        lbl_sec = Gtk.Label(
            label="Passphrase is sent strictly over the encrypted SSH tunnel (or localhost) and is NEVER stored to disk.",
            xalign=0,
            wrap=True,
        )
        lbl_sec.add_css_class("muted")
        box.append(lbl_sec)

        self.e_pass = Gtk.PasswordEntry(show_peek_icon=True)
        self.e_pass.set_property("placeholder-text", "Wallet passphrase")
        box.append(self.e_pass)

        self.chk_staking_only = Gtk.CheckButton(label="Unlock for Staking Only (recommended — blocks sending GRC)")
        self.chk_staking_only.set_active(True)
        box.append(self.chk_staking_only)

        dur_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        lbl_dur = Gtk.Label(label="Unlock duration:", xalign=0)
        self.dd_dur = Gtk.DropDown.new_from_strings([lbl for lbl, _ in wallet_actions.UNLOCK_DURATION_PRESETS])
        self.dd_dur.set_selected(len(wallet_actions.UNLOCK_DURATION_PRESETS) - 1)  # Indefinite default for staking-only
        dur_row.append(lbl_dur)
        dur_row.append(self.dd_dur)
        box.append(dur_row)

        def _on_scope_toggled(chk):
            if chk.get_active():
                self.dd_dur.set_selected(len(wallet_actions.UNLOCK_DURATION_PRESETS) - 1)
            else:
                self.dd_dur.set_selected(0)  # Safe 5 minutes default for full unlock

        self.chk_staking_only.connect("toggled", _on_scope_toggled)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_cancel = Gtk.Button(label="Cancel")
        btn_cancel.connect("clicked", lambda *_: self.close())
        self.btn_unlock = Gtk.Button(label="🔓 Unlock Wallet")
        self.btn_unlock.add_css_class("suggested-action")
        self.btn_unlock.connect("clicked", self._on_unlock_clicked)
        self.e_pass.connect("activate", self._on_unlock_clicked)
        btn_row.append(btn_cancel)
        btn_row.append(self.btn_unlock)
        box.append(btn_row)

    def _set_msg(self, text, is_err=False):
        for cls in ("status-ok", "status-err", "muted"):
            self.lbl_msg.remove_css_class(cls)
        self.lbl_msg.add_css_class("status-err" if is_err else "status-ok")
        self.lbl_msg.set_text(text)
        self.lbl_msg.set_visible(True)

    def _on_lock_clicked(self, *_):
        if self._busy:
            return
        self._busy = True
        self.btn_lock.set_sensitive(False)
        self._set_msg("Locking wallet...", is_err=False)

        def _worker():
            ok, msg = wallet_actions.lock_wallet(self._node_cfg)
            GLib.idle_add(self._finish, ok, msg, self.btn_lock)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_unlock_clicked(self, *_):
        if self._busy:
            return
        pw = self.e_pass.get_text()
        if not pw:
            self._set_msg("Please enter your wallet passphrase.", is_err=True)
            return
        staking_only = bool(self.chk_staking_only.get_active())
        idx = self.dd_dur.get_selected()
        secs = wallet_actions.UNLOCK_DURATION_PRESETS[idx][1] if 0 <= idx < len(wallet_actions.UNLOCK_DURATION_PRESETS) else 300

        # Clear widget buffer immediately
        self.e_pass.set_text("")
        self._busy = True
        self.btn_unlock.set_sensitive(False)
        self._set_msg("Unlocking wallet...", is_err=False)

        def _worker():
            try:
                ok, msg = wallet_actions.unlock_wallet(
                    self._node_cfg, pw, timeout_sec=secs, staking_only=staking_only
                )
            finally:
                pw_clear = ""
                _ = pw_clear
            GLib.idle_add(self._finish, ok, msg, self.btn_unlock)

        threading.Thread(target=_worker, daemon=True).start()

    def _finish(self, ok, msg, btn):
        self._busy = False
        btn.set_sensitive(True)
        if ok:
            if self._on_done:
                self._on_done(msg)
            self.close()
        else:
            self._set_msg(msg, is_err=True)
        return False


class ReceiveAddressDialog(Gtk.Window):
    """View receiving addresses, copy to clipboard, or generate a new address."""

    def __init__(self, parent, node_cfg, on_toast=None):
        w, h = scale_dialog_size(parent, 700, 480)
        is_test = (node_cfg or {}).get("network") == "testnet"
        title = "Receive tGRC — Addresses [TESTNET]" if is_test else "Receive GRC — Addresses"
        super().__init__(title=title, transient_for=parent, modal=True, default_width=w, default_height=h)
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._node_cfg = dict(node_cfg)
        self._on_toast = on_toast

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(16)
        self.set_child(root)

        self.lbl_status = Gtk.Label(label="Loading receiving addresses...", xalign=0, wrap=True)
        self.lbl_status.add_css_class("muted")
        root.append(self.lbl_status)

        sc = Gtk.ScrolledWindow(vexpand=True)
        self.list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        sc.set_child(self.list_box)
        root.append(sc)

        gen_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.e_label = Gtk.Entry(placeholder_text="Optional label for new address", hexpand=True)
        self.btn_gen = Gtk.Button(label="+ New Address")
        self.btn_gen.add_css_class("suggested-action")
        self.btn_gen.connect("clicked", self._on_generate)
        self.e_label.connect("activate", self._on_generate)
        btn_close = Gtk.Button(label="Close")
        btn_close.connect("clicked", lambda *_: self.close())
        for w_i in (self.e_label, self.btn_gen, btn_close):
            gen_row.append(w_i)
        root.append(gen_row)

        self._load_async()

    def _load_async(self):
        def _worker():
            addrs, err = wallet_actions.list_receive_addresses(self._node_cfg)
            GLib.idle_add(self._render_addrs, addrs, err)

        threading.Thread(target=_worker, daemon=True).start()

    def _render_addrs(self, addrs, err):
        clear_box(self.list_box)
        if err:
            self.lbl_status.remove_css_class("muted")
            self.lbl_status.add_css_class("status-err")
            self.lbl_status.set_text(err)
            return False

        self.lbl_status.remove_css_class("status-err")
        self.lbl_status.add_css_class("muted")
        self.lbl_status.set_text(f"{len(addrs)} receiving address(es) in wallet:")
        if not addrs:
            lbl = Gtk.Label(label="No receiving addresses yet — click '+ New Address' below.", xalign=0)
            lbl.add_css_class("muted")
            self.list_box.append(lbl)
            return False

        for idx, item in enumerate(addrs):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")
            lbl_l = Gtk.Label(label=item["label"] or "(unlabeled)", xalign=0)
            lbl_l.set_size_request(130, -1)
            lbl_l.set_ellipsize(Pango.EllipsizeMode.END)
            lbl_l.add_css_class("muted")
            lbl_a = Gtk.Label(label=item["address"], xalign=0, hexpand=True, selectable=True)
            lbl_a.add_css_class("mono")
            lbl_v = Gtk.Label(label=f"{gridcoin_rpc.fmt_grc(item['amount'], 2)} GRC", xalign=1)
            lbl_v.add_css_class("muted")
            btn_qr = Gtk.Button(label="▦ QR")
            btn_qr.add_css_class("mini-btn")
            btn_qr.set_tooltip_text("Show scannable QR code for this address")

            def _qr(_b, a=item["address"], l=item["label"]):
                from gui.gtk_security_dialogs import QrCodeDialog
                QrCodeDialog(
                    self,
                    a,
                    label=l,
                    is_testnet=(self._node_cfg.get("network") == "testnet"),
                    on_toast=self._on_toast,
                ).present()

            btn_qr.connect("clicked", _qr)
            btn_c = Gtk.Button(label="📋 Copy")
            btn_c.add_css_class("mini-btn")

            def _cp(_b, a=item["address"]):
                if _copy_clipboard(a):
                    self.lbl_status.set_text(f"Copied {a} to clipboard.")
                    if self._on_toast:
                        self._on_toast("Address copied")

            btn_c.connect("clicked", _cp)
            for w_r in (lbl_l, lbl_a, lbl_v, btn_qr, btn_c):
                row.append(w_r)
            self.list_box.append(row)
        return False

    def _on_generate(self, *_):
        lbl = self.e_label.get_text().strip()
        self.btn_gen.set_sensitive(False)
        self.lbl_status.set_text("Generating new address...")

        def _worker():
            ok, res = wallet_actions.generate_new_address(self._node_cfg, label=lbl)
            GLib.idle_add(self._on_generated, ok, res)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_generated(self, ok, res):
        self.btn_gen.set_sensitive(True)
        if ok:
            self.e_label.set_text("")
            _copy_clipboard(res)
            self.lbl_status.set_text(f"New address generated & copied: {res}")
            if self._on_toast:
                self._on_toast("New address copied")
            self._load_async()
        else:
            self.lbl_status.add_css_class("status-err")
            self.lbl_status.set_text(res)
        return False


class SendGrcDialog(Gtk.Window):
    """Two-step validated Send GRC dialog with Address Book quick-pick and explicit confirmation."""

    def __init__(self, parent, node_cfg, summary, cfg=None, on_sent=None, on_open_unlock=None):
        w, _ = scale_dialog_size(parent, 560, -1)
        is_test = bool((summary or {}).get("is_testnet")) or (node_cfg or {}).get("network") == "testnet"
        self._is_testnet = is_test
        title = "Send tGRC [TESTNET]" if is_test else "Send GRC"
        super().__init__(title=title, transient_for=parent, modal=True, default_width=w)
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._node_cfg = dict(node_cfg)
        self._summary = dict(summary or {})
        self._cfg = cfg or {}
        self._on_sent = on_sent
        self._on_open_unlock = on_open_unlock
        self._busy = False
        self._contacts = []

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{m}")(16)
        self.set_child(box)

        avail = float(self._summary.get("balance") or 0.0)
        lbl_bal = Gtk.Label(label=f"Available balance: {gridcoin_rpc.fmt_grc(avail, 6)} GRC", xalign=0)
        lbl_bal.add_css_class("accent")
        box.append(lbl_bal)

        lock_state = self._summary.get("lock_state", "locked")
        if lock_state in ("locked", "staking"):
            warn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            lbl_w = Gtk.Label(
                label=(
                    "Wallet is Locked — unlock fully to send GRC."
                    if lock_state == "locked"
                    else "Wallet is in Staking Only mode — Lock and unlock fully to send GRC."
                ),
                xalign=0,
                hexpand=True,
                wrap=True,
            )
            lbl_w.add_css_class("status-warn")
            warn_box.append(lbl_w)
            if self._on_open_unlock:
                btn_ul = Gtk.Button(label="🔓 Lock / Unlock")
                btn_ul.add_css_class("mini-btn")
                btn_ul.connect("clicked", lambda *_: (self.close(), self._on_open_unlock()))
                warn_box.append(btn_ul)
            box.append(warn_box)

        grid = Gtk.Grid(column_spacing=12, row_spacing=8)
        self.e_addr = Gtk.Entry(placeholder_text="Recipient Gridcoin address (e.g. S...)", hexpand=True)
        self.e_amt = Gtk.Entry(placeholder_text="Amount in GRC (e.g. 10.5)", hexpand=True)
        self.e_comment = Gtk.Entry(placeholder_text="Optional local wallet comment", hexpand=True)
        self.e_to = Gtk.Entry(placeholder_text="Optional recipient name", hexpand=True)

        from core import address_book
        self._contacts = address_book.list_contacts(self._cfg, is_testnet=self._is_testnet)
        rows = []
        if self._contacts:
            dd_book = Gtk.DropDown.new_from_strings(
                ["(pick from Address Book)"] + [f"{c['label']} — {c['address']}" for c in self._contacts]
            )

            def _on_pick_contact(*_):
                sel = dd_book.get_selected()
                if 1 <= sel <= len(self._contacts):
                    c = self._contacts[sel - 1]
                    self.e_addr.set_text(c["address"])
                    if not self.e_to.get_text().strip():
                        self.e_to.set_text(c["label"])

            dd_book.connect("notify::selected", _on_pick_contact)
            rows.append(("Address Book:", dd_book))

        rows.extend([
            ("Recipient Address:", self.e_addr),
            ("Amount (GRC):", self.e_amt),
            ("Comment:", self.e_comment),
            ("Recipient Label:", self.e_to),
        ])
        for r_i, (label, widget) in enumerate(rows):
            grid.attach(Gtk.Label(label=label, xalign=0), 0, r_i, 1, 1)
            grid.attach(widget, 1, r_i, 1, 1)
        box.append(grid)

        self.lbl_msg = Gtk.Label(label="", xalign=0, wrap=True, visible=False)
        box.append(self.lbl_msg)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_cancel = Gtk.Button(label="Cancel")
        btn_cancel.connect("clicked", lambda *_: self.close())
        self.btn_review = Gtk.Button(label="Review & Send…")
        self.btn_review.add_css_class("suggested-action")
        self.btn_review.connect("clicked", self._on_review_clicked)
        btn_row.append(btn_cancel)
        btn_row.append(self.btn_review)
        box.append(btn_row)

    def _set_msg(self, text, is_err=False):
        for cls in ("status-ok", "status-err", "muted"):
            self.lbl_msg.remove_css_class(cls)
        self.lbl_msg.add_css_class("status-err" if is_err else "status-ok")
        self.lbl_msg.set_text(text)
        self.lbl_msg.set_visible(True)

    def _on_review_clicked(self, *_):
        if self._busy:
            return
        addr = self.e_addr.get_text().strip()
        amt_raw = self.e_amt.get_text().strip().replace(",", ".")
        if not addr:
            self._set_msg("Please enter a recipient Gridcoin address.", is_err=True)
            return
        try:
            amt = round(float(amt_raw), 8)
            if amt <= 0:
                raise ValueError
        except ValueError:
            self._set_msg("Amount must be a positive number.", is_err=True)
            return

        avail = float(self._summary.get("balance") or 0.0)
        if avail > 0 and amt > avail:
            self._set_msg(f"Amount ({amt:.4f} GRC) exceeds available balance ({avail:.4f} GRC).", is_err=True)
            return

        self._busy = True
        self.btn_review.set_sensitive(False)
        self._set_msg("Validating address with daemon...", is_err=False)

        def _worker():
            ok, err, _info = wallet_actions.validate_address(self._node_cfg, addr)
            GLib.idle_add(self._after_validate, ok, err, addr, amt)

        threading.Thread(target=_worker, daemon=True).start()

    def _after_validate(self, ok, err, addr, amt):
        self._busy = False
        self.btn_review.set_sensitive(True)
        if not ok:
            self._set_msg(err or "Invalid address.", is_err=True)
            return False
        self.lbl_msg.set_visible(False)
        self._open_confirm(addr, amt, self.e_comment.get_text().strip(), self.e_to.get_text().strip())
        return False

    def _open_confirm(self, addr, amt, comment, comment_to):
        unit = "tGRC" if self._is_testnet else "GRC"
        net_lbl = "TESTNET" if self._is_testnet else "Mainnet"
        dlg = Gtk.Window(
            title=f"Confirm {unit} Transfer" + (" [TESTNET]" if self._is_testnet else ""),
            transient_for=self,
            modal=True,
            default_width=500,
        )
        dlg.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(dlg, self)
        _attach_escape(dlg)

        b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(b, f"set_margin_{m}")(16)
        dlg.set_child(b)

        lbl_w = Gtk.Label(
            label="Please double-check the recipient and amount. Blockchain transactions are irreversible.",
            xalign=0,
            wrap=True,
        )
        lbl_w.add_css_class("status-warn")
        b.append(lbl_w)

        details = (
            f"Network:    {net_lbl}\n"
            f"Recipient:  {addr}\n"
            f"Amount:     {amt:.8f} {unit}\n"
            + (f"Comment:    {comment}\n" if comment else "")
            + (f"To label:   {comment_to}\n" if comment_to else "")
        )
        lbl_d = Gtk.Label(label=details.strip(), xalign=0, selectable=True, wrap=True)
        lbl_d.add_css_class("mono")
        b.append(lbl_d)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_back = Gtk.Button(label="Back")
        btn_back.connect("clicked", lambda *_: dlg.close())
        btn_go = Gtk.Button(label="Confirm & Send GRC")
        btn_go.add_css_class("suggested-action")

        def _confirm(*_):
            dlg.close()
            self._execute_send(addr, amt, comment, comment_to)

        btn_go.connect("clicked", _confirm)
        btn_row.append(btn_back)
        btn_row.append(btn_go)
        b.append(btn_row)
        dlg.present()

    def _execute_send(self, addr, amt, comment, comment_to):
        self._busy = True
        self.btn_review.set_sensitive(False)
        self._set_msg("Broadcasting transaction...", is_err=False)

        def _worker():
            ok, res = wallet_actions.send_grc(self._node_cfg, addr, amt, comment=comment, comment_to=comment_to)
            GLib.idle_add(self._after_send, ok, res, amt)

        threading.Thread(target=_worker, daemon=True).start()

    def _after_send(self, ok, res, amt):
        self._busy = False
        self.btn_review.set_sensitive(True)
        if ok:
            _copy_clipboard(res)
            if self._on_sent:
                self._on_sent(f"Sent {amt:.4f} GRC (TxID copied)")
            self.close()
        else:
            self._set_msg(res, is_err=True)
        return False


class BeaconDialog(Gtk.Window):
    """Inspect beacon status (formatted Details + optional Raw JSON tab) and advertise / renew."""

    def __init__(self, parent, node_cfg, on_done=None):
        w, h = scale_dialog_size(parent, 700, 520)
        is_test = (node_cfg or {}).get("network") == "testnet"
        title = "Researcher Beacon Status [TESTNET]" if is_test else "Researcher Beacon Status"
        super().__init__(title=title, transient_for=parent, modal=True, default_width=w, default_height=h)
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._node_cfg = dict(node_cfg)
        self._on_done = on_done
        self._raw_json = ""

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(16)
        self.set_child(root)

        self.lbl_msg = Gtk.Label(label="Fetching beaconstatus...", xalign=0, wrap=True)
        self.lbl_msg.add_css_class("muted")
        root.append(self.lbl_msg)

        nb = Gtk.Notebook(vexpand=True)
        root.append(nb)

        # Tab 1: Nicely formatted Details (default view, matching Block/Tx Inspector)
        sc_det = Gtk.ScrolledWindow(vexpand=True)
        self.details_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(self.details_box, f"set_margin_{m}")(10)
        sc_det.set_child(self.details_box)
        nb.append_page(sc_det, Gtk.Label(label="Details"))

        # Tab 2: Optional Raw JSON
        sc_raw = Gtk.ScrolledWindow(vexpand=True)
        self.tv = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.tv.add_css_class("log-view")
        sc_raw.set_child(self.tv)
        nb.append_page(sc_raw, Gtk.Label(label="Raw JSON"))

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_adv = Gtk.Button(label="📡 Advertise / Renew Beacon")
        self.btn_adv.connect("clicked", self._confirm_advertise)
        btn_ref = Gtk.Button(label="↻ Refresh")
        btn_ref.connect("clicked", lambda *_: self._load_async())
        spacer = Gtk.Box(hexpand=True)
        btn_copy = Gtk.Button(label="📋 Copy JSON")
        btn_copy.connect("clicked", lambda *_: _copy_clipboard(self._raw_json))
        btn_close = Gtk.Button(label="Close")
        btn_close.add_css_class("suggested-action")
        btn_close.connect("clicked", lambda *_: self.close())
        for b in (self.btn_adv, btn_ref, spacer, btn_copy, btn_close):
            btn_row.append(b)
        root.append(btn_row)

        self._load_async()

    def _load_async(self):
        self.lbl_msg.set_text("Loading beaconstatus...")

        def _worker():
            data, err = wallet_actions.get_beacon_status(self._node_cfg)
            GLib.idle_add(self._on_loaded, data, err)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_loaded(self, data, err):
        clear_box(self.details_box)
        for cls in ("status-ok", "status-warn", "status-err", "muted"):
            self.lbl_msg.remove_css_class(cls)

        if err:
            self.lbl_msg.add_css_class("status-err")
            self.lbl_msg.set_text(err)
            self._raw_json = ""
            self.tv.get_buffer().set_text("")
            return False

        self._raw_json = json.dumps(data, indent=2, default=str)
        self.tv.get_buffer().set_text(self._raw_json)

        headline, kind, sections = wallet_actions.format_beacon_details(data)
        cls_map = {"ok": "status-ok", "warn": "status-warn", "err": "status-err", "muted": "muted"}
        self.lbl_msg.add_css_class(cls_map.get(kind, "muted"))
        self.lbl_msg.set_text(headline)

        if not sections:
            lbl = Gtk.Label(
                label="No active or pending researcher beacon found in this wallet.\n"
                      "Use 'Advertise / Renew Beacon' below if you are crunching BOINC projects.",
                xalign=0,
                wrap=True,
            )
            lbl.add_css_class("muted")
            self.details_box.append(lbl)
            return False

        row_css = {"ok": "status-ok", "warn": "status-warn", "err": "status-err", "accent": "accent", "muted": "muted"}
        for sec_title, rows in sections:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            card.add_css_class("card-box")
            lh = Gtk.Label(label=sec_title, xalign=0)
            lh.add_css_class("section-title")
            card.append(lh)

            grid = Gtk.Grid(column_spacing=16, row_spacing=5)
            for r_i, (k, v, rkind) in enumerate(rows):
                lk = Gtk.Label(label=f"{k}:", xalign=0)
                lk.add_css_class("muted")
                lv = Gtk.Label(label=str(v), xalign=0, selectable=True, wrap=True, hexpand=True)
                lv.add_css_class("mono")
                if rkind in row_css:
                    lv.add_css_class(row_css[rkind])
                grid.attach(lk, 0, r_i, 1, 1)
                grid.attach(lv, 1, r_i, 1, 1)
            card.append(grid)
            self.details_box.append(card)
        return False

    def _confirm_advertise(self, *_):
        dlg = Gtk.Window(title="Confirm Beacon Advertisement", transient_for=self, modal=True, default_width=460)
        dlg.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(dlg, self)
        _attach_escape(dlg)

        b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(b, f"set_margin_{m}")(16)
        dlg.set_child(b)

        lbl = Gtk.Label(
            label=(
                "Send `advertisebeacon` to the Gridcoin network?\n\n"
                "Note: This creates a small beacon contract transaction (~0.001 GRC fee) "
                "and requires the wallet to be fully unlocked (not Staking Only)."
            ),
            xalign=0,
            wrap=True,
        )
        b.append(lbl)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_no = Gtk.Button(label="Cancel")
        btn_no.connect("clicked", lambda *_: dlg.close())
        btn_yes = Gtk.Button(label="Advertise Beacon")
        btn_yes.add_css_class("suggested-action")

        def _do(*_):
            dlg.close()
            self.btn_adv.set_sensitive(False)
            self.lbl_msg.set_text("Advertising beacon...")

            def _worker():
                ok, res = wallet_actions.advertise_beacon(self._node_cfg)
                GLib.idle_add(self._after_adv, ok, res)

            threading.Thread(target=_worker, daemon=True).start()

        btn_yes.connect("clicked", _do)
        row.append(btn_no)
        row.append(btn_yes)
        b.append(row)
        dlg.present()

    def _after_adv(self, ok, res):
        self.btn_adv.set_sensitive(True)
        if ok:
            self.lbl_msg.remove_css_class("status-err")
            self.lbl_msg.add_css_class("status-ok")
            self.lbl_msg.set_text("Beacon advertised successfully.")
            self.tv.get_buffer().set_text(json.dumps(res, indent=2, default=str))
            if self._on_done:
                self._on_done("Beacon advertised")
        else:
            self.lbl_msg.add_css_class("status-err")
            self.lbl_msg.set_text(str(res))
        return False


class BackupWalletDialog(Gtk.Window):
    """Trigger server-side `backupwallet` and display the daemon result."""

    def __init__(self, parent, node_cfg, on_done=None):
        w, _ = scale_dialog_size(parent, 520, -1)
        super().__init__(title="Backup Wallet", transient_for=parent, modal=True, default_width=w)
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._node_cfg = dict(node_cfg)
        self._on_done = on_done

        b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(b, f"set_margin_{m}")(16)
        self.set_child(b)

        lbl = Gtk.Label(
            label=(
                f"Run `backupwallet` on {node_cfg.get('name', 'node')}?\n\n"
                "Gridcoin automatically writes timestamped backups of wallet.dat, "
                "gridcoinresearch.conf, and gridcoinsettings.json into the daemon's walletbackups/ folder."
            ),
            xalign=0,
            wrap=True,
        )
        b.append(lbl)

        self.lbl_res = Gtk.Label(label="", xalign=0, wrap=True, selectable=True, visible=False)
        self.lbl_res.add_css_class("mono")
        b.append(self.lbl_res)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_close = Gtk.Button(label="Close")
        btn_close.connect("clicked", lambda *_: self.close())
        self.btn_run = Gtk.Button(label="💾 Run Backup Now")
        self.btn_run.add_css_class("suggested-action")
        self.btn_run.connect("clicked", self._run_backup)
        row.append(btn_close)
        row.append(self.btn_run)
        b.append(row)

    def _run_backup(self, *_):
        self.btn_run.set_sensitive(False)
        self.lbl_res.set_text("Running backupwallet on daemon...")
        self.lbl_res.set_visible(True)

        def _worker():
            ok, res = wallet_actions.backup_wallet(self._node_cfg)
            GLib.idle_add(self._after_backup, ok, res)

        threading.Thread(target=_worker, daemon=True).start()

    def _after_backup(self, ok, res):
        self.btn_run.set_sensitive(True)
        for cls in ("status-ok", "status-err"):
            self.lbl_res.remove_css_class(cls)
        if ok:
            self.lbl_res.add_css_class("status-ok")
            pretty = json.dumps(res, indent=2, default=str) if isinstance(res, (dict, list)) else str(res)
            self.lbl_res.set_text(f"Backup completed:\n{pretty}")
            if self._on_done:
                self._on_done("Wallet backup completed")
        else:
            self.lbl_res.add_css_class("status-err")
            self.lbl_res.set_text(f"Backup failed: {res}")
        return False
