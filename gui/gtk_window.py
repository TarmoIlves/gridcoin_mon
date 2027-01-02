"""Main GTK 4 window for Gridcoin Monitor."""

import os
import threading
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk

from core import address_book, alerts, config_manager, daemon_update, fleet_poller, gridcoin_rpc, ssh_remote, ssh_tunnel
from core.version import APP_VERSION, open_url
from gui.gtk_dialogs import AboutDialog, DetailInspectorDialog, HelpDialog, SshSecretDialog
from gui.gtk_fleet import FleetPanel
from gui.gtk_log import DebugLogPanel
from gui.gtk_research_polls import PollVoteDialog, PollsPanel, ResearchPanel
from gui.gtk_settings import SettingsDialog
from gui.gtk_tabs import BlocksPanel, PeersPanel, TransactionsPanel
from gui.gtk_theme import PRESET_THEMES, build_css, load_css_provider, resolve_theme
from gui.gtk_tray import ICON_SVG_PATH, ICONS_DIR, TrayManager, compute_tray_status, send_desktop_notification
from gui.gtk_wallet import WalletSummaryPanel


class GridcoinMonitorWindow(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=f"Gridcoin Monitor v{APP_VERSION}")
        self.cfg = config_manager.load_config()
        if self.cfg.get("remember_window_size", False):
            w = max(800, int(self.cfg.get("window_width", config_manager.DEFAULT_WINDOW_WIDTH)))
            h = max(550, int(self.cfg.get("window_height", config_manager.DEFAULT_WINDOW_HEIGHT)))
            self.set_default_size(w, h)
            if self.cfg.get("window_maximized", False):
                self.maximize()
        else:
            self.set_default_size(
                config_manager.DEFAULT_WINDOW_WIDTH,
                config_manager.DEFAULT_WINDOW_HEIGHT,
            )

        self.connect("close-request", self._on_close_request)
        self.node_idx = 0
        self._fetching = False
        self._poll_seq = 0
        self._pending_refresh = False
        self._syncing_nodes = False
        self._timer_id = None
        self._toast_id = None
        self._modal_scrim_depth = 0
        self._closing = False
        self._force_quit = False
        self._prompted_ssh = set()
        self._last_summary = {}
        self._last_all_txs = []
        self._last_earnings = {}
        self._daemon_release_info = None
        self._checking_daemon_update = False
        self._daemon_update_url = daemon_update.GRIDCOIN_RELEASES_URL
        self._daemon_update_ver = ""
        self._tray = None
        self._alert_tracker = alerts.AlertTracker()
        self._dismissed_alert_ids = set()
        self._current_alert_action = ""
        self._current_alert_id = ""

        settings = Gtk.Settings.get_default()
        if settings is not None:
            settings.set_property("gtk-application-prefer-dark-theme", True)

        display = Gdk.Display.get_default()
        self.css_provider = Gtk.CssProvider()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, self.css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
            try:
                icon_theme = Gtk.IconTheme.get_for_display(display)
                if icon_theme is not None and os.path.isdir(ICONS_DIR):
                    icon_theme.add_search_path(ICONS_DIR)
            except Exception:
                pass
        try:
            Gtk.Window.set_default_icon_name("gridcoin-mon")
            self.set_icon_name("gridcoin-mon")
        except Exception:
            pass
        self._apply_theme()

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_ctrl)

        # ---- HeaderBar ----
        header = Gtk.HeaderBar()
        header.set_title_widget(Gtk.Box())
        self.set_titlebar(header)

        left_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        title_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        if os.path.isfile(ICON_SVG_PATH):
            hdr_icon = Gtk.Image.new_from_file(ICON_SVG_PATH)
        else:
            hdr_icon = Gtk.Image.new_from_icon_name("gridcoin-mon")
        hdr_icon.set_pixel_size(18)
        title_box.append(hdr_icon)
        lbl_title = Gtk.Label(label="GRIDCOIN MONITOR")
        lbl_title.add_css_class("accent")
        lbl_ver = Gtk.Label(label=f"v{APP_VERSION}")
        lbl_ver.add_css_class("muted")
        title_box.append(lbl_title)
        title_box.append(lbl_ver)
        self.lbl_hdr_testnet = Gtk.Label(label="TESTNET", visible=False)
        self.lbl_hdr_testnet.add_css_class("testnet-pill")
        self.lbl_stats = Gtk.Label(label="Connecting...")
        self.lbl_toast = Gtk.Label(label="", visible=False)
        self.lbl_toast.add_css_class("theme-toast")
        for w_l in (title_box, self.lbl_hdr_testnet, self.lbl_stats, self.lbl_toast):
            left_box.append(w_l)
        header.pack_start(left_box)

        right_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)

        btn_refresh = Gtk.Button(label="↻")
        btn_refresh.set_tooltip_text("Refresh now (F5 / Ctrl+R)")
        btn_refresh.connect("clicked", lambda *_: self._poll_async())

        self.btn_prev = Gtk.Button(label="◀")
        self.btn_prev.set_tooltip_text("Previous node (←)")
        self.btn_prev.connect("clicked", lambda *_: self._switch_node(-1))

        self.dd_node = Gtk.DropDown()
        self.dd_node.set_focus_on_click(False)
        self.dd_node.connect("notify::selected", self._on_node_dropdown_changed)
        self.dd_node.set_tooltip_text("Select active Gridcoin node")

        self.btn_next = Gtk.Button(label="▶")
        self.btn_next.set_tooltip_text("Next node (→)")
        self.btn_next.connect("clicked", lambda *_: self._switch_node(1))
        self._sync_node_dropdown()

        # Compact balanced 3-column popover menu (Wallet | Explorer & Research | Daemon & App)
        self._menu_popover = Gtk.Popover()
        self._menu_popover.set_position(Gtk.PositionType.BOTTOM)
        self._menu_popover.set_halign(Gtk.Align.END)
        menu_cols = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        for m in ("top", "bottom", "start", "end"):
            getattr(menu_cols, f"set_margin_{m}")(6)
        self._menu_popover.set_child(menu_cols)

        col_wallet = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        col_wallet.set_size_request(205, -1)
        col_explorer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        col_explorer.set_size_request(210, -1)
        col_daemon = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        col_daemon.set_size_request(205, -1)
        menu_cols.append(col_wallet)
        menu_cols.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        menu_cols.append(col_explorer)
        menu_cols.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        menu_cols.append(col_daemon)

        def add_hdr(col, text):
            lbl = Gtk.Label(label=text, xalign=0)
            lbl.add_css_class("menu-section-title")
            col.append(lbl)

        def add_item(col, label, cb, tooltip=None):
            b = Gtk.Button(label=label)
            b.add_css_class("menu-item-btn")
            if tooltip:
                b.set_tooltip_text(tooltip)
            ch = b.get_child()
            if isinstance(ch, Gtk.Label):
                ch.set_xalign(0)
            b.connect("clicked", lambda w: (self._menu_popover.popdown(), cb(w)))
            col.append(b)
            return b

        # Column 1: Wallet & Security (6 + 3)
        add_hdr(col_wallet, "WALLET & COINS")
        add_item(col_wallet, "🔓 Lock / Unlock (U)", lambda *_: self._open_wallet_unlock(), "Unlock (Staking Only or Full) or Lock encrypted wallet")
        add_item(col_wallet, "⬇ Receive & QR (R)", lambda *_: self._open_receive(), "View receive addresses, QR code, or generate new")
        add_item(col_wallet, "⬆ Send GRC (S)", lambda *_: self._open_send(), "Validate recipient and send GRC with confirmation")
        add_item(col_wallet, "📤 Send Many / Coin Ctrl", lambda *_: self._open_advanced_send(), "Multi-recipient sendmany or manual UTXO input selection")
        add_item(col_wallet, "🪙 UTXO, Split & Map (C)", lambda *_: self._open_utxo_health(), "UTXO Health, Split/Consolidate, Staking What-If & Address Balance Map")
        add_item(col_wallet, "📒 Address Book (A)", lambda *_: self._open_address_book(), "Manage labeled Gridcoin contacts")
        col_wallet.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        add_hdr(col_wallet, "SECURITY & BACKUP")
        add_item(col_wallet, "🔐 Encrypt / Passphrase (P)", lambda *_: self._open_wallet_security(), "Change wallet passphrase or encrypt wallet")
        add_item(col_wallet, "✍ Sign / Verify (Y)", lambda *_: self._open_sign_verify(), "Sign a message or verify a Gridcoin signature")
        add_item(col_wallet, "💾 Backup Wallet (K)", lambda *_: self._open_backup(), "Trigger server-side backupwallet")

        # Column 2: On-Chain Explorer & Research (6 + 4)
        add_hdr(col_explorer, "ON-CHAIN EXPLORER")
        add_item(col_explorer, "📈 Statistics & Charts (G)", lambda *_: self._open_statistics(), "Earnings (PoS/Research), Staking Freq, UTXOs, Chain Trends & Net Traffic")
        add_item(col_explorer, "🔍 Block / Tx / CPID (h)", lambda *_: self._open_block_lookup(), "Universal Explorer: Block height/hash, TxID, CPID, Address or UTC Date")
        add_item(col_explorer, "🔬 Superblock & Δ Delta (Z)", lambda *_: self._open_superblock_analysis(), "Superblock health, Daily Delta, scraper convergence, beacons & protocol rules")
        add_item(col_explorer, "⏳ Mempool & MRC (m)", lambda *_: self._open_mempool(), "Inspect live unconfirmed transactions, pending MRC claims, beacons & votes")
        add_item(col_explorer, "🛡 Network Health (n)", lambda *_: self._open_network_health(), "Client adoption (versionreport), Block v15/v16 signaling, Peer Consensus & Orphans")
        add_item(col_explorer, "⚡ Chain Feed & Supply (c)", lambda *_: self._open_chain_feed(), "Live on-chain contract feed (MRC, Beacons, Polls/Votes) & 24h PoS/Research emission")
        col_explorer.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        add_hdr(col_explorer, "RESEARCH & POLLS")
        add_item(col_explorer, "📡 Beacon Status (B)", lambda *_: self._open_beacon(), "Inspect beacon status & advertise / renew beacon")
        add_item(col_explorer, "⚡ MRC Reward Claim (M)", lambda *_: self._open_mrc_dialog(), "Check MRC eligibility, fee savings & submit Manual Reward Claim")
        add_item(col_explorer, "⇄ Side-Staking Splits", lambda *_: self._open_sidestakes_dialog(), "Inspect active local & mandatory sidestakes")
        add_item(col_explorer, "🗳 Create Poll (N)", lambda *_: self._open_create_poll(), "Create a new Gridcoin network poll (addpoll)")

        # Column 3: Daemon & Application (6 + 4)
        add_hdr(col_daemon, "DAEMON & NODE")
        add_item(col_daemon, "⌨ RPC Console (>)", lambda *_: self._open_rpc_console(), "Run JSON-RPC commands safely with redacted history")
        add_item(col_daemon, "ℹ Daemon Info & Updates (i)", lambda *_: self._open_daemon_info(), "Inspect gridcoinresearchd version, clock quorum, sync & official release status")
        add_item(col_daemon, "📄 Edit gridcoin.conf (F)", lambda *_: self._open_conf_editor(), "Edit daemon gridcoinresearch.conf options & test/prune addnodes")
        add_item(col_daemon, "🌐 Manage Peers & Bans", lambda *_: self._open_peer_manage(), "Add/connect peers or manage banned IPs")
        add_item(col_daemon, "🔑 Unlock SSH Auth", lambda *_: self._prompt_ssh_secret(), "Provide or refresh SSH passphrase / password in memory")
        add_item(col_daemon, "⏻ Stop Daemon (W)", lambda *_: self._open_stop_daemon(), "Gracefully stop gridcoinresearchd (requires STOP confirmation)")
        col_daemon.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        add_hdr(col_daemon, "APPLICATION")
        add_item(col_daemon, "⚙ Settings (Ctrl+,)", self._open_settings, "Configure nodes, SSH tunnels, debug.log & theme")
        add_item(col_daemon, "🎨 Cycle Color Theme (t)", lambda *_: self._cycle_theme(), "Cycle preset color themes live")
        add_item(col_daemon, "? Help & Shortcuts (F1)", self._open_help, "Open keyboard shortcuts & security guide")
        add_item(col_daemon, "⬢ About Gridcoin Monitor", self._open_about, "Version, license & project links")

        btn_menu = Gtk.MenuButton(label="☰", popover=self._menu_popover)
        btn_menu.set_tooltip_text("Menu, Tools, Settings & Help")

        for w_r in (btn_refresh, self.btn_prev, self.dd_node, self.btn_next, btn_menu):
            right_box.append(w_r)
        header.pack_end(right_box)

        # ---- Main Layout ----
        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(main_box, f"set_margin_{m}")(12)

        self._root_overlay = Gtk.Overlay()
        self._root_overlay.set_child(main_box)
        self._modal_scrim = Gtk.Box(visible=False, hexpand=True, vexpand=True)
        self._modal_scrim.add_css_class("modal-scrim")
        self._modal_scrim.set_can_target(False)
        self._root_overlay.add_overlay(self._modal_scrim)
        self.set_child(self._root_overlay)

        # Optional Daemon Update Banner (Leisure / MANDATORY)
        self.daemon_update_banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, visible=False)
        self.daemon_update_banner.add_css_class("update-banner-leisure")
        self.lbl_daemon_update = Gtk.Label(label="", xalign=0, hexpand=True, wrap=True)
        btn_du_open = Gtk.Button(label="Open Release")
        btn_du_open.add_css_class("suggested-action")
        btn_du_open.add_css_class("mini-btn")
        btn_du_open.connect("clicked", lambda *_: open_url(self._daemon_update_url))
        btn_du_info = Gtk.Button(label="ℹ Details")
        btn_du_info.add_css_class("mini-btn")
        btn_du_info.connect("clicked", lambda *_: self._open_daemon_info())
        self.btn_du_dismiss = Gtk.Button(label="✕")
        self.btn_du_dismiss.add_css_class("mini-btn")
        self.btn_du_dismiss.set_tooltip_text("Dismiss notice for this Gridcoin daemon version")
        self.btn_du_dismiss.connect("clicked", self._on_dismiss_daemon_update)
        for widget in (self.lbl_daemon_update, btn_du_info, btn_du_open, self.btn_du_dismiss):
            self.daemon_update_banner.append(widget)
        main_box.append(self.daemon_update_banner)

        # Wallet Safety & Operational Alert Banner
        self.safety_alert_banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, visible=False)
        self.safety_alert_banner.add_css_class("alert-banner-warn")
        self.lbl_safety_alert = Gtk.Label(label="", xalign=0, hexpand=True, wrap=True)
        self.btn_alert_action = Gtk.Button(label="Action", visible=False)
        self.btn_alert_action.add_css_class("suggested-action")
        self.btn_alert_action.add_css_class("mini-btn")
        self.btn_alert_action.connect("clicked", self._on_safety_alert_action)
        self.btn_alert_dismiss = Gtk.Button(label="✕")
        self.btn_alert_dismiss.add_css_class("mini-btn")
        self.btn_alert_dismiss.set_tooltip_text("Dismiss non-critical alert for this session")
        self.btn_alert_dismiss.connect("clicked", self._on_dismiss_safety_alert)
        for widget in (self.lbl_safety_alert, self.btn_alert_action, self.btn_alert_dismiss):
            self.safety_alert_banner.append(widget)
        main_box.append(self.safety_alert_banner)

        # Top: Wallet & Node Overview
        self.wallet_panel = WalletSummaryPanel(
            on_unlock_ssh=self._prompt_ssh_secret,
            on_action=self._on_wallet_quick_action,
        )
        main_box.append(self.wallet_panel)

        # Center + Bottom split via Gtk.Paned
        center_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, vexpand=True)
        center_card.add_css_class("card-box")
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)
        switcher = Gtk.StackSwitcher(stack=self.stack, halign=Gtk.Align.START)
        center_card.append(switcher)

        self.blocks_panel = BlocksPanel(
            on_inspect=self._inspect_block,
            on_lookup=self._open_block_lookup,
            on_superblock_analysis=self._open_superblock_analysis,
        )
        self.txs_panel = TransactionsPanel(on_inspect=self._inspect_tx, on_export=self._open_export_txs)
        self.peers_panel = PeersPanel(
            on_inspect=self._inspect_peer,
            on_manage=self._open_peer_manage,
            on_disconnect=self._on_disconnect_peer,
            on_ban=self._on_ban_peer,
        )
        self.research_panel = ResearchPanel(
            on_inspect=self._inspect_project,
            on_mrc=self._open_mrc_dialog,
            on_sidestakes=self._open_sidestakes_dialog,
            on_superblock_analysis=self._open_superblock_analysis,
        )
        self.polls_panel = PollsPanel(
            on_vote=self._open_poll_vote,
            on_inspect=self._inspect_poll,
            on_filter_changed=lambda *_: self._poll_async(force=True),
            on_create=self._open_create_poll,
        )

        self.stack.add_titled(self.blocks_panel, "blocks", "Recent Blocks")
        self.stack.add_titled(self.txs_panel, "transactions", "Transactions")
        self.stack.add_titled(self.peers_panel, "peers", "Peers")
        self.stack.add_titled(self.research_panel, "research", "Research")
        self.stack.add_titled(self.polls_panel, "polls", "Polls")
        self.fleet_panel = FleetPanel(
            on_open_node=self._jump_to_fleet_node,
            on_refresh=lambda: self._poll_async(force=True),
        )
        self.stack.add_titled(self.fleet_panel, "fleet", "Fleet")
        center_card.append(self.stack)

        self.log_panel = DebugLogPanel()

        self.main_paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL, vexpand=True)
        self.main_paned.set_start_child(center_card)
        self.main_paned.set_resize_start_child(True)
        self.main_paned.set_shrink_start_child(False)
        self.main_paned.set_end_child(self.log_panel)
        self.main_paned.set_resize_end_child(False)
        self.main_paned.set_shrink_end_child(False)
        main_box.append(self.main_paned)
        self._apply_log_height()

        self.stack.connect("notify::visible-child-name", lambda *_: self._poll_async(force=True))
        self._init_tray()
        self._poll_async()
        self._restart_timer()

    def push_modal_scrim(self):
        self._modal_scrim_depth += 1
        self._modal_scrim.set_visible(True)

    def pop_modal_scrim(self):
        self._modal_scrim_depth = max(0, self._modal_scrim_depth - 1)
        if self._modal_scrim_depth == 0:
            self._modal_scrim.set_visible(False)

    def _active_node(self):
        nodes = self.cfg.get("nodes") or [config_manager.default_node()]
        self.node_idx = max(0, min(self.node_idx, len(nodes) - 1))
        return nodes[self.node_idx], len(nodes)

    def _sync_node_dropdown(self):
        nodes = self.cfg.get("nodes") or [config_manager.default_node()]
        labels = [f"{n.get('name', 'Node')} [{i + 1}/{len(nodes)}]" for i, n in enumerate(nodes)]
        self._syncing_nodes = True
        self.dd_node.set_model(Gtk.StringList.new(labels))
        self.node_idx = max(0, min(self.node_idx, len(nodes) - 1))
        self.dd_node.set_selected(self.node_idx)
        self._syncing_nodes = False
        multi = len(nodes) > 1
        self.btn_prev.set_visible(multi)
        self.btn_next.set_visible(multi)

    def _on_node_dropdown_changed(self, *_):
        if self._syncing_nodes:
            return
        sel = self.dd_node.get_selected()
        nodes = self.cfg.get("nodes") or []
        if 0 <= sel < len(nodes) and sel != self.node_idx:
            self.node_idx = sel
            self.set_focus(None)
            self._poll_async()

    def _switch_node(self, delta):
        nodes = self.cfg.get("nodes") or []
        if len(nodes) <= 1:
            return
        self.node_idx = (self.node_idx + delta) % len(nodes)
        self._sync_node_dropdown()
        self._poll_async()

    def _jump_to_fleet_node(self, idx):
        nodes = self.cfg.get("nodes") or []
        if 0 <= idx < len(nodes):
            self.node_idx = idx
            self._sync_node_dropdown()
            self.stack.set_visible_child_name("blocks")
            self._poll_async(force=True)

    def _apply_theme(self):
        th = resolve_theme(self.cfg)
        css = build_css(
            bg_hex=th["bg_hex"],
            accent_hex=th["accent_hex"],
            ui_font_scale=self.cfg.get("ui_font_scale", 100),
            log_font_size=self.cfg.get("log_font_size", 12),
        )
        load_css_provider(self.css_provider, css)

    def _apply_log_height(self):
        self.log_panel.apply_display_lines(
            self.cfg.get("log_lines", 8),
            self.cfg.get("log_font_size", 12),
        )
        if hasattr(self, "main_paned") and self.main_paned is not None:
            self.main_paned.set_position(-1)

    def _show_toast(self, text):
        if self._toast_id is not None:
            GLib.source_remove(self._toast_id)
            self._toast_id = None
        self.lbl_toast.set_text(text)
        self.lbl_toast.set_visible(True)

        def _hide():
            self._toast_id = None
            self.lbl_toast.set_visible(False)
            return False

        self._toast_id = GLib.timeout_add(2500, _hide)

    def _cycle_theme(self):
        names = list(PRESET_THEMES.keys())
        cur = self.cfg.get("theme", {}).get("preset", "Gridcoin")
        nxt = names[(names.index(cur) + 1) % len(names)] if cur in names else names[0]
        self.cfg["theme"] = {"preset": nxt, **PRESET_THEMES[nxt]}
        config_manager.save_config(self.cfg)
        self._apply_theme()
        self._show_toast(f"Theme: {nxt}")

    def _restart_timer(self):
        if self._timer_id is not None:
            GLib.source_remove(self._timer_id)
        interval_s = max(2, int(self.cfg.get("refresh_interval", 10)))
        self._timer_id = GLib.timeout_add_seconds(interval_s, self._on_timer_tick)

    def _on_timer_tick(self):
        if not self._closing:
            self._poll_async()
        return not self._closing

    def _on_key_pressed(self, _ctrl, keyval, _keycode, state):
        focus = self.get_focus()
        if isinstance(focus, (Gtk.Editable, Gtk.TextView, Gtk.SearchEntry)):
            return False
        ctrl_mod = bool(state & Gdk.ModifierType.CONTROL_MASK)
        if ctrl_mod and keyval in (Gdk.KEY_q, Gdk.KEY_Q):
            self.close()
            return True
        if ctrl_mod and keyval == Gdk.KEY_comma:
            self._open_settings()
            return True
        if keyval == Gdk.KEY_F5 or (ctrl_mod and keyval in (Gdk.KEY_r, Gdk.KEY_R)):
            self._poll_async()
            return True
        if keyval in (Gdk.KEY_F1, Gdk.KEY_question):
            self._open_help()
            return True
        if keyval == Gdk.KEY_1:
            self.stack.set_visible_child_name("blocks")
            return True
        if keyval == Gdk.KEY_2:
            self.stack.set_visible_child_name("transactions")
            return True
        if keyval == Gdk.KEY_3:
            self.stack.set_visible_child_name("peers")
            return True
        if keyval == Gdk.KEY_4:
            self.stack.set_visible_child_name("research")
            return True
        if keyval == Gdk.KEY_5:
            self.stack.set_visible_child_name("polls")
            return True
        if keyval == Gdk.KEY_6:
            self.stack.set_visible_child_name("fleet")
            return True
        if keyval in (Gdk.KEY_t, Gdk.KEY_T) and not ctrl_mod:
            self._cycle_theme()
            return True
        if not ctrl_mod and keyval == Gdk.KEY_U:
            self._open_wallet_unlock()
            return True
        if not ctrl_mod and keyval == Gdk.KEY_R:
            self._open_receive()
            return True
        if not ctrl_mod and keyval == Gdk.KEY_S:
            self._open_send()
            return True
        if not ctrl_mod and keyval == Gdk.KEY_B:
            self._open_beacon()
            return True
        if not ctrl_mod and keyval == Gdk.KEY_K:
            self._open_backup()
            return True
        if not ctrl_mod and keyval == Gdk.KEY_A:
            self._open_address_book()
            return True
        if not ctrl_mod and keyval == Gdk.KEY_P:
            self._open_wallet_security()
            return True
        if not ctrl_mod and keyval == Gdk.KEY_Y:
            self._open_sign_verify()
            return True
        if not ctrl_mod and keyval == Gdk.KEY_C:
            self._open_utxo_health()
            return True
        if not ctrl_mod and keyval == Gdk.KEY_N:
            self._open_create_poll()
            return True
        if not ctrl_mod and keyval in (Gdk.KEY_g, Gdk.KEY_G):
            self._open_statistics()
            return True
        if not ctrl_mod and keyval in (Gdk.KEY_h, Gdk.KEY_H, Gdk.KEY_numbersign):
            self._open_block_lookup()
            return True
        if not ctrl_mod and keyval in (Gdk.KEY_z, Gdk.KEY_Z):
            self._open_superblock_analysis()
            return True
        if not ctrl_mod and keyval == Gdk.KEY_m:
            self._open_mempool()
            return True
        if not ctrl_mod and keyval == Gdk.KEY_n:
            self._open_network_health()
            return True
        if not ctrl_mod and keyval == Gdk.KEY_c:
            self._open_chain_feed()
            return True
        if not ctrl_mod and keyval == Gdk.KEY_greater:
            self._open_rpc_console()
            return True
        if not ctrl_mod and keyval in (Gdk.KEY_i, Gdk.KEY_I):
            self._open_daemon_info()
            return True
        if not ctrl_mod and keyval == Gdk.KEY_F:
            self._open_conf_editor()
            return True
        if not ctrl_mod and keyval == Gdk.KEY_W:
            self._open_stop_daemon()
            return True
        if not ctrl_mod and keyval == Gdk.KEY_M:
            self._open_mrc_dialog()
            return True
        if not ctrl_mod and keyval in (Gdk.KEY_e, Gdk.KEY_E) and self.stack.get_visible_child_name() == "transactions":
            self._open_export_txs("csv")
            return True
        if keyval == Gdk.KEY_Left:
            self._switch_node(-1)
            return True
        if keyval == Gdk.KEY_Right:
            self._switch_node(1)
            return True
        return False

    def _open_settings(self, *_):
        SettingsDialog(self, self.cfg, self._on_settings_saved).present()

    def _on_settings_saved(self, new_cfg):
        self.cfg = new_cfg
        self._prompted_ssh.clear()
        gridcoin_rpc.clear_caches()
        ssh_tunnel.close_all_tunnels()
        self._sync_node_dropdown()
        self._apply_theme()
        self._apply_log_height()
        self._restart_timer()
        self._poll_async()

    def _open_help(self, *_):
        HelpDialog(self).present()

    def _open_about(self, *_):
        AboutDialog(self).present()

    def _on_wallet_quick_action(self, action):
        if action == "charts":
            self._open_statistics()
        elif action == "daemon_info":
            self._open_daemon_info()
        elif action == "unlock":
            self._open_wallet_unlock()
        elif action == "receive":
            self._open_receive()
        elif action == "send":
            self._open_send()
        elif action == "beacon":
            self._open_beacon()
        elif action == "backup":
            self._open_backup()

    def _on_wallet_action_done(self, toast_msg):
        if toast_msg:
            self._show_toast(toast_msg)
        self._poll_async()

    def _open_rpc_console(self, *_):
        from gui.gtk_console import RpcConsoleDialog
        node, _ = self._active_node()
        is_test = bool(self._last_summary.get("is_testnet")) or node.get("network") == "testnet"
        RpcConsoleDialog(self, node, is_testnet=is_test).present()

    def _open_conf_editor(self, *_):
        from gui.gtk_conf_editor import ConfEditorDialog
        node, _ = self._active_node()
        ConfEditorDialog(self, node, summary=self._last_summary).present()

    def _open_block_lookup(self, query=None):
        from core import block_explorer
        from gui.gtk_block_explorer import BlockExplorerDialog, CpidInspectorDialog
        node, _ = self._active_node()
        is_test = bool(self._last_summary.get("is_testnet")) or node.get("network") == "testnet"
        q_str = str(query or "").strip()
        if q_str and block_explorer._HEX32_RE.match(q_str):
            CpidInspectorDialog(
                self,
                node,
                initial_cpid=q_str,
                is_testnet=is_test,
                on_inspect_block_query=self._open_block_lookup,
            ).present()
            return
        BlockExplorerDialog(
            self,
            node,
            initial_query=query,
            is_testnet=is_test,
            on_open_superblock_analysis=self._open_superblock_analysis,
        ).present()

    def _open_superblock_analysis(self, *_):
        from gui.gtk_block_explorer import SuperblockAnalysisDialog
        node, _ = self._active_node()
        SuperblockAnalysisDialog(
            self,
            node,
            summary=self._last_summary,
            on_inspect_block_query=self._open_block_lookup,
        ).present()

    def _open_mempool(self, *_):
        from gui.gtk_mempool import MempoolDialog
        node, _ = self._active_node()
        is_test = bool(self._last_summary.get("is_testnet")) or node.get("network") == "testnet"
        MempoolDialog(
            self,
            node,
            is_testnet=is_test,
            on_open_block=self._open_block_lookup,
            on_open_cpid=self._open_block_lookup,
        ).present()

    def _open_network_health(self, *_):
        from gui.gtk_network_health import NetworkHealthDialog
        node, _ = self._active_node()
        is_test = bool(self._last_summary.get("is_testnet")) or node.get("network") == "testnet"
        NetworkHealthDialog(
            self,
            node,
            is_testnet=is_test,
            on_open_block=self._open_block_lookup,
        ).present()

    def _open_chain_feed(self, *_):
        from gui.gtk_chain_feed import ChainFeedDialog
        node, _ = self._active_node()
        is_test = bool(self._last_summary.get("is_testnet")) or node.get("network") == "testnet"
        ChainFeedDialog(
            self,
            node,
            is_testnet=is_test,
            on_open_block=self._open_block_lookup,
            on_open_cpid=self._open_block_lookup,
        ).present()

    def _open_daemon_info(self, *_):
        from gui.gtk_daemon_info import DaemonInfoDialog
        node, _ = self._active_node()
        DaemonInfoDialog(
            self,
            node,
            release_info=self._daemon_release_info,
            on_release_checked=self._on_daemon_release_fetched,
        ).present()

    def _check_daemon_update_async(self, force=False):
        if self._checking_daemon_update or not self.cfg.get("check_daemon_updates", True):
            return
        self._checking_daemon_update = True

        def _worker():
            rel = daemon_update.fetch_latest_gridcoin_release(force=force, timeout=6.0)
            GLib.idle_add(self._on_daemon_release_fetched, rel)

        threading.Thread(target=_worker, name="gridcoin-daemon-update", daemon=True).start()

    def _on_daemon_release_fetched(self, rel):
        self._checking_daemon_update = False
        if isinstance(rel, dict) and rel.get("ok"):
            self._daemon_release_info = dict(rel)
            self._refresh_daemon_update_banner()
        return False

    def _refresh_daemon_update_banner(self):
        if not self.cfg.get("check_daemon_updates", True) or not self._last_summary or not self._daemon_release_info:
            self.daemon_update_banner.set_visible(False)
            return
        cmp_res = daemon_update.compare_daemon_to_release(self._last_summary, self._daemon_release_info)
        if not cmp_res.get("update_available"):
            self.daemon_update_banner.set_visible(False)
            return
        ver = cmp_res.get("latest_version") or ""
        is_mandatory = cmp_res.get("status") == "mandatory_update"
        if not is_mandatory and ver and ver == str(self.cfg.get("dismissed_daemon_version") or ""):
            self.daemon_update_banner.set_visible(False)
            return
        self._daemon_update_ver = ver
        self._daemon_update_url = cmp_res.get("release_url") or daemon_update.GRIDCOIN_RELEASES_URL
        self.daemon_update_banner.remove_css_class("update-banner-leisure")
        self.daemon_update_banner.remove_css_class("update-banner-mandatory")
        self.lbl_daemon_update.remove_css_class("accent")
        self.lbl_daemon_update.remove_css_class("status-err")
        if is_mandatory:
            self.daemon_update_banner.add_css_class("update-banner-mandatory")
            self.lbl_daemon_update.add_css_class("status-err")
            self.lbl_daemon_update.set_text(f"⚠ {cmp_res['summary_line']} — upgrade required!")
            self.btn_du_dismiss.set_visible(False)
        else:
            self.daemon_update_banner.add_css_class("update-banner-leisure")
            self.lbl_daemon_update.add_css_class("accent")
            self.lbl_daemon_update.set_text(f"⬆ {cmp_res['summary_line']}")
            self.btn_du_dismiss.set_visible(True)
        self.daemon_update_banner.set_visible(True)

    def _on_dismiss_daemon_update(self, *_):
        if self._daemon_update_ver:
            self.cfg["dismissed_daemon_version"] = self._daemon_update_ver
            config_manager.save_config(self.cfg)
        self.daemon_update_banner.set_visible(False)

    def _open_wallet_unlock(self, *_):
        from gui.gtk_wallet_dialogs import WalletUnlockDialog
        node, _ = self._active_node()
        WalletUnlockDialog(self, node, self._last_summary, on_done=self._on_wallet_action_done).present()

    def _open_receive(self, *_):
        from gui.gtk_wallet_dialogs import ReceiveAddressDialog
        node, _ = self._active_node()
        ReceiveAddressDialog(self, node, on_toast=self._show_toast).present()

    def _open_send(self, *_):
        from gui.gtk_wallet_dialogs import SendGrcDialog
        node, _ = self._active_node()
        SendGrcDialog(
            self,
            node,
            self._last_summary,
            cfg=self.cfg,
            on_sent=self._on_wallet_action_done,
            on_open_unlock=self._open_wallet_unlock,
        ).present()

    def _open_address_book(self, *_args, prefill_address="", prefill_label="", prefill_note=""):
        from gui.gtk_security_dialogs import AddressBookDialog
        node, _ = self._active_node()
        is_test = bool(self._last_summary.get("is_testnet")) or node.get("network") == "testnet"
        dlg = AddressBookDialog(
            self,
            self.cfg,
            node_cfg=node,
            is_testnet=is_test,
            on_changed=self._on_wallet_action_done,
            prefill_address=prefill_address,
            prefill_label=prefill_label,
            prefill_note=prefill_note,
        )
        dlg.present()
        if prefill_address:
            dlg.e_label.grab_focus()

    def _open_wallet_security(self, *_):
        from gui.gtk_security_dialogs import WalletSecurityDialog
        node, _ = self._active_node()
        WalletSecurityDialog(
            self, node, summary=self._last_summary, on_done=self._on_wallet_action_done
        ).present()

    def _open_sign_verify(self, *_):
        from gui.gtk_security_dialogs import SignVerifyDialog
        node, _ = self._active_node()
        SignVerifyDialog(self, node, summary=self._last_summary, on_toast=self._show_toast).present()

    def _open_utxo_health(self, *_):
        from gui.gtk_coin_dialogs import UtxoHealthDialog
        node, _ = self._active_node()
        UtxoHealthDialog(
            self, node, summary=self._last_summary, cfg=self.cfg, on_done=self._on_wallet_action_done
        ).present()

    def _open_advanced_send(self, *_):
        from gui.gtk_coin_dialogs import AdvancedSendDialog
        node, _ = self._active_node()
        AdvancedSendDialog(
            self, node, summary=self._last_summary, cfg=self.cfg, on_sent=self._on_wallet_action_done
        ).present()

    def _open_create_poll(self, *_):
        from gui.gtk_coin_dialogs import CreatePollDialog
        node, _ = self._active_node()
        CreatePollDialog(
            self, node, summary=self._last_summary, on_created=self._on_wallet_action_done
        ).present()

    def _open_statistics(self, *_):
        from gui.gtk_charts import StatisticsDialog
        node, _ = self._active_node()
        StatisticsDialog(self, node, summary=self._last_summary).present()

    def _open_beacon(self, *_):
        from gui.gtk_wallet_dialogs import BeaconDialog
        node, _ = self._active_node()
        BeaconDialog(self, node, on_done=self._on_wallet_action_done).present()

    def _open_backup(self, *_):
        from gui.gtk_wallet_dialogs import BackupWalletDialog
        node, _ = self._active_node()
        BackupWalletDialog(self, node, on_done=self._on_wallet_action_done).present()

    def _open_export_txs(self, fmt="csv"):
        from gui.gtk_ops_dialogs import ExportTransactionsDialog
        node, _ = self._active_node()
        ExportTransactionsDialog(
            self,
            self._last_all_txs,
            self._last_earnings,
            node_name=node.get("name") or node.get("host") or "node",
            chain=self._last_summary.get("chain") or node.get("network") or "main",
            fmt=fmt,
            on_done=self._show_toast,
        ).present()

    def _open_mrc_dialog(self, *_):
        from gui.gtk_ops_dialogs import MrcClaimDialog
        node, _ = self._active_node()
        MrcClaimDialog(self, node, summary=self._last_summary, on_done=self._on_wallet_action_done).present()

    def _open_sidestakes_dialog(self, *_):
        from gui.gtk_ops_dialogs import SideStakesDialog
        node, _ = self._active_node()
        SideStakesDialog(self, node).present()

    def _open_peer_manage(self, *_):
        from gui.gtk_ops_dialogs import PeerManageDialog
        node, _ = self._active_node()
        PeerManageDialog(self, node, on_changed=self._on_wallet_action_done).present()

    def _on_disconnect_peer(self, peer):
        from core import node_ops
        node, _ = self._active_node()
        addr = peer.get("addr") or peer.get("id")
        if not addr:
            return

        def _worker():
            ok, msg = node_ops.disconnect_peer(node, addr)
            GLib.idle_add(self._on_wallet_action_done if ok else self._show_toast, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_ban_peer(self, peer):
        from core import node_ops
        node, _ = self._active_node()
        addr = peer.get("addr") or ""
        if not addr:
            return

        def _worker():
            ok, msg = node_ops.ban_peer(node, addr, duration_sec=86400)
            GLib.idle_add(self._on_wallet_action_done if ok else self._show_toast, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _open_stop_daemon(self, *_):
        from gui.gtk_ops_dialogs import StopDaemonDialog
        node, _ = self._active_node()
        is_test = bool(self._last_summary.get("is_testnet")) or node.get("network") == "testnet"
        StopDaemonDialog(self, node, is_testnet=is_test, on_stopped=self._on_wallet_action_done).present()

    def _prompt_ssh_secret(self, *_):
        node, _ = self._active_node()
        if ssh_remote.is_local_host(node.get("host")):
            self._show_toast("Active node is local")
            return

        def _submit(sec):
            ssh_remote.set_session_secret(
                node.get("host"), node.get("ssh_user"), node.get("ssh_port", 22), sec
            )
            self._poll_async()

        SshSecretDialog(self, node, _submit).present()

    def _inspect_block(self, b):
        from gui.gtk_block_explorer import BlockExplorerDialog
        node, _ = self._active_node()
        is_test = bool(self._last_summary.get("is_testnet")) or node.get("network") == "testnet"
        BlockExplorerDialog(
            self,
            node,
            initial_block=b,
            is_testnet=is_test,
            on_open_superblock_analysis=self._open_superblock_analysis,
        ).present()

    def _inspect_tx(self, tx):
        addr = str(tx.get("address") or "").strip()
        bhash = str(tx.get("blockhash") or "").strip()
        pairs = [
            ("Time", gridcoin_rpc.fmt_timestamp(tx.get("time"))),
            ("Type", tx.get("type", "")),
            ("Category", tx.get("category", "")),
            ("Amount (GRC)", f"{float(tx.get('amount') or 0.0):+.8f}"),
            ("Fee (GRC)", f"{float(tx.get('fee') or 0.0):.8f}"),
            ("Confirmations", tx.get("confirmations", 0)),
            ("Label", tx.get("label") or "-"),
            ("Address", addr or "-"),
            ("TxID", tx.get("txid") or "-"),
            ("Block Hash", bhash or "-"),
        ]
        extra_actions = []
        if bhash:
            def _open_tx_block(dlg, bh=bhash):
                dlg.close()
                self._open_block_lookup(bh)

            extra_actions.append(("🧱 Inspect Block", _open_tx_block))
        if addr:
            existing = next(
                (e for e in address_book.list_contacts(self.cfg) if e["address"] == addr),
                None,
            )
            btn_lbl = "📒 Edit Contact in Address Book" if existing else "📒 Save to Address Book"
            pre_lbl = (existing.get("label") if existing else (tx.get("label") or ""))
            pre_note = (existing.get("note") if existing else "")

            def _save_to_book(dlg, a=addr, l=pre_lbl, n=pre_note):
                dlg.close()
                self._open_address_book(prefill_address=a, prefill_label=l, prefill_note=n)

            extra_actions.append((btn_lbl, _save_to_book))

        DetailInspectorDialog(
            self,
            f"Transaction {tx.get('txid_short', '')}",
            pairs,
            tx.get("raw", tx),
            extra_actions=extra_actions,
        ).present()

    def _inspect_peer(self, p):
        pairs = [
            ("Peer ID", p.get("id", 0)),
            ("Address", p.get("addr", "")),
            ("Direction", "Inbound" if p.get("inbound") else "Outbound"),
            ("Subversion", p.get("subver", "")),
            ("Ping", f"{p['ping_ms']:.1f} ms" if p.get("ping_ms") is not None else "N/A"),
            ("Synced Blocks", f"{p.get('synced_blocks', 0):,}"),
            ("Starting Height", f"{p.get('starting_height', 0):,}"),
            ("Bytes Sent", gridcoin_rpc.fmt_bytes(p.get("bytes_sent", 0))),
            ("Bytes Received", gridcoin_rpc.fmt_bytes(p.get("bytes_recv", 0))),
            ("Connected", f"{gridcoin_rpc.fmt_timestamp(p.get('conntime'))} ({gridcoin_rpc.fmt_age(p.get('conntime'))})"),
            ("Ban Score", p.get("banscore", 0)),
        ]
        DetailInspectorDialog(self, f"Peer {p.get('addr', '')}", pairs, p.get("raw", p)).present()

    def _inspect_project(self, proj):
        from gui.gtk_block_explorer import ProjectInspectorDialog

        node, _ = self._active_node()
        is_test = bool((self._last_summary or {}).get("is_testnet")) or node.get("network") == "testnet"
        mag_u = float((self._last_summary or {}).get("magnitude_unit") or 0.25)
        pname = proj.get("name") or proj.get("display_name") or ""
        ProjectInspectorDialog(
            self,
            node,
            project_name=pname,
            magnitude_unit=mag_u,
            is_testnet=is_test,
        ).present()

    def _inspect_poll(self, poll):
        pairs = [
            ("Title", poll.get("title", "")),
            ("Question", poll.get("question", "")),
            ("Poll ID", poll.get("id", "")),
            ("Type", poll.get("poll_type", "")),
            ("Weight Type", poll.get("weight_type", "")),
            ("Response Mode", poll.get("response_type", "")),
            ("Votes", poll.get("votes", 0)),
            ("Expires", poll.get("expiration", "")),
            ("URL", poll.get("url") or "-"),
        ]
        DetailInspectorDialog(self, f"Poll — {poll.get('title', '')}", pairs, poll.get("raw", poll)).present()

    def _open_poll_vote(self, poll):
        node, _ = self._active_node()
        PollVoteDialog(self, node, poll, self._last_summary, on_voted=self._on_wallet_action_done).present()

    def _poll_async(self, force=False):
        if self._closing:
            return
        if self._fetching and not force:
            self._pending_refresh = True
            return
        self._fetching = True
        self._pending_refresh = False
        self._poll_seq += 1
        seq = self._poll_seq

        node, _ = self._active_node()
        node_snap = dict(node)
        active_tab = self.stack.get_visible_child_name() or "blocks"
        block_count = int(self.cfg.get("block_count", 25))
        tx_count = int(self.cfg.get("tx_count", 40))
        log_buf = int(self.cfg.get("log_buffer_lines", 150))
        fetch_log = int(self.cfg.get("log_lines", 8)) > 0
        polls_fin = self.polls_panel.show_finished()
        timeout = float(self.cfg.get("rpc_timeout", 6.0))
        cfg_snap = dict(self.cfg)
        cfg_snap["nodes"] = [dict(n) for n in (self.cfg.get("nodes") or [])]

        def _worker():
            fleet_data = None
            if active_tab == "fleet":
                try:
                    fleet_data = fleet_poller.poll_fleet(cfg_snap, timeout=timeout)
                except Exception:
                    fleet_data = None
            try:
                snap = gridcoin_rpc.poll_node_snapshot(
                    node_snap,
                    block_count=block_count,
                    tx_count=tx_count,
                    log_buffer_lines=log_buf,
                    fetch_log=fetch_log,
                    active_tab="blocks" if active_tab == "fleet" else active_tab,
                    polls_show_finished=polls_fin,
                    timeout=timeout,
                )
                GLib.idle_add(self._on_poll_done, seq, node_snap, active_tab, snap, None, False, fleet_data)
            except PermissionError as exc:
                GLib.idle_add(self._on_poll_done, seq, node_snap, active_tab, None, str(exc), True, fleet_data)
            except Exception as exc:
                GLib.idle_add(self._on_poll_done, seq, node_snap, active_tab, None, str(exc), False, fleet_data)

        threading.Thread(target=_worker, name="gridcoin-poll", daemon=True).start()

    def _on_poll_done(self, seq, node_snap, active_tab, snap, err_msg, auth_required, fleet_data=None):
        if seq != self._poll_seq:
            return False
        self._fetching = False
        if self._closing:
            return False

        if active_tab == "fleet" and fleet_data is not None:
            self.fleet_panel.update(fleet_data)

        cur_node, _ = self._active_node()
        if cur_node.get("host") != node_snap.get("host") or cur_node.get("rpc_port") != node_snap.get("rpc_port"):
            if self._pending_refresh:
                self._poll_async()
            return False

        if err_msg or not snap or not snap.get("online", True):
            shown_err = err_msg or (snap or {}).get("error") or "Unable to connect"
            is_test = node_snap.get("network") == "testnet"
            self.lbl_hdr_testnet.set_visible(is_test)
            self.set_title(f"Gridcoin Monitor v{APP_VERSION} [TESTNET]" if is_test else f"Gridcoin Monitor v{APP_VERSION}")
            self.daemon_update_banner.set_visible(False)
            self.lbl_stats.set_text(f"{node_snap.get('name', 'Node')} • Offline")
            self.wallet_panel.show_offline(node_snap, shown_err, auth_required=auth_required)
            self._update_tray(online=False, node_cfg=node_snap, summary=None)
            self._evaluate_alerts(node_snap, online=False, summary=None, txs=None)
            self.log_panel.update(
                (snap or {}).get("log_entries", []),
                node_name=node_snap.get("name"),
                log_error=(snap or {}).get("log_error") or ("" if (snap or {}).get("log_entries") else shown_err),
            )
            if auth_required:
                h_key = (
                    ssh_remote.strip_host_port(node_snap.get("host")),
                    node_snap.get("ssh_user") or "",
                    int(node_snap.get("ssh_port") or 22),
                )
                if h_key not in self._prompted_ssh:
                    self._prompted_ssh.add(h_key)
                    self._prompt_ssh_secret()
        else:
            s = snap["summary"]
            self._last_summary = dict(s)
            is_test = bool(s.get("is_testnet")) or node_snap.get("network") == "testnet"
            self.lbl_hdr_testnet.set_visible(is_test)
            self.set_title(f"Gridcoin Monitor v{APP_VERSION} [TESTNET]" if is_test else f"Gridcoin Monitor v{APP_VERSION}")
            stk_lbl = "● Staking" if s.get("staking") else ("⏳ Syncing" if s.get("syncing") else "○ Idle")
            self.lbl_stats.set_text(
                f"{str(s.get('chain', 'main')).title()}  •  Block {s.get('blocks', 0):,}  •  "
                f"{s.get('connections', 0)} peers  •  {stk_lbl}"
            )
            self.wallet_panel.update(node_snap, s)
            if self.cfg.get("check_daemon_updates", True):
                if self._daemon_release_info is None:
                    self._check_daemon_update_async(force=False)
                else:
                    self._refresh_daemon_update_banner()
            else:
                self.daemon_update_banner.set_visible(False)
            self._update_tray(online=True, node_cfg=node_snap, summary=s)
            self._evaluate_alerts(
                node_snap,
                online=True,
                summary=s,
                txs=snap.get("all_transactions") or snap.get("transactions"),
            )
            if active_tab == "blocks":
                self.blocks_panel.update(snap.get("blocks", []), is_testnet=is_test)
            elif active_tab == "transactions":
                self._last_all_txs = address_book.enrich_transactions_with_labels(
                    snap.get("all_transactions") or snap.get("transactions") or [], self.cfg
                )
                shown_txs = address_book.enrich_transactions_with_labels(
                    snap.get("transactions", []), self.cfg
                )
                self._last_earnings = dict(snap.get("earnings") or {})
                self.txs_panel.update(
                    shown_txs,
                    earnings_summary=self._last_earnings,
                    is_testnet=is_test,
                )
            elif active_tab == "peers":
                self.peers_panel.update(snap.get("peers", []))
            elif active_tab == "research":
                self.research_panel.update(snap.get("research", {}))
            elif active_tab == "polls":
                self.polls_panel.update(snap.get("polls", []))
            self.log_panel.update(
                snap.get("log_entries", []),
                node_name=node_snap.get("name"),
                log_error=snap.get("log_error", ""),
            )

        if self._pending_refresh:
            self._poll_async()
        return False

    def _init_tray(self):
        try:
            self._tray = TrayManager(
                on_toggle_window=self._tray_toggle_window,
                on_wallet_lock_toggle=self._tray_wallet_lock_toggle,
                on_open_charts=self._tray_open_charts,
                on_quit=self._tray_quit,
            )
            self._tray.start()
        except Exception:
            self._tray = None

    def _tray_toggle_window(self):
        if self._closing:
            return False
        if self.get_visible():
            self.set_visible(False)
        else:
            self.set_visible(True)
            self.present()
        return False

    def _evaluate_alerts(self, node_cfg, online, summary=None, txs=None):
        upd_status = None
        if online and summary and self._daemon_release_info:
            try:
                upd_status = daemon_update.compare_daemon_to_release(summary, self._daemon_release_info)
            except Exception:
                upd_status = None

        active, notifs = self._alert_tracker.evaluate(
            node_cfg,
            self.cfg,
            online=online,
            summary=summary,
            txs=txs,
            daemon_update_info=upd_status,
        )
        # Send newly triggered desktop notifications
        app = self.get_application()
        for n in notifs:
            send_desktop_notification(app, n["title"], n["body"], notif_id=f"gridcoin-{n['id']}")

        # Filter out alerts already covered by daemon_update_banner or dismissed (never hide fully_unlocked)
        visible_alerts = [
            a for a in active
            if a["id"] != "mandatory_upgrade"
            and (a["id"] == "fully_unlocked" or a["id"] not in self._dismissed_alert_ids)
        ]
        banner = alerts.format_alert_banner(visible_alerts)
        if not banner:
            self.safety_alert_banner.set_visible(False)
            self._current_alert_id = ""
            self._current_alert_action = ""
            return

        self._current_alert_id = banner["id"]
        self._current_alert_action = banner["action"]
        for cls in ("alert-banner-critical", "alert-banner-warn", "alert-banner-info"):
            self.safety_alert_banner.remove_css_class(cls)
        sev_cls = {
            "critical": "alert-banner-critical",
            "warn": "alert-banner-warn",
        }.get(banner["severity"], "alert-banner-info")
        self.safety_alert_banner.add_css_class(sev_cls)
        self.lbl_safety_alert.set_text(banner["text"])

        act_labels = {
            "lock_wallet": "🔒 Lock Now",
            "beacon": "📡 Beacon Status",
            "daemon_info": "ℹ Daemon Info",
        }
        if banner["action"] in act_labels:
            self.btn_alert_action.set_label(act_labels[banner["action"]])
            self.btn_alert_action.set_visible(True)
        else:
            self.btn_alert_action.set_visible(False)
        # Never allow dismissing the critical "fully_unlocked" wallet safety warning
        self.btn_alert_dismiss.set_visible(banner["id"] != "fully_unlocked")
        self.safety_alert_banner.set_visible(True)

    def _on_safety_alert_action(self, *_):
        act = self._current_alert_action
        if act == "lock_wallet":
            self._lock_wallet_async()
        elif act == "beacon":
            self._open_beacon()
        elif act == "daemon_info":
            self._open_daemon_info()

    def _on_dismiss_safety_alert(self, *_):
        if self._current_alert_id and self._current_alert_id != "fully_unlocked":
            self._dismissed_alert_ids.add(self._current_alert_id)
        self.safety_alert_banner.set_visible(False)

    def _lock_wallet_async(self):
        node, _ = self._active_node()

        def _lock_worker():
            from core import wallet_actions
            ok, msg = wallet_actions.lock_wallet(node)
            GLib.idle_add(self._show_toast, msg if ok else f"Lock failed: {msg}")
            GLib.idle_add(self._poll_async, True)

        threading.Thread(target=_lock_worker, name="gridcoin-lock-now", daemon=True).start()

    def _tray_wallet_lock_toggle(self):
        if self._closing:
            return False
        s = self._last_summary or {}
        if s.get("lock_state") in ("unlocked", "staking"):
            self._lock_wallet_async()
        else:
            self.set_visible(True)
            self.present()
            self._open_wallet_unlock()
        return False

    def _tray_open_charts(self):
        if self._closing:
            return False
        self.set_visible(True)
        self.present()
        self._open_statistics()
        return False

    def _tray_quit(self):
        self._force_quit = True
        self.close()
        return False

    def _update_tray(self, online, node_cfg, summary=None):
        if self._tray is None:
            return
        name = (node_cfg or {}).get("name") or (node_cfg or {}).get("host") or "Node"
        upd_status = None
        if online and summary and self._daemon_release_info:
            try:
                upd_status = daemon_update.compare_daemon_to_release(summary, self._daemon_release_info)
            except Exception:
                upd_status = None
        st_dot = compute_tray_status(online, summary=summary, daemon_update_info=upd_status)
        unlocked = bool(summary and summary.get("lock_state") in ("unlocked", "staking"))
        if not online or not summary:
            tip = f"{name} — Offline"
        else:
            unit = "tGRC" if summary.get("is_testnet") else "GRC"
            mode = "Staking" if summary.get("staking") else ("Syncing" if summary.get("syncing") else "Idle")
            if upd_status and upd_status.get("status") == "mandatory_update":
                mode = "MANDATORY UPDATE"
            tip = (
                f"{name} ({mode}) • Blk {int(summary.get('blocks') or 0):,} • "
                f"{gridcoin_rpc.fmt_grc(summary.get('total', 0.0), 1)} {unit}"
            )
        self._tray.update_state(tip, status=st_dot, wallet_unlocked=unlocked)

    def _on_close_request(self, *_):
        if self._closing:
            return False
        if (
            not self._force_quit
            and self.cfg.get("minimize_to_tray", False)
            and self._tray is not None
            and self._tray.is_active
        ):
            self.set_visible(False)
            return True
        self._closing = True
        if self._timer_id is not None:
            try:
                GLib.source_remove(self._timer_id)
            except Exception:
                pass
            self._timer_id = None
        if self._tray is not None:
            try:
                self._tray.stop()
            except Exception:
                pass
            self._tray = None
        if self.cfg.get("remember_window_size", False):
            try:
                self.cfg["window_maximized"] = bool(self.is_maximized())
                if not self.is_maximized():
                    self.cfg["window_width"] = max(800, int(self.get_width()))
                    self.cfg["window_height"] = max(550, int(self.get_height()))
                config_manager.save_config(self.cfg)
            except Exception:
                pass
        gridcoin_rpc.clear_caches()
        ssh_tunnel.close_all_tunnels()
        ssh_remote.close_all_sockets()
        return False
