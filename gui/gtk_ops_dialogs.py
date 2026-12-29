"""GTK 4 operational dialogs for Stage 2D-1:
- ExportTransactionsDialog (CSV / JSON export with earnings summary)
- MrcClaimDialog (getmrcinfo + dry-run + confirmed createmrcrequest)
- SideStakesDialog (listsidestakes local & mandatory split inspector)
- PeerManageDialog (addnode + listbanned / setban unban & manual ban)
- StopDaemonDialog (destructive confirmation for graceful `stop` RPC)
"""

import json
import os
import threading
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk

from core import earnings, gridcoin_rpc, node_ops
from gui.gtk_theme import clear_box, scale_dialog_size, style_dialog_window


def _attach_escape(win):
    kc = Gtk.EventControllerKey()
    kc.connect("key-pressed", lambda _c, kv, _kc, _st: (win.close(), True)[1] if kv == Gdk.KEY_Escape else False)
    win.add_controller(kc)


class ExportTransactionsDialog(Gtk.Window):
    """Export loaded wallet transactions and Today/7d/30d earnings to CSV or JSON."""

    def __init__(self, parent, txs, earnings_summary, node_name="node", chain="main", fmt="csv", on_done=None):
        w, h = scale_dialog_size(parent, 540, 260)
        super().__init__(
            title=f"Export Transactions ({fmt.upper()})",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._txs = list(txs or [])
        self._summary = dict(earnings_summary or {})
        self._node_name = node_name or "node"
        self._chain = chain or "main"
        self._on_done = on_done

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(16)
        self.set_child(root)

        unit = "tGRC" if str(self._chain).lower() in ("test", "testnet") else "GRC"
        lbl_info = Gtk.Label(
            label=f"Export {len(self._txs)} loaded transaction(s) for {self._node_name} ({self._chain}):",
            xalign=0,
            wrap=True,
        )
        root.append(lbl_info)

        lbl_earn = Gtk.Label(
            label=earnings.format_earnings_bar(self._summary, unit=unit),
            xalign=0,
            wrap=True,
        )
        lbl_earn.add_css_class("accent")
        root.append(lbl_earn)

        fmt_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.rb_csv = Gtk.CheckButton(label="CSV (Spreadsheet)")
        self.rb_json = Gtk.CheckButton(label="JSON (Full + Earnings Summary)")
        self.rb_json.set_group(self.rb_csv)
        if fmt.lower() == "json":
            self.rb_json.set_active(True)
        else:
            self.rb_csv.set_active(True)
        fmt_row.append(self.rb_csv)
        fmt_row.append(self.rb_json)
        root.append(fmt_row)

        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in self._node_name).strip("_") or "node"
        self._base_path = os.path.expanduser(f"~/gridcoin_txs_{safe}")
        self.e_path = Gtk.Entry(text=f"{self._base_path}.{'json' if fmt.lower() == 'json' else 'csv'}")
        root.append(self.e_path)

        def _sync_ext(*_):
            cur = self.e_path.get_text().strip()
            ext = ".json" if self.rb_json.get_active() else ".csv"
            if cur.endswith(".csv"):
                self.e_path.set_text(cur[:-4] + ext)
            elif cur.endswith(".json"):
                self.e_path.set_text(cur[:-5] + ext)

        self.rb_csv.connect("toggled", _sync_ext)
        self.rb_json.connect("toggled", _sync_ext)

        self.lbl_msg = Gtk.Label(label="", xalign=0, wrap=True, visible=False)
        root.append(self.lbl_msg)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_cancel = Gtk.Button(label="Cancel")
        btn_cancel.connect("clicked", lambda *_: self.close())
        btn_save = Gtk.Button(label="💾 Export")
        btn_save.add_css_class("suggested-action")
        btn_save.connect("clicked", self._on_save)
        btn_row.append(btn_cancel)
        btn_row.append(btn_save)
        root.append(btn_row)

    def _on_save(self, *_):
        out_path = self.e_path.get_text().strip()
        if not out_path:
            return
        try:
            if self.rb_json.get_active():
                saved = earnings.export_transactions_json(
                    self._txs, out_path, summary=self._summary, node_name=self._node_name, chain=self._chain
                )
            else:
                saved = earnings.export_transactions_csv(self._txs, out_path)
        except OSError as exc:
            self.lbl_msg.add_css_class("status-err")
            self.lbl_msg.set_text(f"Export failed: {exc}")
            self.lbl_msg.set_visible(True)
            return
        if self._on_done:
            self._on_done(f"Exported {len(self._txs)} txs -> {os.path.basename(saved)}")
        self.close()


