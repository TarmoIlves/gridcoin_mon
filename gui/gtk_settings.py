"""GTK 4 App Preferences dialog with two-row Node / SSH Tunnel cards."""

import copy
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gtk

from core import config_manager, ssh_remote
from core.themes import PRESET_THEMES, hex_to_rgb
from gui.gtk_theme import (
    DEFAULT_LOG_FONT_SIZE,
    DEFAULT_UI_FONT_SCALE,
    MAX_LOG_FONT_SIZE,
    MAX_UI_FONT_SCALE,
    MIN_LOG_FONT_SIZE,
    MIN_UI_FONT_SCALE,
    scale_dialog_size,
    style_dialog_window,
)


def _rgb_f(hex_color, fallback=(0, 27, 51)):
    r, g, b = hex_to_rgb(hex_color, fallback=fallback)
    return r / 255.0, g / 255.0, b / 255.0


def _lift(rgb, amt):
    return tuple(min(1.0, c + amt) for c in rgb)


def _draw_theme_swatch(cr, w, h, bg_hex, acc_hex, active=False):
    """Draw a compact Cairo color chip (bg + elevated card + accent bar)."""
    bg = _rgb_f(bg_hex, (0, 27, 51))
    acc = _rgb_f(acc_hex, (0, 215, 255))
    card = _lift(bg, 0.07)

    cr.set_source_rgb(*bg)
    cr.rectangle(0, 0, w, h)
    cr.fill()

    cr.set_source_rgb(*card)
    cr.rectangle(4, 5, w - 8, h - 10)
    cr.fill()

    # Accent header strip & dot
    cr.set_source_rgb(*acc)
    cr.rectangle(4, 5, w - 8, 4)
    cr.fill()
    cr.arc(11, h - 10, 3.0, 0, 6.2831853)
    cr.fill()
    cr.set_source_rgba(0.90, 0.94, 0.98, 0.70)
    cr.rectangle(18, h - 12, max(6, w - 26), 3.5)
    cr.fill()

    # Outer border
    cr.set_source_rgba(*(acc if active else (1.0, 1.0, 1.0)), 0.95 if active else 0.18)
    cr.set_line_width(2.0 if active else 1.0)
    cr.rectangle(0.5, 0.5, w - 1, h - 1)
    cr.stroke()


