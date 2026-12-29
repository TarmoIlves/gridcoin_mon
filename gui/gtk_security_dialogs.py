"""GTK 4 dialogs for Stage 2D-2:
- QrCodeDialog (pure-stdlib QR Code rendered via Cairo Gtk.DrawingArea)
- AddressBookDialog (labeled contacts persisted in config.json + daemon validateaddress)
- WalletSecurityDialog (Change Passphrase / Encrypt Wallet, strictly memory-only)
- SignVerifyDialog (signmessage & verifymessage with wallet address quick-pick)
"""

import threading
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from core import address_book, qrcode_gen, wallet_actions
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


class QrCodeDialog(Gtk.Window):
    """Crisp Cairo-rendered QR code for a Gridcoin address (with optional payment URI amount)."""

    def __init__(self, parent, address, label="", is_testnet=False, on_toast=None):
        w, h = scale_dialog_size(parent, 400, 480)
        unit = "tGRC" if is_testnet else "GRC"
        tag = " [TESTNET]" if is_testnet else ""
        super().__init__(
            title=f"Receive QR Code{tag}",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._address = str(address or "").strip()
        self._label = str(label or "").strip()
        self._unit = unit
        self._on_toast = on_toast
        self._payload = self._address
        self._matrix = None

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(16)
        self.set_child(root)

        if self._label:
            lbl_l = Gtk.Label(label=self._label, xalign=0.5)
            lbl_l.add_css_class("accent")
            root.append(lbl_l)

        self.area = Gtk.DrawingArea(hexpand=True, vexpand=True)
        self.area.set_content_width(240)
        self.area.set_content_height(240)
        self.area.set_draw_func(self._on_draw)
        root.append(self.area)

        self.lbl_payload = Gtk.Label(label=self._payload, xalign=0.5, selectable=True, wrap=True)
        self.lbl_payload.add_css_class("mono")
        root.append(self.lbl_payload)

        amt_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        amt_row.append(Gtk.Label(label=f"Optional Amount ({unit}):", xalign=0))
        self.e_amt = Gtk.Entry(placeholder_text="e.g. 25.0 (builds gridcoin: URI)", hexpand=True)
        self.e_amt.connect("changed", self._rebuild_qr)
        amt_row.append(self.e_amt)
        root.append(amt_row)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_cp = Gtk.Button(label="📋 Copy")
        btn_cp.add_css_class("suggested-action")
        btn_cp.connect("clicked", self._on_copy)
        btn_close = Gtk.Button(label="Close")
        btn_close.connect("clicked", lambda *_: self.close())
        btn_row.append(btn_cp)
        btn_row.append(btn_close)
        root.append(btn_row)

        self._rebuild_qr()

    def _rebuild_qr(self, *_):
        amt_txt = self.e_amt.get_text().strip().replace(",", ".")
        payload = self._address
        if amt_txt:
            try:
                val = float(amt_txt)
                if val > 0:
                    payload = f"gridcoin:{self._address}?amount={val:g}"
            except ValueError:
                pass
        self._payload = payload
        self.lbl_payload.set_text(payload)
        try:
            self._matrix = qrcode_gen.encode_qr(payload)
        except ValueError:
            self._matrix = None
        self.area.queue_draw()

    def _on_draw(self, _area, cr, width, height):
        if not self._matrix:
            return
        size = len(self._matrix)
        quiet = 3
        total = size + 2 * quiet
        side = min(width, height)
        cell = side / float(total)
        ox = (width - cell * total) / 2.0
        oy = (height - cell * total) / 2.0

        # Pure white quiet zone background for reliable camera scanning
        cr.set_source_rgb(1.0, 1.0, 1.0)
        cr.rectangle(ox, oy, cell * total, cell * total)
        cr.fill()

        # Crisp dark modules
        cr.set_source_rgb(0.05, 0.05, 0.08)
        for r in range(size):
            for c in range(size):
                if self._matrix[r][c]:
                    cr.rectangle(
                        ox + (c + quiet) * cell,
                        oy + (r + quiet) * cell,
                        cell + 0.35,
                        cell + 0.35,
                    )
        cr.fill()

    def _on_copy(self, *_):
        if _copy_clipboard(self._payload) and self._on_toast:
            self._on_toast("QR payload copied")


class AddressBookDialog(Gtk.Window):
    """Manage labeled Gridcoin contacts (with optional daemon `validateaddress` verification)."""

    def __init__(
        self,
        parent,
        cfg,
        node_cfg=None,
        is_testnet=False,
        on_changed=None,
        prefill_address="",
        prefill_label="",
        prefill_note="",
    ):
        w, h = scale_dialog_size(parent, 740, 520)
        super().__init__(
            title="Address Book",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._cfg = cfg
        self._node_cfg = dict(node_cfg) if node_cfg else None
        self._is_testnet = bool(is_testnet)
        self._on_changed = on_changed

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(16)
        self.set_child(root)

        # Add / Edit form card
        form_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        form_card.add_css_class("card-box")
        lbl_h = Gtk.Label(label="ADD OR UPDATE CONTACT", xalign=0)
        lbl_h.add_css_class("section-title")
        form_card.append(lbl_h)

        grid = Gtk.Grid(column_spacing=10, row_spacing=6)
        self.e_label = Gtk.Entry(placeholder_text="Contact label (e.g. Exchange, Cold Storage)", hexpand=True)
        self.e_addr = Gtk.Entry(placeholder_text="Gridcoin address", hexpand=True)
        self.dd_net = Gtk.DropDown.new_from_strings(["mainnet", "testnet", "any"])
        self.dd_net.set_selected(1 if self._is_testnet else 0)
        self.e_note = Gtk.Entry(placeholder_text="Optional note", hexpand=True)
        if prefill_address:
            self.e_addr.set_text(str(prefill_address).strip())
        if prefill_label:
            self.e_label.set_text(str(prefill_label).strip())
        if prefill_note:
            self.e_note.set_text(str(prefill_note).strip())
        self.e_label.connect("activate", self._on_save)
        self.e_note.connect("activate", self._on_save)

        grid.attach(Gtk.Label(label="Label:", xalign=0), 0, 0, 1, 1)
        grid.attach(self.e_label, 1, 0, 1, 1)
        grid.attach(Gtk.Label(label="Network:", xalign=0), 2, 0, 1, 1)
        grid.attach(self.dd_net, 3, 0, 1, 1)
        grid.attach(Gtk.Label(label="Address:", xalign=0), 0, 1, 1, 1)
        grid.attach(self.e_addr, 1, 1, 3, 1)
        grid.attach(Gtk.Label(label="Note:", xalign=0), 0, 2, 1, 1)
        grid.attach(self.e_note, 1, 2, 3, 1)
        form_card.append(grid)

        act_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.lbl_msg = Gtk.Label(label="", xalign=0, hexpand=True, wrap=True)
        btn_val = Gtk.Button(label="✓ Validate")
        btn_val.add_css_class("mini-btn")
        btn_val.set_tooltip_text("Verify address via daemon `validateaddress` RPC")
        btn_val.connect("clicked", self._on_validate)
        btn_save = Gtk.Button(label="💾 Save Contact")
        btn_save.add_css_class("suggested-action")
        btn_save.connect("clicked", self._on_save)
        for w_item in (self.lbl_msg, btn_val, btn_save):
            act_row.append(w_item)
        form_card.append(act_row)
        root.append(form_card)

        sc = Gtk.ScrolledWindow(vexpand=True)
        self.list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        sc.set_child(self.list_box)
        root.append(sc)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_close = Gtk.Button(label="Close")
        btn_close.connect("clicked", lambda *_: self.close())
        btn_row.append(btn_close)
        root.append(btn_row)

        self._render_list()

    def _set_msg(self, text, is_err=False):
        for c in ("status-ok", "status-err"):
            self.lbl_msg.remove_css_class(c)
        self.lbl_msg.add_css_class("status-err" if is_err else "status-ok")
        self.lbl_msg.set_text(text)

    def _on_validate(self, *_):
        addr = self.e_addr.get_text().strip()
        if not addr or not self._node_cfg:
            self._set_msg("Enter an address to validate.", is_err=True)
            return
        self._set_msg("Validating with daemon...", is_err=False)

        def _worker():
            ok, err, info = wallet_actions.validate_address(self._node_cfg, addr)
            GLib.idle_add(self._after_validate, ok, err, info)

        threading.Thread(target=_worker, daemon=True).start()

    def _after_validate(self, ok, err, info):
        if ok:
            mine = " (owned by this wallet)" if info.get("ismine") else ""
            self._set_msg(f"✓ Valid Gridcoin address{mine}", is_err=False)
        else:
            self._set_msg(err or "Invalid address.", is_err=True)
        return False

    def _on_save(self, *_):
        net = ["mainnet", "testnet", "any"][self.dd_net.get_selected()]
        ok, msg = address_book.upsert_contact(
            self._cfg,
            self.e_label.get_text().strip(),
            self.e_addr.get_text().strip(),
            network=net,
            note=self.e_note.get_text().strip(),
        )
        self._set_msg(msg, is_err=not ok)
        if ok:
            self.e_label.set_text("")
            self.e_addr.set_text("")
            self.e_note.set_text("")
            self._render_list()
            if self._on_changed:
                self._on_changed(msg)

    def _on_delete(self, addr):
        ok, msg = address_book.delete_contact(self._cfg, addr)
        self._set_msg(msg, is_err=not ok)
        if ok:
            self._render_list()
            if self._on_changed:
                self._on_changed(msg)

    def _render_list(self):
        clear_box(self.list_box)
        entries = address_book.list_contacts(self._cfg)
        if not entries:
            lbl = Gtk.Label(label="No saved contacts yet. Add a contact above.", xalign=0)
            lbl.add_css_class("muted")
            self.list_box.append(lbl)
            return
        for idx, e in enumerate(entries):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")
            lbl_l = Gtk.Label(label=e["label"], xalign=0)
            lbl_l.set_size_request(140, -1)
            lbl_l.set_ellipsize(Pango.EllipsizeMode.END)
            lbl_l.add_css_class("accent")
            lbl_n = Gtk.Label(label=e["network"], xalign=0)
            lbl_n.set_size_request(62, -1)
            lbl_n.add_css_class("status-warn" if e["network"] == "testnet" else "muted")
            lbl_a = Gtk.Label(label=e["address"], xalign=0, hexpand=True, selectable=True)
            lbl_a.add_css_class("mono")
            btn_cp = Gtk.Button(label="📋")
            btn_cp.add_css_class("mini-btn")
            btn_cp.set_tooltip_text("Copy address")
            btn_cp.connect("clicked", lambda _b, a=e["address"]: (_copy_clipboard(a), self._set_msg(f"Copied {a}")))
            btn_ed = Gtk.Button(label="✎")
            btn_ed.add_css_class("mini-btn")
            btn_ed.set_tooltip_text("Edit contact")

            def _load_edit(_b, item=e):
                self.e_label.set_text(item["label"])
                self.e_addr.set_text(item["address"])
                self.e_note.set_text(item.get("note", ""))
                self.dd_net.set_selected({"mainnet": 0, "testnet": 1, "any": 2}.get(item["network"], 0))

            btn_ed.connect("clicked", _load_edit)
            btn_del = Gtk.Button(label="✕")
            btn_del.add_css_class("mini-btn")
            btn_del.set_tooltip_text("Remove contact")
            btn_del.connect("clicked", lambda _b, a=e["address"]: self._on_delete(a))
            for w_item in (lbl_l, lbl_n, lbl_a, btn_cp, btn_ed, btn_del):
                row.append(w_item)
            self.list_box.append(row)


class WalletSecurityDialog(Gtk.Window):
    """Change Passphrase (`walletpassphrasechange`) or Encrypt Wallet (`encryptwallet`)."""

    def __init__(self, parent, node_cfg, summary=None, on_done=None):
        w, _ = scale_dialog_size(parent, 540, -1)
        lock_state = (summary or {}).get("lock_state", "locked")
        self._unencrypted = lock_state == "unencrypted"
        title = "Encrypt Wallet" if self._unencrypted else "Change Wallet Passphrase"
        super().__init__(title=title, transient_for=parent, modal=True, default_width=w)
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._node_cfg = dict(node_cfg or {})
        self._on_done = on_done
        self._busy = False

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{m}")(16)
        self.set_child(box)

        if self._unencrypted:
            warn = (
                "Your wallet is currently UNENCRYPTED.\n"
                "Encrypting secures your private keys with a strong passphrase. "
                "IMPORTANT: gridcoinresearchd will stop cleanly after encryption — "
                "restart the daemon and create a fresh wallet backup immediately!"
            )
            lbl_w = Gtk.Label(label=warn, xalign=0, wrap=True)
            lbl_w.add_css_class("status-warn")
            box.append(lbl_w)
        else:
            lbl_i = Gtk.Label(
                label=(
                    "Change your wallet encryption passphrase (`walletpassphrasechange`).\n"
                    "Passphrases are sent strictly over localhost / encrypted SSH tunnel and never stored on disk."
                ),
                xalign=0,
                wrap=True,
            )
            lbl_i.add_css_class("muted")
            box.append(lbl_i)

        grid = Gtk.Grid(column_spacing=12, row_spacing=8)
        row_i = 0
        self.e_old = None
        if not self._unencrypted:
            self.e_old = Gtk.PasswordEntry(placeholder_text="Current wallet passphrase", hexpand=True)
            self.e_old.set_show_peek_icon(True)
            grid.attach(Gtk.Label(label="Current Passphrase:", xalign=0), 0, row_i, 1, 1)
            grid.attach(self.e_old, 1, row_i, 1, 1)
            row_i += 1

        self.e_new = Gtk.PasswordEntry(placeholder_text="New passphrase (min 8 chars)", hexpand=True)
        self.e_new.set_show_peek_icon(True)
        self.e_confirm = Gtk.PasswordEntry(placeholder_text="Repeat new passphrase", hexpand=True)
        self.e_confirm.set_show_peek_icon(True)

        grid.attach(Gtk.Label(label="New Passphrase:", xalign=0), 0, row_i, 1, 1)
        grid.attach(self.e_new, 1, row_i, 1, 1)
        grid.attach(Gtk.Label(label="Confirm Passphrase:", xalign=0), 0, row_i + 1, 1, 1)
        grid.attach(self.e_confirm, 1, row_i + 1, 1, 1)
        box.append(grid)

        self.lbl_msg = Gtk.Label(label="", xalign=0, wrap=True, visible=False)
        box.append(self.lbl_msg)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_cancel = Gtk.Button(label="Cancel")
        btn_cancel.connect("clicked", lambda *_: self.close())
        self.btn_apply = Gtk.Button(label="🔐 Encrypt Wallet" if self._unencrypted else "🔐 Change Passphrase")
        self.btn_apply.add_css_class("suggested-action")
        self.btn_apply.connect("clicked", self._on_apply)
        btn_row.append(btn_cancel)
        btn_row.append(self.btn_apply)
        box.append(btn_row)

    def _set_msg(self, text, is_err=False):
        for c in ("status-ok", "status-err"):
            self.lbl_msg.remove_css_class(c)
        self.lbl_msg.add_css_class("status-err" if is_err else "status-ok")
        self.lbl_msg.set_text(text)
        self.lbl_msg.set_visible(True)

    def _on_apply(self, *_):
        if self._busy:
            return
        old_pw = self.e_old.get_text() if self.e_old is not None else ""
        new_pw = self.e_new.get_text()
        conf_pw = self.e_confirm.get_text()
        if not self._unencrypted and not old_pw:
            self._set_msg("Enter your current passphrase.", is_err=True)
            return
        if not new_pw:
            self._set_msg("Enter a new passphrase.", is_err=True)
            return
        if new_pw != conf_pw:
            self._set_msg("New passphrases do not match.", is_err=True)
            return

        if self.e_old is not None:
            self.e_old.set_text("")
        self.e_new.set_text("")
        self.e_confirm.set_text("")
        self._busy = True
        self.btn_apply.set_sensitive(False)
        self._set_msg("Applying encryption change...", is_err=False)

        def _worker():
            try:
                if self._unencrypted:
                    ok, msg = wallet_actions.encrypt_wallet(self._node_cfg, new_pw)
                else:
                    ok, msg = wallet_actions.change_passphrase(self._node_cfg, old_pw, new_pw)
            finally:
                old_clear = ""
                new_clear = ""
                _ = (old_clear, new_clear)
            GLib.idle_add(self._on_finished, ok, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_finished(self, ok, msg):
        self._busy = False
        self.btn_apply.set_sensitive(True)
        if ok:
            if self._on_done:
                self._on_done(msg)
            self.close()
        else:
            self._set_msg(msg, is_err=True)
        return False


class SignVerifyDialog(Gtk.Window):
    """Sign (`signmessage`) and Verify (`verifymessage`) Gridcoin messages."""

    def __init__(self, parent, node_cfg, summary=None, on_toast=None):
        w, h = scale_dialog_size(parent, 660, 480)
        super().__init__(
            title="Sign & Verify Message",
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
        self._on_toast = on_toast
        self._wallet_addrs = []

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(16)
        self.set_child(root)

        nb = Gtk.Notebook(vexpand=True)
        nb.append_page(self._build_sign_tab(), Gtk.Label(label="✍ Sign Message"))
        nb.append_page(self._build_verify_tab(), Gtk.Label(label="✓ Verify Message"))
        root.append(nb)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_close = Gtk.Button(label="Close")
        btn_close.connect("clicked", lambda *_: self.close())
        btn_row.append(btn_close)
        root.append(btn_row)

        self._load_wallet_addrs_async()

    def _build_sign_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for m in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{m}")(12)

        if self._summary.get("lock_state") in ("locked", "staking"):
            lbl_w = Gtk.Label(
                label="Note: Signing requires a fully unlocked wallet (not Locked / Staking Only).",
                xalign=0,
                wrap=True,
            )
            lbl_w.add_css_class("status-warn")
            box.append(lbl_w)

        pick_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        pick_row.append(Gtk.Label(label="Wallet Address:", xalign=0))
        self.dd_sign_addr = Gtk.DropDown.new_from_strings(["(enter below or wait...)"])
        self.dd_sign_addr.connect("notify::selected", self._on_pick_sign_addr)
        pick_row.append(self.dd_sign_addr)
        box.append(pick_row)

        self.e_sign_addr = Gtk.Entry(placeholder_text="Gridcoin address owned by this wallet")
        box.append(self.e_sign_addr)

        box.append(Gtk.Label(label="Message to sign:", xalign=0))
        sc_m = Gtk.ScrolledWindow(vexpand=True)
        self.txt_sign_msg = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.txt_sign_msg.add_css_class("log-view")
        sc_m.set_child(self.txt_sign_msg)
        box.append(sc_m)

        sig_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.e_sign_out = Gtk.Entry(placeholder_text="Signature will appear here", editable=False, hexpand=True)
        self.e_sign_out.add_css_class("mono")
        btn_cp = Gtk.Button(label="📋 Copy")
        btn_cp.add_css_class("mini-btn")
        btn_cp.connect("clicked", lambda *_: (_copy_clipboard(self.e_sign_out.get_text()), self._on_toast("Signature copied") if self._on_toast else None))
        btn_sign = Gtk.Button(label="✍ Sign Message")
        btn_sign.add_css_class("suggested-action")
        btn_sign.connect("clicked", self._on_sign)
        for w_item in (self.e_sign_out, btn_cp, btn_sign):
            sig_row.append(w_item)
        box.append(sig_row)

        self.lbl_sign_res = Gtk.Label(label="", xalign=0, wrap=True, visible=False)
        box.append(self.lbl_sign_res)
        return box

    def _build_verify_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for m in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{m}")(12)

        self.e_ver_addr = Gtk.Entry(placeholder_text="Signer Gridcoin address")
        box.append(Gtk.Label(label="Signer Address:", xalign=0))
        box.append(self.e_ver_addr)

        self.e_ver_sig = Gtk.Entry(placeholder_text="Base64 signature string")
        self.e_ver_sig.add_css_class("mono")
        box.append(Gtk.Label(label="Signature:", xalign=0))
        box.append(self.e_ver_sig)

        box.append(Gtk.Label(label="Original Message:", xalign=0))
        sc_v = Gtk.ScrolledWindow(vexpand=True)
        self.txt_ver_msg = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.txt_ver_msg.add_css_class("log-view")
        sc_v.set_child(self.txt_ver_msg)
        box.append(sc_v)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.lbl_ver_res = Gtk.Label(label="", xalign=0, hexpand=True, wrap=True)
        btn_ver = Gtk.Button(label="✓ Verify Signature")
        btn_ver.add_css_class("suggested-action")
        btn_ver.connect("clicked", self._on_verify)
        row.append(self.lbl_ver_res)
        row.append(btn_ver)
        box.append(row)
        return box

    def _load_wallet_addrs_async(self):
        def _worker():
            addrs, _err = wallet_actions.list_receive_addresses(self._node_cfg)
            GLib.idle_add(self._on_addrs_loaded, addrs)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_addrs_loaded(self, addrs):
        self._wallet_addrs = list(addrs or [])
        labels = ["(pick wallet address)"] + [
            f"{a['label'] + ' — ' if a['label'] else ''}{a['address']}" for a in self._wallet_addrs
        ]
        self.dd_sign_addr.set_model(Gtk.StringList.new(labels))
        self.dd_sign_addr.set_selected(0)
        return False

    def _on_pick_sign_addr(self, *_):
        idx = self.dd_sign_addr.get_selected()
        if 1 <= idx <= len(self._wallet_addrs):
            self.e_sign_addr.set_text(self._wallet_addrs[idx - 1]["address"])

    def _get_tv_text(self, tv):
        buf = tv.get_buffer()
        return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)

    def _on_sign(self, *_):
        addr = self.e_sign_addr.get_text().strip()
        msg = self._get_tv_text(self.txt_sign_msg)

        def _worker():
            ok, out = wallet_actions.sign_message(self._node_cfg, addr, msg)
            GLib.idle_add(self._after_sign, ok, out)

        threading.Thread(target=_worker, daemon=True).start()

    def _after_sign(self, ok, out):
        for c in ("status-ok", "status-err"):
            self.lbl_sign_res.remove_css_class(c)
        if ok:
            self.e_sign_out.set_text(out)
            self.lbl_sign_res.add_css_class("status-ok")
            self.lbl_sign_res.set_text("✓ Message signed successfully.")
        else:
            self.lbl_sign_res.add_css_class("status-err")
            self.lbl_sign_res.set_text(str(out))
        self.lbl_sign_res.set_visible(True)
        return False

    def _on_verify(self, *_):
        addr = self.e_ver_addr.get_text().strip()
        sig = self.e_ver_sig.get_text().strip()
        msg = self._get_tv_text(self.txt_ver_msg)

        def _worker():
            ok, out = wallet_actions.verify_message(self._node_cfg, addr, sig, msg)
            GLib.idle_add(self._after_verify, ok, out)

        threading.Thread(target=_worker, daemon=True).start()

    def _after_verify(self, ok, out):
        for c in ("status-ok", "status-err"):
            self.lbl_ver_res.remove_css_class(c)
        if ok and out is True:
            self.lbl_ver_res.add_css_class("status-ok")
            self.lbl_ver_res.set_text("✓ Signature is VALID for this address and message.")
        elif ok and out is False:
            self.lbl_ver_res.add_css_class("status-err")
            self.lbl_ver_res.set_text("✕ Signature is INVALID (address, signature, or message does not match).")
        else:
            self.lbl_ver_res.add_css_class("status-err")
            self.lbl_ver_res.set_text(str(out))
        return False
