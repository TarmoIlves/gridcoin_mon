"""Top Wallet, Staking & Research (POR) Summary Panel for GTK 4."""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Pango

from core import gridcoin_rpc


def _kv_row(key_text, val_text="-"):
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    lk = Gtk.Label(label=key_text, xalign=0)
    lk.add_css_class("muted")
    lv = Gtk.Label(label=val_text, xalign=1, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
    row.append(lk)
    row.append(lv)
    return row, lv


class WalletSummaryPanel(Gtk.Box):
    """Displays live Gridcoin wallet balances, staking health, and POR research summary."""

    def __init__(self, on_unlock_ssh=None, on_action=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add_css_class("card-box")
        self._on_unlock_ssh = on_unlock_ssh
        self._on_action = on_action

        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl_title = Gtk.Label(label="WALLET & NODE OVERVIEW", xalign=0)
        lbl_title.add_css_class("section-title")
        self.lbl_transport = Gtk.Label(label="", xalign=0)
        self.lbl_transport.add_css_class("host-mode-pill")
        self.lbl_testnet = Gtk.Label(label="TESTNET", xalign=0, visible=False)
        self.lbl_testnet.add_css_class("testnet-pill")
        self.lbl_client = Gtk.Label(label="", xalign=1, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
        self.lbl_client.add_css_class("muted")

        self.btn_charts = Gtk.Button(label="📈 Charts", visible=False)
        self.btn_charts.add_css_class("mini-btn")
        self.btn_charts.set_tooltip_text("Statistics & Analytics Charts (G)")
        self.btn_charts.connect("clicked", lambda *_: self._fire("charts"))

        self.btn_daemon_info = Gtk.Button(label="ℹ Daemon", visible=False)
        self.btn_daemon_info.add_css_class("mini-btn")
        self.btn_daemon_info.set_tooltip_text("Backend Daemon Info & Update Status (i)")
        self.btn_daemon_info.connect("clicked", lambda *_: self._fire("daemon_info"))

        self.btn_lock_toggle = Gtk.Button(label="🔓 Unlock", visible=False)
        self.btn_lock_toggle.add_css_class("mini-btn")
        self.btn_lock_toggle.set_tooltip_text("Unlock or Lock encrypted wallet (U)")
        self.btn_lock_toggle.connect("clicked", lambda *_: self._fire("unlock"))

        self.btn_receive = Gtk.Button(label="⬇ Receive", visible=False)
        self.btn_receive.add_css_class("mini-btn")
        self.btn_receive.set_tooltip_text("View or generate GRC receiving addresses (R)")
        self.btn_receive.connect("clicked", lambda *_: self._fire("receive"))

        self.btn_send = Gtk.Button(label="⬆ Send", visible=False)
        self.btn_send.add_css_class("mini-btn")
        self.btn_send.set_tooltip_text("Send GRC with confirmation (S)")
        self.btn_send.connect("clicked", lambda *_: self._fire("send"))

        self.btn_beacon = Gtk.Button(label="📡 Beacon", visible=False)
        self.btn_beacon.add_css_class("mini-btn")
        self.btn_beacon.set_tooltip_text("Inspect or advertise researcher beacon (B)")
        self.btn_beacon.connect("clicked", lambda *_: self._fire("beacon"))

        self.btn_backup = Gtk.Button(label="💾 Backup", visible=False)
        self.btn_backup.add_css_class("mini-btn")
        self.btn_backup.set_tooltip_text("Run server-side backupwallet (K)")
        self.btn_backup.connect("clicked", lambda *_: self._fire("backup"))

        self.btn_ssh_auth = Gtk.Button(label="🔑 Unlock SSH", visible=False)
        self.btn_ssh_auth.add_css_class("suggested-action")
        self.btn_ssh_auth.add_css_class("mini-btn")
        self.btn_ssh_auth.connect("clicked", lambda *_: self._on_unlock_ssh() if self._on_unlock_ssh else None)
        for w in (
            lbl_title, self.lbl_transport, self.lbl_testnet, self.lbl_client,
            self.btn_daemon_info, self.btn_lock_toggle, self.btn_receive, self.btn_send, self.btn_beacon, self.btn_backup, self.btn_charts,
            self.btn_ssh_auth,
        ):
            hdr.append(w)
        self.append(hdr)

        self.lbl_error = Gtk.Label(label="", xalign=0, wrap=True, visible=False)
        self.lbl_error.add_css_class("status-err")
        self.append(self.lbl_error)

        self.sync_bar = Gtk.ProgressBar(show_text=True, visible=False)
        self.append(self.sync_bar)

        cols = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10, homogeneous=True)
        self.append(cols)

        # Card 1: Balances
        c_bal = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        c_bal.add_css_class("wallet-subcard")
        b_hdr = Gtk.Label(label="BALANCES (GRC)", xalign=0)
        b_hdr.add_css_class("accent")
        self.lbl_total = Gtk.Label(label="0.00 GRC", xalign=0)
        self.lbl_total.add_css_class("metric-big")
        c_bal.append(b_hdr)
        c_bal.append(self.lbl_total)
        r_av, self.lbl_avail = _kv_row("Available:")
        r_st, self.lbl_stake = _kv_row("Staking:")
        r_un, self.lbl_unconf = _kv_row("Unconfirmed / Immature:")
        r_pr, self.lbl_pending = _kv_row("Pending Research:")
        for r in (r_av, r_st, r_un, r_pr):
            c_bal.append(r)
        cols.append(c_bal)

        # Card 2: Staking & Network
        c_stk = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        c_stk.add_css_class("wallet-subcard")
        s_hdr = Gtk.Label(label="STAKING & NETWORK", xalign=0)
        s_hdr.add_css_class("accent")
        self.lbl_staking_state = Gtk.Label(label="Connecting...", xalign=0)
        self.lbl_staking_state.add_css_class("metric-big")
        c_stk.append(s_hdr)
        c_stk.append(self.lbl_staking_state)
        r_lk, self.lbl_lock = _kv_row("Wallet Lock:")
        r_wt, self.lbl_weight = _kv_row("Weight / Net:")
        r_et, self.lbl_expected = _kv_row("Est. Time to Stake:")
        r_df, self.lbl_diff = _kv_row("Difficulty / Peers:")
        for r in (r_lk, r_wt, r_et, r_df):
            c_stk.append(r)
        cols.append(c_stk)

        # Card 3: Research / POR & Chain
        c_por = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        c_por.add_css_class("wallet-subcard")
        p_hdr = Gtk.Label(label="RESEARCH (POR) & CHAIN", xalign=0)
        p_hdr.add_css_class("accent")
        self.lbl_height = Gtk.Label(label="Block -", xalign=0)
        self.lbl_height.add_css_class("metric-big")
        c_por.append(p_hdr)
        c_por.append(self.lbl_height)
        r_cp, self.lbl_cpid = _kv_row("CPID:")
        r_mg, self.lbl_mag = _kv_row("Magnitude:")
        r_bc, self.lbl_beacon = _kv_row("Beacon:")
        r_tx, self.lbl_txcnt = _kv_row("Chain / Wallet Txs:")
        for r in (r_cp, r_mg, r_bc, r_tx):
            c_por.append(r)
        cols.append(c_por)

    def _fire(self, action):
        if self._on_action:
            self._on_action(action)

    def _set_status_class(self, widget, cls):
        for c in ("status-ok", "status-warn", "status-err", "muted"):
            widget.remove_css_class(c)
        if cls:
            widget.add_css_class(cls)

    def set_transport_badge(self, node_cfg):
        host = (node_cfg.get("host") or "127.0.0.1").strip()
        port = node_cfg.get("rpc_port", 15715)
        if host.lower() in ("", "localhost", "127.0.0.1", "::1"):
            self.lbl_transport.set_text(f"Local RPC :{port}")
        elif node_cfg.get("ssh_jump"):
            self.lbl_transport.set_text(f"🔒 SSH Jump → {host}:{port}")
        else:
            self.lbl_transport.set_text(f"🔒 SSH Tunnel → {host}:{port}")

    def show_offline(self, node_cfg, error_msg, auth_required=False):
        self.set_transport_badge(node_cfg)
        self.lbl_testnet.set_visible((node_cfg or {}).get("network") == "testnet")
        self.lbl_client.set_text("Offline")
        self.lbl_error.set_text(f"Connection issue: {error_msg}")
        self.lbl_error.set_visible(True)
        for b in (self.btn_charts, self.btn_daemon_info, self.btn_lock_toggle, self.btn_receive, self.btn_send, self.btn_beacon, self.btn_backup):
            b.set_visible(False)
        self.btn_ssh_auth.set_visible(bool(auth_required))
        self.sync_bar.set_visible(False)
        self.lbl_staking_state.set_text("Offline")
        self._set_status_class(self.lbl_staking_state, "status-err")

    def update(self, node_cfg, summary):
        self.set_transport_badge(node_cfg)
        self.btn_ssh_auth.set_visible(False)
        is_testnet = bool(summary.get("is_testnet")) or (node_cfg or {}).get("network") == "testnet"
        self.lbl_testnet.set_visible(is_testnet)
        unit = "tGRC" if is_testnet else "GRC"
        lock_state = summary.get("lock_state", "locked")
        self.btn_lock_toggle.set_visible(lock_state != "unencrypted")
        self.btn_lock_toggle.set_label("🔒 Lock" if lock_state in ("staking", "unlocked") else "🔓 Unlock")
        for b in (self.btn_charts, self.btn_daemon_info, self.btn_receive, self.btn_send, self.btn_beacon, self.btn_backup):
            b.set_visible(True)
        warn = (summary.get("warnings") or "").strip()
        if warn:
            self.lbl_error.set_text(f"Daemon notice: {warn}")
            self.lbl_error.set_visible(True)
        else:
            self.lbl_error.set_visible(False)

        subver = summary.get("subversion") or "gridcoinresearchd"
        chain = str(summary.get("chain") or "main").title()
        up_s = summary.get("uptime_str") or ""
        up_part = f"  •  Up {up_s}" if up_s else ""
        self.lbl_client.set_text(f"{subver}  •  {chain}{up_part}")

        if summary.get("syncing") or summary.get("sync_pct", 100.0) < 99.95:
            pct = float(summary.get("sync_pct") or 0.0)
            self.sync_bar.set_fraction(max(0.0, min(1.0, pct / 100.0)))
            self.sync_bar.set_text(
                f"Syncing blockchain: {pct:.2f}%  ({summary.get('blocks', 0):,} / {summary.get('headers', 0):,} blocks)"
            )
            self.sync_bar.set_visible(True)
        else:
            self.sync_bar.set_visible(False)

        # Balances
        self.lbl_total.set_text(f"{gridcoin_rpc.fmt_grc(summary.get('total', 0.0), 4)} {unit}")
        self.lbl_avail.set_text(f"{gridcoin_rpc.fmt_grc(summary.get('balance', 0.0), 4)}")
        self.lbl_stake.set_text(f"{gridcoin_rpc.fmt_grc(summary.get('stake', 0.0), 4)}")
        unconf_tot = float(summary.get("unconfirmed", 0.0)) + float(summary.get("immature", 0.0))
        self.lbl_unconf.set_text(f"{gridcoin_rpc.fmt_grc(unconf_tot, 4)}")
        self.lbl_pending.set_text(f"{gridcoin_rpc.fmt_grc(summary.get('pending_reward', 0.0), 4)}")

        # Staking
        if summary.get("staking"):
            self.lbl_staking_state.set_text("● Staking Active")
            self._set_status_class(self.lbl_staking_state, "status-ok")
        else:
            reason = summary.get("staking_reason") or "Not Staking"
            self.lbl_staking_state.set_text(f"○ {reason[:28]}")
            self._set_status_class(self.lbl_staking_state, "status-warn")

        lock_state = summary.get("lock_state", "locked")
        lock_icons = {"locked": "🔒 Locked", "staking": "🔓 Staking Only", "unlocked": "🔓 Unlocked", "unencrypted": "⚠ Unencrypted"}
        self.lbl_lock.set_text(lock_icons.get(lock_state, summary.get("lock_label", "-")))
        self._set_status_class(
            self.lbl_lock,
            "status-ok" if lock_state in ("staking", "unlocked") else ("status-warn" if lock_state == "locked" else "status-err"),
        )

        w_val = float(summary.get("weight") or 0.0)
        nw_val = float(summary.get("net_weight") or 0.0)
        self.lbl_weight.set_text(f"{w_val:,.0f} / {nw_val:,.0f}" if nw_val > 0 else f"{w_val:,.0f}")
        exp = summary.get("expected_time")
        self.lbl_expected.set_text(gridcoin_rpc.fmt_duration(exp) if exp and float(exp) > 0 else "N/A")
        self.lbl_diff.set_text(f"{float(summary.get('difficulty') or 0.0):.4f}  •  {summary.get('connections', 0)} peers")

        # Research & Chain
        self.lbl_height.set_text(f"Block {summary.get('blocks', 0):,}")
        cpid = summary.get("cpid") or "INVESTOR"
        self.lbl_cpid.set_text(cpid if len(cpid) <= 18 else (cpid[:10] + "…" + cpid[-6:]))
        self.lbl_cpid.set_tooltip_text(cpid)
        self.lbl_mag.set_text(f"{float(summary.get('magnitude') or 0.0):.2f}")
        b_st = summary.get("beacon_status") or "None"
        b_age = summary.get("beacon_age")
        self.lbl_beacon.set_text(f"{b_st} ({b_age}d)" if b_age is not None else b_st)
        self._set_status_class(
            self.lbl_beacon,
            "status-ok" if b_st.lower() == "active" else ("muted" if b_st.lower() == "investor" else "status-warn"),
        )
        self.lbl_txcnt.set_text(f"{chain}  •  {summary.get('txcount', 0):,} txs")