def _draw_theme_dashboard_preview(cr, w, h, preset_name, bg_hex, acc_hex):
    """Render a miniature live Gridcoin Monitor preview using the selected colors."""
    bg = _rgb_f(bg_hex, (0, 27, 51))
    acc = _rgb_f(acc_hex, (0, 215, 255))
    hdr = _lift(bg, 0.05)
    card = _lift(bg, 0.08)
    alt = _lift(bg, 0.12)

    # Window background
    cr.set_source_rgb(*bg)
    cr.rectangle(0, 0, w, h)
    cr.fill()

    # Top HeaderBar
    hh = 28.0
    cr.set_source_rgb(*hdr)
    cr.rectangle(0, 0, w, hh)
    cr.fill()
    cr.set_source_rgba(*acc, 0.55)
    cr.set_line_width(1.0)
    cr.move_to(0, hh)
    cr.line_to(w, hh)
    cr.stroke()

    cr.select_font_face("Sans", 0, 1)
    cr.set_font_size(11)
    cr.set_source_rgb(*acc)
    cr.move_to(12, 18)
    cr.show_text("⬢ Gridcoin Monitor")

    cr.select_font_face("Monospace", 0, 0)
    cr.set_font_size(9.5)
    cr.set_source_rgba(0.86, 0.92, 0.96, 0.88)
    cr.move_to(162, 18)
    cr.show_text(f"Mainnet-Server  •  {preset_name}")

    # Active accent button on right of header
    btn_w = 78.0
    cr.set_source_rgba(*acc, 0.24)
    cr.rectangle(w - btn_w - 10, 5, btn_w, 18)
    cr.fill()
    cr.set_source_rgba(*acc, 0.90)
    cr.rectangle(w - btn_w - 10, 5, btn_w, 18)
    cr.stroke()
    cr.set_source_rgba(0.95, 0.98, 1.0, 0.96)
    cr.move_to(w - btn_w - 2, 17)
    cr.show_text("📈 Charts")

    # Wallet / Staking KPI card
    pad = 10.0
    y1 = hh + 8.0
    c1_h = 44.0
    cr.set_source_rgb(*card)
    cr.rectangle(pad, y1, w - 2 * pad, c1_h)
    cr.fill()
    cr.set_source_rgba(1.0, 1.0, 1.0, 0.10)
    cr.rectangle(pad, y1, w - 2 * pad, c1_h)
    cr.stroke()

    cr.select_font_face("Monospace", 0, 1)
    cr.set_font_size(12)
    cr.set_source_rgb(*acc)
    cr.move_to(pad + 10, y1 + 18)
    cr.show_text("48,250.75 GRC")
    cr.set_source_rgba(0.25, 0.92, 0.52, 0.95)
    cr.set_font_size(10)
    cr.move_to(pad + 148, y1 + 18)
    cr.show_text("● Staking Active  •  Mag 142.50  •  10 peers")

    cr.set_source_rgba(0.75, 0.82, 0.88, 0.80)
    cr.set_font_size(9.5)
    cr.move_to(pad + 10, y1 + 35)
    cr.show_text(f"Background {bg_hex.upper()}   •   Accent {acc_hex.upper()}")

    # Recent Blocks table preview card
    y2 = y1 + c1_h + 8.0
    c2_h = max(62.0, h - y2 - pad)
    cr.set_source_rgb(*card)
    cr.rectangle(pad, y2, w - 2 * pad, c2_h)
    cr.fill()
    cr.set_source_rgba(1.0, 1.0, 1.0, 0.10)
    cr.rectangle(pad, y2, w - 2 * pad, c2_h)
    cr.stroke()

    # Active tab bar strip
    tab_x = pad + 10
    for idx, tname in enumerate(("Recent Blocks", "Transactions", "Peers", "Research", "Fleet")):
        tw = len(tname) * 6.5 + 14
        if idx == 0:
            cr.set_source_rgba(*acc, 0.22)
            cr.rectangle(tab_x, y2 + 4, tw, 17)
            cr.fill()
            cr.set_source_rgb(*acc)
            cr.rectangle(tab_x, y2 + 19, tw, 2)
            cr.fill()
            cr.set_source_rgb(*acc)
        else:
            cr.set_source_rgba(0.74, 0.82, 0.88, 0.72)
        cr.set_font_size(9.5)
        cr.move_to(tab_x + 6, y2 + 16)
        cr.show_text(tname)
        tab_x += tw + 6

    # Sample zebra table rows
    sample_rows = [
        ("#3,642,500", "2m ago", "PoS+Res", "+34.25 GRC", True),
        ("#3,642,499", "4m ago", "Superblock", "+10.00 GRC", False),
        ("#3,642,498", "6m ago", "PoS", "+10.00 GRC", True),
    ]
    ry = y2 + 28.0
    for idx, (bh, age, kind, amt, is_alt) in enumerate(sample_rows):
        if ry + 16 > y2 + c2_h - 4:
            break
        if idx % 2 == 1:
            cr.set_source_rgb(*alt)
            cr.rectangle(pad + 6, ry - 11, w - 2 * pad - 12, 16)
            cr.fill()
        cr.set_font_size(9.5)
        cr.set_source_rgb(*acc)
        cr.move_to(pad + 12, ry)
        cr.show_text(bh)
        cr.set_source_rgba(0.74, 0.82, 0.88, 0.78)
        cr.move_to(pad + 106, ry)
        cr.show_text(age)
        cr.set_source_rgb(*(acc if kind == "Superblock" else (0.25, 0.92, 0.52) if kind == "PoS+Res" else (0.74, 0.82, 0.88)))
        cr.move_to(pad + 174, ry)
        cr.show_text(kind)
        cr.set_source_rgba(0.25, 0.92, 0.52, 0.95)
        cr.move_to(pad + 266, ry)
        cr.show_text(amt)
        ry += 18.0

    # Subtle outer frame
    cr.set_source_rgba(*acc, 0.45)
    cr.set_line_width(1.2)
    cr.rectangle(0.5, 0.5, w - 1, h - 1)
    cr.stroke()