class MrcClaimDialog(Gtk.Window):
    """Inspect `getmrcinfo`, preview dry-run, and submit confirmed `createmrcrequest`."""

    def __init__(self, parent, node_cfg, summary=None, on_done=None):
        w, h = scale_dialog_size(parent, 680, 520)
        is_test = bool((summary or {}).get("is_testnet")) or (node_cfg or {}).get("network") == "testnet"
        title = "Manual Reward Claim (MRC) [TESTNET]" if is_test else "Manual Reward Claim (MRC)"
        super().__init__(
            title=title,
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
        self._unit = "tGRC" if is_test else "GRC"
        self._on_done = on_done
        self._busy = False

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(16)
        self.set_child(root)

        lbl_intro = Gtk.Label(
            label=(
                "Manual Reward Claim (MRC) lets solo BOINC crunchers claim pending research rewards "
                "without waiting to stake a block (a small network/staker fee is deducted from the payout)."
            ),
            xalign=0,
            wrap=True,
        )
        lbl_intro.add_css_class("muted")
        root.append(lbl_intro)

        self.lbl_summary = Gtk.Label(label="Loading MRC status (`getmrcinfo`)...", xalign=0, wrap=True)
        self.lbl_summary.add_css_class("accent")
        root.append(self.lbl_summary)

        sc = Gtk.ScrolledWindow(vexpand=True)
        self.txt_raw = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.txt_raw.add_css_class("log-view")
        sc.set_child(self.txt_raw)
        root.append(sc)

        fee_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        lbl_fee = Gtk.Label(label=f"Optional Custom Fee ({self._unit}):", xalign=0)
        self.e_fee = Gtk.Entry(placeholder_text="Leave blank for automatic minimum fee", hexpand=True)
        fee_row.append(lbl_fee)
        fee_row.append(self.e_fee)
        root.append(fee_row)

        self.chk_confirm = Gtk.CheckButton(
            label="I understand this broadcasts a Manual Reward Claim request (`createmrcrequest`) to the network."
        )
        self.chk_confirm.connect("toggled", self._sync_buttons)
        root.append(self.chk_confirm)

        self.lbl_msg = Gtk.Label(label="", xalign=0, wrap=True, visible=False)
        root.append(self.lbl_msg)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_refresh = Gtk.Button(label="↻ Refresh")
        self.btn_refresh.connect("clicked", lambda *_: self._load_async())
        self.btn_dry = Gtk.Button(label="🔍 Dry-Run Estimate")
        self.btn_dry.connect("clicked", lambda *_: self._submit_mrc(dry_run=True))
        spacer = Gtk.Box(hexpand=True)
        btn_close = Gtk.Button(label="Close")
        btn_close.connect("clicked", lambda *_: self.close())
        self.btn_claim = Gtk.Button(label="⚡ Submit MRC Claim")
        self.btn_claim.add_css_class("suggested-action")
        self.btn_claim.set_sensitive(False)
        self.btn_claim.connect("clicked", lambda *_: self._submit_mrc(dry_run=False))
        for b in (self.btn_refresh, self.btn_dry, spacer, btn_close, self.btn_claim):
            btn_row.append(b)
        root.append(btn_row)

        self._load_async()

    def _sync_buttons(self, *_):
        self.btn_claim.set_sensitive(not self._busy and self.chk_confirm.get_active())
        self.btn_dry.set_sensitive(not self._busy)
        self.btn_refresh.set_sensitive(not self._busy)

    def _set_msg(self, text, is_err=False):
        for c in ("status-ok", "status-err"):
            self.lbl_msg.remove_css_class(c)
        self.lbl_msg.add_css_class("status-err" if is_err else "status-ok")
        self.lbl_msg.set_text(text)
        self.lbl_msg.set_visible(True)

    def _load_async(self):
        self._busy = True
        self._sync_buttons()
        self.lbl_summary.set_text("Fetching getmrcinfo...")

        def _worker():
            info, err = node_ops.get_mrc_info(self._node_cfg)
            GLib.idle_add(self._on_loaded, info, err)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_loaded(self, info, err):
        self._busy = False
        self._sync_buttons()
        if err:
            self.lbl_summary.set_text(f"MRC Info unavailable: {err}")
            self.txt_raw.get_buffer().set_text(err)
            return False
        pend_wallet = float(self._summary.get("pending_reward") or 0.0)
        q_cnt = int(info.get("queue_count") or 0)
        min_fee = float(info.get("min_fee") or 0.0)
        self.lbl_summary.set_text(
            f"Wallet Pending Research: {pend_wallet:,.4f} {self._unit}  •  "
            f"MRC Queue: {q_cnt} request(s)  •  Min Fee: {min_fee:,.4f} {self._unit}"
        )
        raw = info.get("raw")
        txt = json.dumps(raw, indent=2, default=str) if raw is not None else "(empty response)"
        self.txt_raw.get_buffer().set_text(txt)
        return False

    def _submit_mrc(self, dry_run=False):
        fee_txt = self.e_fee.get_text().strip()
        fee = fee_txt if fee_txt else None
        self._busy = True
        self._sync_buttons()
        self._set_msg("Running MRC dry-run..." if dry_run else "Submitting createmrcrequest...", is_err=False)

        def _worker():
            ok, res = node_ops.create_mrc_request(self._node_cfg, fee=fee, dry_run=dry_run)
            GLib.idle_add(self._on_submit_done, ok, res, dry_run)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_submit_done(self, ok, res, dry_run):
        self._busy = False
        self._sync_buttons()
        if ok:
            pretty = json.dumps(res, indent=2, default=str) if isinstance(res, (dict, list)) else str(res)
            self.txt_raw.get_buffer().set_text(pretty)
            if dry_run:
                self._set_msg("Dry-run succeeded — review details above.", is_err=False)
            else:
                self._set_msg("MRC request submitted successfully!", is_err=False)
                if self._on_done:
                    self._on_done("MRC request submitted")
        else:
            self._set_msg(str(res), is_err=True)
        return False


class SideStakesDialog(Gtk.Window):
    """Inspect active local & mandatory sidestake allocations (`listsidestakes`)."""

    def __init__(self, parent, node_cfg):
        w, h = scale_dialog_size(parent, 700, 440)
        super().__init__(
            title="Active Side-Staking Splits",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._node_cfg = dict(node_cfg or {})
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(16)
        self.set_child(root)

        self.lbl_summary = Gtk.Label(label="Loading sidestakes (`listsidestakes`)...", xalign=0, wrap=True)
        self.lbl_summary.add_css_class("accent")
        root.append(self.lbl_summary)

        sc = Gtk.ScrolledWindow(vexpand=True)
        self.list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        sc.set_child(self.list_box)
        root.append(sc)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_refresh = Gtk.Button(label="↻ Refresh")
        self.btn_refresh.connect("clicked", lambda *_: self._load_async())
        spacer = Gtk.Box(hexpand=True)
        btn_close = Gtk.Button(label="Close")
        btn_close.connect("clicked", lambda *_: self.close())
        btn_row.append(self.btn_refresh)
        btn_row.append(spacer)
        btn_row.append(btn_close)
        root.append(btn_row)

        self._load_async()

    def _load_async(self):
        self.btn_refresh.set_sensitive(False)

        def _worker():
            items, err = node_ops.get_sidestakes(self._node_cfg)
            GLib.idle_add(self._on_loaded, items, err)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_loaded(self, items, err):
        self.btn_refresh.set_sensitive(True)
        clear_box(self.list_box)
        if err:
            self.lbl_summary.set_text(f"Error: {err}")
            return False

        tot_pct = sum(float(s.get("allocation_pct") or 0.0) for s in items)
        mand_c = sum(1 for s in items if s.get("mandatory"))
        local_c = len(items) - mand_c
        self.lbl_summary.set_text(
            f"{len(items)} active sidestake(s) ({local_c} local, {mand_c} mandatory)  •  "
            f"Total allocated: {tot_pct:.2f}%"
        )

        if not items:
            lbl = Gtk.Label(
                label="No local or mandatory sidestakes configured on this daemon.",
                xalign=0,
                wrap=True,
            )
            lbl.add_css_class("muted")
            self.list_box.append(lbl)
            return False

        for idx, ss in enumerate(items):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")
            lbl_kind = Gtk.Label(label=ss.get("kind", "Local"), xalign=0)
            lbl_kind.set_size_request(86, -1)
            lbl_kind.add_css_class("status-warn" if ss.get("mandatory") else "accent")
            lbl_pct = Gtk.Label(label=f"{float(ss.get('allocation_pct') or 0.0):.2f}%", xalign=1)
            lbl_pct.set_size_request(70, -1)
            lbl_pct.add_css_class("status-ok")
            lbl_pct.add_css_class("mono")
            lbl_addr = Gtk.Label(label=ss.get("address", "-"), xalign=0, selectable=True, hexpand=True)
            lbl_addr.add_css_class("mono")
            lbl_desc = Gtk.Label(label=ss.get("description") or ss.get("status") or "-", xalign=0)
            lbl_desc.add_css_class("muted")
            for w_item in (lbl_kind, lbl_pct, lbl_addr, lbl_desc):
                row.append(w_item)
            self.list_box.append(row)
        return False


class PeerManageDialog(Gtk.Window):
    """Add/connect peers (`addnode`) and manage banned IPs/subnets (`listbanned` / `setban`)."""

    def __init__(self, parent, node_cfg, on_changed=None):
        w, h = scale_dialog_size(parent, 680, 500)
        super().__init__(
            title="Peer & Ban Management",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._node_cfg = dict(node_cfg or {})
        self._on_changed = on_changed

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(16)
        self.set_child(root)

        # Section 1: Add / Connect Peer
        add_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        add_card.add_css_class("card-box")
        lbl_h1 = Gtk.Label(label="ADD / CONNECT PEER (`addnode`)", xalign=0)
        lbl_h1.add_css_class("section-title")
        add_card.append(lbl_h1)

        add_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.e_addr = Gtk.Entry(placeholder_text="host:port (e.g. 67.231.28.123:32749)", hexpand=True)
        self.dd_cmd = Gtk.DropDown.new_from_strings(["onetry", "add", "remove"])
        btn_add = Gtk.Button(label="Apply")
        btn_add.add_css_class("suggested-action")
        btn_add.connect("clicked", self._on_add_peer)
        for w_item in (self.e_addr, self.dd_cmd, btn_add):
            add_row.append(w_item)
        add_card.append(add_row)
        root.append(add_card)

        # Section 2: Manual Ban + Banned List
        ban_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        ban_card.add_css_class("card-box")
        lbl_h2 = Gtk.Label(label="BANNED PEERS (`listbanned` / `setban`)", xalign=0)
        lbl_h2.add_css_class("section-title")
        ban_card.append(lbl_h2)

        ban_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.e_ban_ip = Gtk.Entry(placeholder_text="IP or CIDR subnet to ban", hexpand=True)
        self.dd_ban_dur = Gtk.DropDown.new_from_strings(["1 hour (3600s)", "24 hours (86400s)", "7 days", "30 days"])
        self.dd_ban_dur.set_selected(1)
        self._ban_secs = [3600, 86400, 7 * 86400, 30 * 86400]
        btn_ban = Gtk.Button(label="🚫 Ban")
        btn_ban.add_css_class("destructive-action")
        btn_ban.connect("clicked", self._on_manual_ban)
        for w_item in (self.e_ban_ip, self.dd_ban_dur, btn_ban):
            ban_row.append(w_item)
        ban_card.append(ban_row)

        sc = Gtk.ScrolledWindow(vexpand=True)
        self.banned_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        sc.set_child(self.banned_box)
        ban_card.append(sc)
        root.append(ban_card)

        self.lbl_msg = Gtk.Label(label="", xalign=0, wrap=True, visible=False)
        root.append(self.lbl_msg)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_ref = Gtk.Button(label="↻ Refresh Banned")
        btn_ref.connect("clicked", lambda *_: self._load_banned_async())
        spacer = Gtk.Box(hexpand=True)
        btn_close = Gtk.Button(label="Close")
        btn_close.connect("clicked", lambda *_: self.close())
        btn_row.append(btn_ref)
        btn_row.append(spacer)
        btn_row.append(btn_close)
        root.append(btn_row)

        self._load_banned_async()

    def _set_msg(self, text, is_err=False):
        for c in ("status-ok", "status-err"):
            self.lbl_msg.remove_css_class(c)
        self.lbl_msg.add_css_class("status-err" if is_err else "status-ok")
        self.lbl_msg.set_text(text)
        self.lbl_msg.set_visible(True)

    def _on_add_peer(self, *_):
        addr = self.e_addr.get_text().strip()
        cmd = ["onetry", "add", "remove"][self.dd_cmd.get_selected()]
        if not addr:
            self._set_msg("Enter a peer address first.", is_err=True)
            return

        def _worker():
            ok, msg = node_ops.add_peer_node(self._node_cfg, addr, command=cmd)
            GLib.idle_add(self._on_action_done, ok, msg, False)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_manual_ban(self, *_):
        ip = self.e_ban_ip.get_text().strip()
        secs = self._ban_secs[self.dd_ban_dur.get_selected()]
        if not ip:
            self._set_msg("Enter an IP or subnet to ban.", is_err=True)
            return

        def _worker():
            ok, msg = node_ops.ban_peer(self._node_cfg, ip, duration_sec=secs)
            GLib.idle_add(self._on_action_done, ok, msg, True)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_unban(self, subnet):
        def _worker():
            ok, msg = node_ops.unban_peer(self._node_cfg, subnet)
            GLib.idle_add(self._on_action_done, ok, msg, True)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_action_done(self, ok, msg, reload_banned):
        self._set_msg(msg, is_err=not ok)
        if ok:
            if reload_banned:
                self._load_banned_async()
            if self._on_changed:
                self._on_changed(msg)
        return False

    def _load_banned_async(self):
        def _worker():
            items, err = node_ops.list_banned_peers(self._node_cfg)
            GLib.idle_add(self._on_banned_loaded, items, err)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_banned_loaded(self, items, err):
        clear_box(self.banned_box)
        if err:
            lbl = Gtk.Label(label=f"Error: {err}", xalign=0, wrap=True)
            lbl.add_css_class("status-err")
            self.banned_box.append(lbl)
            return False
        if not items:
            lbl = Gtk.Label(label="No peers are currently banned.", xalign=0)
            lbl.add_css_class("muted")
            self.banned_box.append(lbl)
            return False
        for idx, b in enumerate(items):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")
            lbl_a = Gtk.Label(label=b.get("address", "-"), xalign=0, hexpand=True)
            lbl_a.add_css_class("mono")
            lbl_u = Gtk.Label(label=f"Until: {gridcoin_rpc.fmt_timestamp(b.get('banned_until'))}", xalign=0)
            lbl_u.add_css_class("muted")
            lbl_r = Gtk.Label(label=b.get("ban_reason", ""), xalign=0)
            lbl_r.add_css_class("muted")
            btn_u = Gtk.Button(label="Unban")
            btn_u.add_css_class("mini-btn")
            btn_u.connect("clicked", lambda _b, sub=b["address"]: self._on_unban(sub))
            for w_item in (lbl_a, lbl_u, lbl_r, btn_u):
                row.append(w_item)
            self.banned_box.append(row)
        return False


class StopDaemonDialog(Gtk.Window):
    """Explicit confirmation dialog for graceful `stop` RPC on the connected daemon."""

    def __init__(self, parent, node_cfg, is_testnet=False, on_stopped=None):
        w, h = scale_dialog_size(parent, 520, 260)
        node_name = (node_cfg or {}).get("name") or (node_cfg or {}).get("host") or "Node"
        tag = " [TESTNET]" if is_testnet else ""
        super().__init__(
            title=f"Stop Daemon — {node_name}{tag}",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._node_cfg = dict(node_cfg or {})
        self._on_stopped = on_stopped

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(16)
        self.set_child(root)

        lbl_warn = Gtk.Label(
            label=(
                f"Send graceful `stop` RPC to `{node_name}`{tag}?\n\n"
                "This cleanly shuts down `gridcoinresearchd` (useful before upgrading or recompiling). "
                "The node will remain offline until started again on the host."
            ),
            xalign=0,
            wrap=True,
        )
        lbl_warn.add_css_class("status-warn")
        root.append(lbl_warn)

        self.e_confirm = Gtk.Entry(placeholder_text="Type STOP to enable shutdown")
        self.e_confirm.connect("changed", self._on_text_changed)
        root.append(self.e_confirm)

        self.lbl_msg = Gtk.Label(label="", xalign=0, wrap=True, visible=False)
        root.append(self.lbl_msg)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_cancel = Gtk.Button(label="Cancel")
        btn_cancel.connect("clicked", lambda *_: self.close())
        self.btn_stop = Gtk.Button(label="⏻ Stop Daemon")
        self.btn_stop.add_css_class("destructive-action")
        self.btn_stop.set_sensitive(False)
        self.btn_stop.connect("clicked", self._on_stop)
        btn_row.append(btn_cancel)
        btn_row.append(self.btn_stop)
        root.append(btn_row)

    def _on_text_changed(self, *_):
        self.btn_stop.set_sensitive(self.e_confirm.get_text().strip().upper() == "STOP")

    def _on_stop(self, *_):
        self.btn_stop.set_sensitive(False)

        def _worker():
            ok, msg = node_ops.stop_daemon(self._node_cfg)
            GLib.idle_add(self._on_done, ok, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_done(self, ok, msg):
        if ok:
            if self._on_stopped:
                self._on_stopped(msg)
            self.close()
        else:
            self.lbl_msg.add_css_class("status-err")
            self.lbl_msg.set_text(msg)
            self.lbl_msg.set_visible(True)
            self._on_text_changed()
        return False
