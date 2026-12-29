"""Multi-node Fleet Overview panel for GTK 4 (concurrent mainnet + testnet overview)."""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Pango

from core import fleet_poller, gridcoin_rpc
from gui.gtk_theme import clear_box


class FleetPanel(Gtk.Box):
    """Sortable multi-node Fleet Overview with separate Mainnet (GRC) / Testnet (tGRC) totals."""

    def __init__(self, on_open_node=None, on_refresh=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        self._on_open_node = on_open_node
        self._on_refresh = on_refresh
        self._fleet_data = None
        self._sort_key = "config"
        self._sort_rev = False

        # Aggregate summary bar
        top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.lbl_summary = Gtk.Label(label="Loading Fleet Overview...", xalign=0, hexpand=True, wrap=True)
        self.lbl_summary.add_css_class("accent")
        top_bar.append(self.lbl_summary)

        btn_ref = Gtk.Button(label="↻ Refresh Fleet")
        btn_ref.add_css_class("mini-btn")
        btn_ref.connect("clicked", lambda *_: self._on_refresh() if self._on_refresh else None)
        top_bar.append(btn_ref)
        self.append(top_bar)

        # Sticky sortable column header row
        self._col_defs = [
            ("name", "NODE", 0.0, 150, True),
            ("network", "NET", 0.0, 68, False),
            ("status", "STATUS", 0.0, 96, False),
            ("blocks", "BLOCKS", 1.0, 86, False),
            ("peers", "PEERS", 1.0, 56, False),
            ("balance", "BALANCE", 1.0, 128, False),
            ("magnitude", "MAG", 1.0, 68, False),
            (None, "LOCK", 0.0, 102, False),
            (None, "ALERTS", 0.0, 68, False),
        ]
        self._size_groups = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in self._col_defs]
        self._btn_group = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        self._hdr_buttons = {}

        hdr_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        hdr_row.add_css_class("table-header-row")
        for idx, (skey, title, xalign, min_w, hexp) in enumerate(self._col_defs):
            if skey:
                btn = Gtk.Button(label=title, hexpand=hexp)
                btn.add_css_class("flat")
                btn.add_css_class("mini-btn")
                btn.set_size_request(min_w, -1)
                btn.connect("clicked", self._on_header_clicked, skey)
                self._size_groups[idx].add_widget(btn)
                self._hdr_buttons[skey] = (btn, title)
                hdr_row.append(btn)
            else:
                lbl = Gtk.Label(label=title, xalign=xalign, hexpand=hexp)
                lbl.add_css_class("muted")
                lbl.set_size_request(min_w, -1)
                self._size_groups[idx].add_widget(lbl)
                hdr_row.append(lbl)

        sp = Gtk.Label(label="")
        sp.set_size_request(76, -1)
        self._btn_group.add_widget(sp)
        hdr_row.append(sp)
        self.append(hdr_row)
        self.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        self.scroll = Gtk.ScrolledWindow(vexpand=True)
        self.rows_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.scroll.set_child(self.rows_box)
        self.append(self.scroll)

    def _on_header_clicked(self, _btn, skey):
        if self._sort_key == skey:
            self._sort_rev = not self._sort_rev
        else:
            self._sort_key = skey
            self._sort_rev = skey in ("blocks", "peers", "balance", "magnitude")
        self._refresh_header_arrows()
        self._render()

    def _refresh_header_arrows(self):
        for skey, (btn, title) in self._hdr_buttons.items():
            if skey == self._sort_key:
                btn.set_label(f"{title} {'▼' if self._sort_rev else '▲'}")
            else:
                btn.set_label(title)

    def update(self, fleet_data):
        self._fleet_data = fleet_data
        self._refresh_header_arrows()
        self._render()

    def _render(self):
        clear_box(self.rows_box)
        if not self._fleet_data:
            lbl = Gtk.Label(label="Polling all configured nodes...", xalign=0)
            lbl.add_css_class("muted")
            lbl.set_margin_top(10)
            lbl.set_margin_start(6)
            self.rows_box.append(lbl)
            return

        agg = self._fleet_data.get("aggregate") or {}
        parts = [
            f"Online: {agg.get('online_nodes', 0)}/{agg.get('total_nodes', 0)}",
            f"Staking: {agg.get('staking_nodes', 0)}",
        ]
        if agg.get("mainnet_count", 0) > 0:
            parts.append(
                f"Mainnet: {gridcoin_rpc.fmt_grc(agg.get('mainnet_grc', 0.0), 2)} GRC "
                f"(Mag {agg.get('mainnet_mag', 0.0):.1f})"
            )
        if agg.get("testnet_count", 0) > 0:
            parts.append(
                f"Testnet: {gridcoin_rpc.fmt_grc(agg.get('testnet_grc', 0.0), 2)} tGRC "
                f"(Mag {agg.get('testnet_mag', 0.0):.1f})"
            )
        if agg.get("alert_nodes", 0) > 0:
            parts.append(f"Alerts: {agg.get('alert_nodes', 0)} node(s)")
        self.lbl_summary.set_text("  •  ".join(parts))

        entries = fleet_poller.sort_fleet_entries(
            self._fleet_data.get("entries") or [],
            sort_key=self._sort_key,
            reverse=self._sort_rev,
        )
        if not entries:
            lbl = Gtk.Label(label="No nodes configured.", xalign=0)
            lbl.add_css_class("muted")
            self.rows_box.append(lbl)
            return

        for r_idx, item in enumerate(entries):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.add_css_class("table-row")
            if r_idx % 2 == 1:
                row.add_css_class("table-row-alt")

            online = bool(item.get("online"))
            is_test = bool(item.get("is_testnet"))
            unit = item.get("unit") or ("tGRC" if is_test else "GRC")

            st_css = (
                "status-ok" if item.get("status_key") == "staking"
                else ("status-err" if not online else "status-warn")
            )
            lk_css = (
                "status-err" if (item.get("lock_state") == "unlocked" and item.get("lock_scope_known", True))
                else ("status-ok" if item.get("lock_state") == "staking" else "muted")
            )
            al_css = (
                "status-err" if item.get("has_critical")
                else ("status-warn" if item.get("has_warn") else "status-ok")
            )
            al_tip = "\n".join(f"• {a['title']}: {a['message']}" for a in (item.get("alerts") or [])) or "No active alerts"
            node_tip = f"{item.get('host')}:{item.get('rpc_port')}  •  {item.get('subversion') or item.get('error') or ''}"

            specs = [
                (item.get("name", "Node"), "accent" if online else "status-err", node_tip),
                ("TESTNET" if is_test else "MAIN", "testnet-pill" if is_test else "muted", None),
                (item.get("status_label", "Offline"), st_css, item.get("error") or None),
                (f"{item.get('blocks', 0):,}" if online else "-", "mono", None),
                (str(item.get("connections", 0)) if online else "-", "mono", None),
                (f"{gridcoin_rpc.fmt_grc(item.get('total', 0.0), 2)} {unit}" if online else "-", "mono", None),
                (f"{item.get('magnitude', 0.0):.1f}" if online else "-", "mono", None),
                (item.get("lock_label", "-") if online else "-", lk_css, None),
                (item.get("alert_badge", "OK"), al_css, al_tip),
            ]

            for c_idx, (txt, css, tip) in enumerate(specs):
                _skey, _title, xalign, min_w, hexp = self._col_defs[c_idx]
                lbl = Gtk.Label(label=str(txt), xalign=xalign, hexpand=hexp)
                lbl.set_ellipsize(Pango.EllipsizeMode.END)
                lbl.set_size_request(min_w, -1)
                if css:
                    lbl.add_css_class(css)
                if tip:
                    lbl.set_tooltip_text(str(tip))
                self._size_groups[c_idx].add_widget(lbl)
                row.append(lbl)

            btn_open = Gtk.Button(label="Open →")
            btn_open.add_css_class("mini-btn")
            btn_open.set_tooltip_text(f"Switch to {item.get('name', 'Node')}")
            btn_open.connect("clicked", lambda _b, idx=item["index"]: self._on_open_node(idx) if self._on_open_node else None)
            self._btn_group.add_widget(btn_open)
            row.append(btn_open)
            self.rows_box.append(row)