class SettingsDialog(Gtk.Window):
    def __init__(self, parent, cfg, on_saved):
        w, h = scale_dialog_size(parent, 860, 620)
        super().__init__(
            title="Settings — Gridcoin Monitor",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        self._cfg = copy.deepcopy(cfg)
        self._on_saved = on_saved
        self._node_rows = []

        kc = Gtk.EventControllerKey()
        kc.connect("key-pressed", lambda _c, kv, _kc, _st: (self.close(), True)[1] if kv == Gdk.KEY_Escape else False)
        self.add_controller(kc)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(16)
        self.set_child(root)

        nb = Gtk.Notebook(vexpand=True)
        root.append(nb)

        # ---- Tab 1: Nodes & SSH Tunnels ----
        nodes_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for m in ("top", "bottom", "start", "end"):
            getattr(nodes_page, f"set_margin_{m}")(10)

        lbl_hint = Gtk.Label(
            label=(
                "Local nodes (127.0.0.1) connect directly via local HTTP JSON-RPC. "
                "Remote hosts ALWAYS connect through an encrypted OpenSSH tunnel (Variant B). "
                "Leave RPC User/Password empty to auto-read .cookie / gridcoinresearch.conf into memory."
            ),
            xalign=0,
            wrap=True,
        )
        lbl_hint.add_css_class("muted")
        nodes_page.append(lbl_hint)

        sc_nodes = Gtk.ScrolledWindow(vexpand=True)
        self.nodes_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        sc_nodes.set_child(self.nodes_box)
        nodes_page.append(sc_nodes)

        for n in self._cfg.get("nodes", []):
            self._add_node_card(n)

        btn_add = Gtk.Button(label="+ Add Gridcoin Node", halign=Gtk.Align.START)
        btn_add.connect("clicked", lambda *_: self._add_node_card(config_manager.default_node("Remote Node", "")))
        nodes_page.append(btn_add)
        nb.append_page(nodes_page, Gtk.Label(label="Nodes & SSH"))

        # ---- Tab 2: Display & debug.log ----
        disp_grid = Gtk.Grid(column_spacing=16, row_spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(disp_grid, f"set_margin_{m}")(14)

        def _add_spin(row_idx, label, val, low, high, step=1, digits=0, tip=None):
            lbl = Gtk.Label(label=label, xalign=0)
            adj = Gtk.Adjustment(value=float(val), lower=low, upper=high, step_increment=step)
            sp = Gtk.SpinButton(adjustment=adj, digits=digits)
            if tip:
                sp.set_tooltip_text(tip)
            disp_grid.attach(lbl, 0, row_idx, 1, 1)
            disp_grid.attach(sp, 1, row_idx, 1, 1)
            return sp

        self.sp_refresh = _add_spin(0, "Refresh Interval (seconds):", self._cfg.get("refresh_interval", 10), 2, 120)
        self.sp_timeout = _add_spin(1, "RPC / SSH Timeout (seconds):", self._cfg.get("rpc_timeout", 6.0), 2.0, 30.0, step=0.5, digits=1)
        self.sp_blocks = _add_spin(2, "Recent Blocks Count:", self._cfg.get("block_count", 25), 5, 100)
        self.sp_txs = _add_spin(3, "Recent Transactions Count:", self._cfg.get("tx_count", 40), 5, 200)
        self.sp_log_lines = _add_spin(
            4, "debug.log Visible Lines (0 = hide):", self._cfg.get("log_lines", 8), 0, 40,
            tip="Number of visible debug.log lines at bottom (0 hides the debug.log panel)",
        )
        self.sp_log_buf = _add_spin(5, "debug.log Buffer Lines:", self._cfg.get("log_buffer_lines", 150), 20, 500, step=10)
        self.sp_ui_scale = _add_spin(
            6, "UI Font Scale (%):", self._cfg.get("ui_font_scale", DEFAULT_UI_FONT_SCALE),
            MIN_UI_FONT_SCALE, MAX_UI_FONT_SCALE, step=5,
        )
        self.sp_log_font = _add_spin(
            7, "debug.log Font Size (pt):", self._cfg.get("log_font_size", DEFAULT_LOG_FONT_SIZE),
            MIN_LOG_FONT_SIZE, MAX_LOG_FONT_SIZE,
        )
        self.chk_rem_win = Gtk.CheckButton(label="Remember main window size & maximized state")
        self.chk_rem_win.set_active(bool(self._cfg.get("remember_window_size", False)))
        disp_grid.attach(self.chk_rem_win, 0, 8, 2, 1)

        self.chk_daemon_upd = Gtk.CheckButton(
            label="Check GitHub for Gridcoin daemon updates (Leisure / MANDATORY alerts)"
        )
        self.chk_daemon_upd.set_active(bool(self._cfg.get("check_daemon_updates", True)))
        disp_grid.attach(self.chk_daemon_upd, 0, 9, 2, 1)

        self.chk_min_tray = Gtk.CheckButton(
            label="Minimize to system tray when closing window"
        )
        self.chk_min_tray.set_active(bool(self._cfg.get("minimize_to_tray", False)))
        disp_grid.attach(self.chk_min_tray, 0, 10, 2, 1)
        nb.append_page(disp_grid, Gtk.Label(label="Display & Log"))

        # ---- Tab 3: Theme (with Preset Swatches + Live Dashboard Preview) ----
        th_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for m in ("top", "bottom", "start", "end"):
            getattr(th_page, f"set_margin_{m}")(14)

        preset_names = list(PRESET_THEMES.keys()) + ["Custom"]
        th_cfg = self._cfg.get("theme", {})
        cur_preset = th_cfg.get("preset", "Gridcoin")
        self._preset_names = preset_names

        lbl_sw = Gtk.Label(label="COLOR THEME PRESETS (CLICK TO PREVIEW)", xalign=0)
        lbl_sw.add_css_class("section-title")
        th_page.append(lbl_sw)

        # Clickable preset swatch cards row
        sw_flow = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            homogeneous=True,
            column_spacing=8,
            row_spacing=8,
            max_children_per_line=4,
        )
        self._preset_buttons = {}
        self._preset_swatches = {}

        self.dd_preset = Gtk.DropDown.new_from_strings(preset_names)
        if cur_preset in preset_names:
            self.dd_preset.set_selected(preset_names.index(cur_preset))

        self.e_bg = Gtk.Entry(text=th_cfg.get("bg_hex", "#160d29"))
        self.e_acc = Gtk.Entry(text=th_cfg.get("accent_hex", "#b08cff"))
        self._preview_area = Gtk.DrawingArea(hexpand=True, vexpand=True)
        self._preview_area.set_content_height(195)

        def _draw_live_preview(_area, cr, w_p, h_p):
            sel_nm = self._preset_names[self.dd_preset.get_selected()]
            _draw_theme_dashboard_preview(
                cr,
                w_p,
                h_p,
                sel_nm,
                self.e_bg.get_text().strip() or "#160d29",
                self.e_acc.get_text().strip() or "#b08cff",
            )

        self._preview_area.set_draw_func(_draw_live_preview)

        self._syncing_theme = False

        def _refresh_theme_previews(*_):
            sel_nm = self._preset_names[self.dd_preset.get_selected()]
            for pname, btn in self._preset_buttons.items():
                if pname == sel_nm:
                    btn.add_css_class("suggested-action")
                else:
                    btn.remove_css_class("suggested-action")
                self._preset_swatches[pname].queue_draw()
            self._preview_area.queue_draw()

        def _select_preset_name(pname):
            if pname in self._preset_names:
                self.dd_preset.set_selected(self._preset_names.index(pname))

        for pname in preset_names:
            btn = Gtk.Button()
            btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            sw = Gtk.DrawingArea()
            sw.set_content_width(44)
            sw.set_content_height(26)
            sw.set_valign(Gtk.Align.CENTER)

            def _mk_draw(p_nm):
                def _draw_fn(_a, cr, ww, hh):
                    sel_now = self._preset_names[self.dd_preset.get_selected()]
                    if p_nm in PRESET_THEMES:
                        bgh, ach = PRESET_THEMES[p_nm]["bg_hex"], PRESET_THEMES[p_nm]["accent_hex"]
                    else:
                        bgh = self.e_bg.get_text().strip() or "#001b33"
                        ach = self.e_acc.get_text().strip() or "#00d7ff"
                    _draw_theme_swatch(cr, ww, hh, bgh, ach, active=(sel_now == p_nm))
                return _draw_fn

            sw.set_draw_func(_mk_draw(pname))
            lbl_p = Gtk.Label(label=pname, xalign=0, hexpand=True)
            lbl_p.set_valign(Gtk.Align.CENTER)
            btn_box.append(sw)
            btn_box.append(lbl_p)
            btn.set_child(btn_box)
            btn.connect("clicked", lambda _b, pn=pname: _select_preset_name(pn))
            self._preset_buttons[pname] = btn
            self._preset_swatches[pname] = sw
            sw_flow.append(btn)

        th_page.append(sw_flow)

        # Custom hex controls
        th_grid = Gtk.Grid(column_spacing=14, row_spacing=8)
        th_grid.attach(Gtk.Label(label="Preset:", xalign=0), 0, 0, 1, 1)
        th_grid.attach(self.dd_preset, 1, 0, 1, 1)
        th_grid.attach(Gtk.Label(label="Background Hex:", xalign=0), 2, 0, 1, 1)
        th_grid.attach(self.e_bg, 3, 0, 1, 1)
        th_grid.attach(Gtk.Label(label="Accent Hex:", xalign=0), 4, 0, 1, 1)
        th_grid.attach(self.e_acc, 5, 0, 1, 1)
        th_page.append(th_grid)

        lbl_pv = Gtk.Label(label="LIVE PREVIEW", xalign=0)
        lbl_pv.add_css_class("section-title")
        th_page.append(lbl_pv)
        th_page.append(self._preview_area)

        def _sync_custom(*_):
            if self._syncing_theme:
                return
            self._syncing_theme = True
            sel = self._preset_names[self.dd_preset.get_selected()]
            is_cust = sel == "Custom"
            self.e_bg.set_sensitive(is_cust)
            self.e_acc.set_sensitive(is_cust)
            if sel in PRESET_THEMES:
                self.e_bg.set_text(PRESET_THEMES[sel]["bg_hex"])
                self.e_acc.set_text(PRESET_THEMES[sel]["accent_hex"])
            self._syncing_theme = False
            _refresh_theme_previews()

        self.dd_preset.connect("notify::selected", _sync_custom)
        self.e_bg.connect("changed", lambda *_: _refresh_theme_previews())
        self.e_acc.connect("changed", lambda *_: _refresh_theme_previews())
        _sync_custom()

        nb.append_page(th_page, Gtk.Label(label="Theme"))

        # ---- Tab 4: Wallet Safety Alerts & Notifications ----
        al_grid = Gtk.Grid(column_spacing=16, row_spacing=8)
        for m in ("top", "bottom", "start", "end"):
            getattr(al_grid, f"set_margin_{m}")(14)

        self.chk_al_desktop = Gtk.CheckButton(
            label="Send native desktop notifications for triggered alerts"
        )
        self.chk_al_desktop.set_active(bool(self._cfg.get("alerts_desktop_notifications", True)))
        al_grid.attach(self.chk_al_desktop, 0, 0, 2, 1)

        self.chk_al_unlocked = Gtk.CheckButton(
            label="Critical alert when wallet is left fully Unlocked (not Staking Only)"
        )
        self.chk_al_unlocked.set_active(bool(self._cfg.get("alert_fully_unlocked", True)))
        al_grid.attach(self.chk_al_unlocked, 0, 1, 2, 1)

        self.chk_al_beacon = Gtk.CheckButton(
            label="Warn when research beacon expires in < 14 days"
        )
        self.chk_al_beacon.set_active(bool(self._cfg.get("alert_beacon_expiring", True)))
        al_grid.attach(self.chk_al_beacon, 0, 2, 2, 1)

        self.chk_al_stake = Gtk.CheckButton(
            label="Notify when a new stake is earned"
        )
        self.chk_al_stake.set_active(bool(self._cfg.get("alert_new_stake", True)))
        al_grid.attach(self.chk_al_stake, 0, 3, 2, 1)

        self.chk_al_peers = Gtk.CheckButton(
            label="Warn when node has 0 connected P2P peers"
        )
        self.chk_al_peers.set_active(bool(self._cfg.get("alert_zero_peers", True)))
        al_grid.attach(self.chk_al_peers, 0, 4, 2, 1)

        self.chk_al_offline = Gtk.CheckButton(
            label="Alert when node transitions offline"
        )
        self.chk_al_offline.set_active(bool(self._cfg.get("alert_node_offline", True)))
        al_grid.attach(self.chk_al_offline, 0, 5, 2, 1)

        self.chk_al_stall = Gtk.CheckButton(
            label="Warn when block sync appears stalled"
        )
        self.chk_al_stall.set_active(bool(self._cfg.get("alert_sync_stalled", True)))
        al_grid.attach(self.chk_al_stall, 0, 6, 2, 1)

        pend_thresh_val = float(self._cfg.get("alert_pending_threshold", 500.0))
        pend_enabled = bool(self._cfg.get("alert_pending_research", True)) and pend_thresh_val > 0.0
        self.chk_al_pending = Gtk.CheckButton(
            label="Alert when pending research reaches threshold (GRC):"
        )
        self.chk_al_pending.set_active(pend_enabled)
        self.sp_al_pend = Gtk.SpinButton.new_with_range(1, 1000000, 50)
        self.sp_al_pend.set_digits(0)
        self.sp_al_pend.set_value(pend_thresh_val if pend_thresh_val > 0.0 else 500.0)
        self.sp_al_pend.set_sensitive(pend_enabled)
        self.chk_al_pending.connect("toggled", lambda chk: self.sp_al_pend.set_sensitive(bool(chk.get_active())))
        al_grid.attach(self.chk_al_pending, 0, 7, 1, 1)
        al_grid.attach(self.sp_al_pend, 1, 7, 1, 1)

        nb.append_page(al_grid, Gtk.Label(label="Alerts"))

        # Footer: error label + Cancel / Save
        self.lbl_err = Gtk.Label(label="", xalign=0, wrap=True, visible=False)
        self.lbl_err.add_css_class("status-err")
        root.append(self.lbl_err)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_cancel = Gtk.Button(label="Cancel")
        btn_cancel.connect("clicked", lambda *_: self.close())
        btn_save = Gtk.Button(label="Save & Apply")
        btn_save.add_css_class("suggested-action")
        btn_save.connect("clicked", self._on_save_clicked)
        btn_row.append(btn_cancel)
        btn_row.append(btn_save)
        root.append(btn_row)

    def _add_node_card(self, node_data):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.add_css_class("host-card")

        # Row 1: Name, Host, RPC Port, Network, Transport pill, Delete
        row1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        e_name = Gtk.Entry(text=node_data.get("name", ""), placeholder_text="Display Name")
        e_name.set_size_request(140, -1)
        e_host = Gtk.Entry(text=node_data.get("host", "127.0.0.1"), placeholder_text="127.0.0.1 or SSH server", hexpand=True)
        e_port = Gtk.Entry(text=str(node_data.get("rpc_port", 15715)), placeholder_text="15715")
        e_port.set_width_chars(6)

        dd_net = Gtk.DropDown.new_from_strings(["Mainnet", "Testnet"])
        dd_net.set_selected(1 if str(node_data.get("network", "mainnet")).lower() == "testnet" else 0)

        lbl_pill = Gtk.Label(label="")
        lbl_pill.add_css_class("host-mode-pill")

        btn_del = Gtk.Button(label="✕")
        btn_del.add_css_class("mini-btn")
        btn_del.set_tooltip_text("Remove this node")

        for w in (e_name, e_host, e_port, dd_net, lbl_pill, btn_del):
            row1.append(w)
        card.append(row1)

        # Row 2: SSH Tunnel fields (auto-shown for remote hosts) + Data dir
        row2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        e_suser = Gtk.Entry(text=node_data.get("ssh_user", ""), placeholder_text="SSH User (default: current)")
        e_suser.set_size_request(150, -1)
        e_sport = Gtk.Entry(text=str(node_data.get("ssh_port", 22)), placeholder_text="22")
        e_sport.set_width_chars(5)
        e_jump = Gtk.Entry(text=node_data.get("ssh_jump", ""), placeholder_text="Jump/Bastion (optional)", hexpand=True)
        e_ddir = Gtk.Entry(text=node_data.get("data_dir", ""), placeholder_text="Data dir (default ~/.GridcoinResearch)", hexpand=True)
        for w in (
            Gtk.Label(label="SSH:"), e_suser,
            Gtk.Label(label="Port:"), e_sport,
            e_jump, e_ddir,
        ):
            row2.append(w)
        card.append(row2)

        # Row 3: Optional manual RPC credentials (collapsible / subtle)
        row3 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl_opt = Gtk.Label(label="RPC Auth (optional, leave empty for .cookie):")
        lbl_opt.add_css_class("muted")
        e_ruser = Gtk.Entry(text=node_data.get("rpc_user", ""), placeholder_text="rpcuser")
        e_ruser.set_size_request(130, -1)
        e_rpass = Gtk.PasswordEntry(show_peek_icon=True, hexpand=True)
        e_rpass.set_text(node_data.get("rpc_password", ""))
        e_rpass.set_property("placeholder-text", "rpcpassword (optional)")
        for w in (lbl_opt, e_ruser, e_rpass):
            row3.append(w)
        card.append(row3)

        def _refresh_mode(*_):
            h_txt = e_host.get_text().strip()
            is_loc = ssh_remote.is_local_host(h_txt)
            row2.set_visible(not is_loc)
            if is_loc:
                lbl_pill.set_text("Local RPC")
            elif e_jump.get_text().strip():
                lbl_pill.set_text("🔒 SSH Jump")
            else:
                lbl_pill.set_text("🔒 SSH Tunnel")

        def _on_net_changed(*_):
            is_tn = dd_net.get_selected() == 1
            cur_p = e_port.get_text().strip()
            if is_tn and cur_p in ("", "15715"):
                e_port.set_text("25715")
            elif not is_tn and cur_p in ("", "25715"):
                e_port.set_text("15715")

        e_host.connect("changed", _refresh_mode)
        e_jump.connect("changed", _refresh_mode)
        dd_net.connect("notify::selected", _on_net_changed)
        _refresh_mode()

        rec = {
            "card": card,
            "name": e_name,
            "host": e_host,
            "port": e_port,
            "net": dd_net,
            "suser": e_suser,
            "sport": e_sport,
            "jump": e_jump,
            "ddir": e_ddir,
            "ruser": e_ruser,
            "rpass": e_rpass,
        }
        self._node_rows.append(rec)

        def _remove(*_):
            if len(self._node_rows) <= 1:
                self.lbl_err.set_text("At least one node must remain configured.")
                self.lbl_err.set_visible(True)
                return
            self._node_rows.remove(rec)
            self.nodes_box.remove(card)

        btn_del.connect("clicked", _remove)
        self.nodes_box.append(card)

    def _on_save_clicked(self, *_):
        nodes = []
        for idx, r in enumerate(self._node_rows, 1):
            host = r["host"].get_text().strip() or "127.0.0.1"
            name = r["name"].get_text().strip() or host
            net = "testnet" if r["net"].get_selected() == 1 else "mainnet"
            try:
                rpc_port = ssh_remote.validate_ssh_port(r["port"].get_text().strip() or (25715 if net == "testnet" else 15715), label=f"Node #{idx} RPC port")
            except ValueError as exc:
                self.lbl_err.set_text(str(exc))
                self.lbl_err.set_visible(True)
                return

            suser = r["suser"].get_text().strip()
            sport_raw = r["sport"].get_text().strip() or "22"
            jump = r["jump"].get_text().strip()
            if not ssh_remote.is_local_host(host):
                try:
                    ssh_remote.validate_ssh_host(host, label=f"Node #{idx} host")
                    if suser:
                        ssh_remote.validate_ssh_user(suser, label=f"Node #{idx} SSH user")
                    sport = ssh_remote.validate_ssh_port(sport_raw, label=f"Node #{idx} SSH port")
                    ssh_remote.validate_ssh_jump(jump)
                except ValueError as exc:
                    self.lbl_err.set_text(str(exc))
                    self.lbl_err.set_visible(True)
                    return
            else:
                sport = 22

            nodes.append(config_manager.normalize_node({
                "name": name,
                "host": host,
                "rpc_port": rpc_port,
                "network": net,
                "data_dir": r["ddir"].get_text().strip(),
                "ssh_user": suser,
                "ssh_port": sport,
                "ssh_jump": jump,
                "rpc_user": r["ruser"].get_text().strip(),
                "rpc_password": r["rpass"].get_text(),
            }))

        self._cfg["nodes"] = nodes
        self._cfg["refresh_interval"] = int(self.sp_refresh.get_value())
        self._cfg["rpc_timeout"] = round(float(self.sp_timeout.get_value()), 1)
        self._cfg["block_count"] = int(self.sp_blocks.get_value())
        self._cfg["tx_count"] = int(self.sp_txs.get_value())
        self._cfg["log_lines"] = int(self.sp_log_lines.get_value())
        self._cfg["log_buffer_lines"] = int(self.sp_log_buf.get_value())
        self._cfg["ui_font_scale"] = int(self.sp_ui_scale.get_value())
        self._cfg["log_font_size"] = int(self.sp_log_font.get_value())
        self._cfg["remember_window_size"] = bool(self.chk_rem_win.get_active())
        self._cfg["check_daemon_updates"] = bool(self.chk_daemon_upd.get_active())
        self._cfg["minimize_to_tray"] = bool(self.chk_min_tray.get_active())
        self._cfg["alerts_desktop_notifications"] = bool(self.chk_al_desktop.get_active())
        self._cfg["alert_fully_unlocked"] = bool(self.chk_al_unlocked.get_active())
        self._cfg["alert_beacon_expiring"] = bool(self.chk_al_beacon.get_active())
        self._cfg["alert_new_stake"] = bool(self.chk_al_stake.get_active())
        self._cfg["alert_zero_peers"] = bool(self.chk_al_peers.get_active())
        self._cfg["alert_node_offline"] = bool(self.chk_al_offline.get_active())
        self._cfg["alert_sync_stalled"] = bool(self.chk_al_stall.get_active())
        self._cfg["alert_pending_research"] = bool(self.chk_al_pending.get_active())
        self._cfg["alert_pending_threshold"] = float(self.sp_al_pend.get_value())

        sel_preset = self._preset_names[self.dd_preset.get_selected()]
        self._cfg["theme"] = {
            "preset": sel_preset,
            "bg_hex": self.e_bg.get_text().strip() or "#001b33",
            "accent_hex": self.e_acc.get_text().strip() or "#00d7ff",
        }

        config_manager.save_config(self._cfg)
        self.close()
        if self._on_saved:
            self._on_saved(self._cfg)
