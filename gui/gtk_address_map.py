"""GTK 4 Wallet Address Balance Map Pane (`listaddressgroupings` + `listunspent`).

Embedded as Tab 3 (`🗺 Address Balance Map`) inside `UtxoHealthDialog` (`C`),
keeping `gui/gtk_coin_dialogs.py` modular and lean.
"""

import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from core import address_book, address_map
from gui.gtk_theme import clear_box


def _lbl(text, xalign=0.0, css=None, ellipsize=False, hexpand=False, min_width=-1, selectable=False, tooltip=None):
    l = Gtk.Label(label=str(text), xalign=xalign, hexpand=hexpand, selectable=selectable)
    if ellipsize:
        l.set_ellipsize(Pango.EllipsizeMode.END)
    if min_width > 0:
        l.set_size_request(min_width, -1)
    if css:
        for c in (css if isinstance(css, (list, tuple)) else (css,)):
            l.add_css_class(c)
    if tooltip:
        l.set_tooltip_text(str(tooltip))
    return l


def _copy_clipboard(text):
    if not text:
        return
    disp = Gdk.Display.get_default()
    if disp is not None:
        disp.get_clipboard().set(str(text))


class AddressMapPane(Gtk.Box):
    """Per-address GRC balance, common-ownership cluster & UTXO breakdown (`listaddressgroupings`)."""

    def __init__(self, node_cfg, cfg=None, unit="GRC", beacon_addr=""):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8, vexpand=True)
        for m in ("top", "bottom", "start", "end"):
            getattr(self, f"set_margin_{m}")(10)

        self._node_cfg = dict(node_cfg or {})
        self._cfg = cfg or {}
        self._unit = str(unit or "GRC")
        self._beacon_addr = str(beacon_addr or "")
        self._data = None
        self._seq = 0

        # ---- Top Controls ----
        ctrl = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.lbl_status = _lbl(
            "Select Address Balance Map to load `listaddressgroupings`.",
            css="muted",
            ellipsize=True,
            hexpand=True,
        )
        self.lbl_status.set_valign(Gtk.Align.CENTER)
        self.chk_zero = Gtk.CheckButton(label="Show 0-balance")
        self.chk_zero.set_valign(Gtk.Align.CENTER)
        self.chk_zero.connect("toggled", lambda *_: self._render_rows())
        self.btn_reload = Gtk.Button(label="↻ Reload")
        self.btn_reload.set_valign(Gtk.Align.CENTER)
        self.btn_reload.connect("clicked", lambda *_: self.ensure_loaded(force=True))
        for w in (self.lbl_status, self.chk_zero, self.btn_reload):
            ctrl.append(w)
        self.append(ctrl)

        # ---- KPI Strip ----
        self.kpi_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.append(self.kpi_row)

        # ---- Table Header & Scrollable Rows ----
        self.hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.hdr.add_css_class("table-header-row")
        self.append(self.hdr)
        self.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        sc = Gtk.ScrolledWindow(vexpand=True)
        self.rows_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        sc.set_child(self.rows_box)
        self.append(sc)

    def ensure_loaded(self, force=False, utxos=None):
        if not force and self._data is not None:
            return
        self._seq += 1
        seq = self._seq
        self.btn_reload.set_sensitive(False)
        self._set_status("Loading wallet address clusters (`listaddressgroupings`)...", "accent")
        ab_map = {c["address"]: c["label"] for c in address_book.list_contacts(self._cfg)}

        def _worker():
            data, err = address_map.fetch_address_balance_map(
                self._node_cfg,
                utxos=utxos,
                address_book_map=ab_map,
                beacon_addr=self._beacon_addr,
                timeout=14.0,
            )
            GLib.idle_add(self._on_loaded, seq, data, err)

        threading.Thread(target=_worker, name="gridcoin-addr-map", daemon=True).start()

    def _set_status(self, text, css="muted"):
        for c in ("muted", "accent", "status-ok", "status-warn", "status-err"):
            self.lbl_status.remove_css_class(c)
        if css:
            self.lbl_status.add_css_class(css)
        self.lbl_status.set_text(str(text))
        self.lbl_status.set_tooltip_text(str(text))

    def _on_loaded(self, seq, data, err):
        if seq != self._seq:
            return False
        self.btn_reload.set_sensitive(True)
        if err or not data:
            self._set_status(f"Failed: {err or 'No data'}", "status-err")
            clear_box(self.rows_box)
            self.rows_box.append(_lbl(err or "Could not query listaddressgroupings.", css="status-err"))
            return False
        self._data = data
        self._set_status(
            f"{data['funded_addresses']} funded / {data['total_addresses']} total addresses across {data['group_count']} cluster(s)",
            "status-ok",
        )
        self._render_kpis(data)
        self._render_rows()
        return False

    def _kpi_card(self, title, primary, secondary, primary_css="accent"):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True)
        card.add_css_class("card-box")
        card.append(_lbl(title, css="section-title"))
        card.append(_lbl(primary, css=(primary_css, "mono"), selectable=True, ellipsize=True, tooltip=primary))
        card.append(_lbl(secondary, css="muted", ellipsize=True, tooltip=secondary))
        return card

    def _render_kpis(self, d):
        clear_box(self.kpi_row)
        self.kpi_row.append(
            self._kpi_card("TOTAL BALANCE", f"{d['total_grc']:,.4f} {self._unit}", f"{d['total_utxos']:,} unspent UTXO(s)", primary_css="accent")
        )
        self.kpi_row.append(
            self._kpi_card("FUNDED ADDRESSES", f"{d['funded_addresses']:,} funded", f"{d['total_addresses']:,} total in wallet groupings", primary_css="status-ok")
        )
        self.kpi_row.append(
            self._kpi_card("OWNERSHIP CLUSTERS", f"{d['group_count']:,} group(s)", "Addresses co-spent together share a group", primary_css="mono")
        )

    def _render_rows(self):
        clear_box(self.hdr)
        clear_box(self.rows_box)
        if not self._data:
            return

        show_zero = bool(self.chk_zero.get_active())
        rows = [r for r in (self._data.get("rows") or []) if show_zero or r["balance"] > 0 or r["utxo_count"] > 0]

        cols = [
            ("GRP", 1.0, 44, False),
            ("ADDRESS", 0.0, 275, True),
            ("LABEL / ROLE", 0.0, 140, False),
            ("UTXOS", 1.0, 74, False),
            (f"BALANCE ({self._unit})", 1.0, 130, False),
            ("SHARE", 1.0, 68, False),
        ]
        sgs = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in cols]
        for idx, (t, xa, mw, hx) in enumerate(cols):
            l = _lbl(t, xalign=xa, css="muted", hexpand=hx, min_width=mw)
            sgs[idx].add_widget(l)
            self.hdr.append(l)
        self.hdr.append(_lbl("", min_width=36))

        if not rows:
            self.rows_box.append(_lbl("No funded addresses found (check 'Show 0-balance' to inspect empty addresses).", css="muted"))
            return

        for idx, r in enumerate(rows[:200]):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")

            role = r["label"] or ("Change" if r["is_change"] else "-")
            if r["is_beacon"]:
                role = f"★ Beacon • {role}" if role != "-" else "★ Beacon"
            u_str = f"{r['utxo_count']} ({r['mature_utxos']}m)" if r["utxo_count"] > 0 else "0"
            bal_css = "status-ok" if r["balance"] > 0 else "muted"

            cells = [
                (f"G{r['group_id']}", ("muted", "mono")),
                (r["address"], ("accent" if r["is_beacon"] else "mono", "mono")),
                (role, ("accent" if r["is_beacon"] else "muted",)),
                (u_str, "mono"),
                (f"{r['balance']:,.4f}", (bal_css, "mono")),
                (f"{r['share_pct']:.1f}%", ("muted", "mono")),
            ]
            for c_i, (txt, css) in enumerate(cells):
                _t, xa, mw, hx = cols[c_i]
                l = _lbl(txt, xalign=xa, css=css, ellipsize=hx, hexpand=hx, min_width=mw, selectable=(c_i == 1), tooltip=txt if c_i in (1, 2) else None)
                sgs[c_i].add_widget(l)
                row.append(l)

            b_cp = Gtk.Button(label="📋")
            b_cp.add_css_class("mini-btn")
            b_cp.set_tooltip_text("Copy Gridcoin address")
            b_cp.connect("clicked", lambda _b, a=r["address"]: _copy_clipboard(a))
            row.append(b_cp)
            self.rows_box.append(row)
