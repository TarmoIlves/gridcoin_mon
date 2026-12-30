"""Center tabbed tables for GTK 4: Recent Blocks, Transactions, and Peers."""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Pango

from core import earnings, gridcoin_rpc
from gui.gtk_theme import clear_box


def _make_cell(text, xalign=0.0, css=None, ellipsize=False, hexpand=False, min_width=None, tooltip=None):
    lbl = Gtk.Label(label=str(text), xalign=xalign, hexpand=hexpand)
    if ellipsize:
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
    if min_width:
        lbl.set_size_request(min_width, -1)
    if css:
        for c in (css if isinstance(css, (list, tuple)) else (css,)):
            lbl.add_css_class(c)
    if tooltip:
        lbl.set_tooltip_text(str(tooltip))
    return lbl


class _StickyTablePanel(Gtk.Box):
    """Base sticky-header + zebra-striped scrollable table panel using Gtk.SizeGroup."""

    def __init__(self, columns, on_inspect=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4, vexpand=True)
        self._columns = []
        self._on_inspect = on_inspect
        self._size_groups = []
        self._btn_group = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)

        self.hdr_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.hdr_row.add_css_class("table-header-row")
        self.append(self.hdr_row)
        self.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        self.scroll = Gtk.ScrolledWindow(vexpand=True)
        self.rows_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.scroll.set_child(self.rows_box)
        self.append(self.scroll)
        self._set_columns(columns)

    def _set_columns(self, columns):
        cols = list(columns)
        if cols == self._columns:
            return
        self._columns = cols
        self._size_groups = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in cols]
        self._btn_group = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        clear_box(self.hdr_row)
        for idx, (title, xalign, min_w, hexp) in enumerate(cols):
            lbl = _make_cell(title, xalign=xalign, css="muted", hexpand=hexp, min_width=min_w)
            self._size_groups[idx].add_widget(lbl)
            self.hdr_row.append(lbl)
        sp = Gtk.Label(label="")
        sp.set_size_request(34, -1)
        self._btn_group.add_widget(sp)
        self.hdr_row.append(sp)

    def render_rows(self, items, row_builder, empty_text="No items available.", extra_buttons_builder=None):
        clear_box(self.rows_box)
        if not items:
            lbl = Gtk.Label(label=empty_text, xalign=0)
            lbl.add_css_class("muted")
            lbl.set_margin_top(10)
            lbl.set_margin_start(6)
            self.rows_box.append(lbl)
            return

        for r_idx, item in enumerate(items):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.add_css_class("table-row")
            if r_idx % 2 == 1:
                row.add_css_class("table-row-alt")

            cells = row_builder(item)
            for c_idx, cell_spec in enumerate(cells):
                text, css, tooltip = cell_spec
                _title, xalign, min_w, hexp = self._columns[c_idx]
                lbl = _make_cell(
                    text,
                    xalign=xalign,
                    css=css,
                    ellipsize=hexp,
                    hexpand=hexp,
                    min_width=min_w,
                    tooltip=tooltip,
                )
                self._size_groups[c_idx].add_widget(lbl)
                row.append(lbl)

            act_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            if extra_buttons_builder:
                for btn in extra_buttons_builder(item):
                    act_box.append(btn)
            btn_i = Gtk.Button(label="ℹ")
            btn_i.add_css_class("mini-btn")
            btn_i.set_tooltip_text("Inspect full details & raw JSON")
            btn_i.connect("clicked", lambda _b, it=item: self._on_inspect(it) if self._on_inspect else None)
            act_box.append(btn_i)
            self._btn_group.add_widget(act_box)
            row.append(act_box)
            self.rows_box.append(row)


class BlocksPanel(Gtk.Box):
    """Tab 1: Quick Block Lookup + Superblock Analysis bar + Recent Blocks table."""

    _MAINNET_COLS = [
        ("HEIGHT", 1.0, 90, False),
        ("AGE", 0.0, 88, False),
        ("TYPE", 0.0, 96, False),
        ("TXS", 1.0, 44, False),
        ("DIFFICULTY", 1.0, 96, False),
        ("MINT (GRC)", 1.0, 100, False),
        ("CPID / MAG", 0.0, 140, False),
        ("BLOCK HASH", 0.0, 180, True),
    ]
    _TESTNET_COLS = [
        ("HEIGHT", 1.0, 86, False),
        ("AGE", 0.0, 80, False),
        ("TYPE", 0.0, 86, False),
        ("TXS", 1.0, 40, False),
        ("DIFFICULTY", 1.0, 88, False),
        ("MINT (tGRC)", 1.0, 92, False),
        ("ORG", 0.0, 165, False),
        ("CLIENT", 0.0, 130, False),
        ("CPID / MAG", 0.0, 125, False),
        ("BLOCK HASH", 0.0, 140, True),
    ]

    def __init__(self, on_inspect=None, on_lookup=None, on_superblock_analysis=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        self._on_lookup = on_lookup
        self._on_sb = on_superblock_analysis

        top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.e_lookup = Gtk.Entry(hexpand=True)
        self.e_lookup.set_valign(Gtk.Align.CENTER)
        self.e_lookup.set_placeholder_text("Explorer: height, hash/TxID, 32-char CPID, YYYY-MM-DD date, 'latest', or 'superblock'  (h / #)")
        self.e_lookup.connect("activate", self._submit_lookup)

        btn_go = Gtk.Button(label="🔍 Lookup Block")
        btn_go.add_css_class("mini-btn")
        btn_go.set_valign(Gtk.Align.CENTER)
        btn_go.set_tooltip_text("Fetch and inspect any block by height or hash (h / #)")
        btn_go.connect("clicked", self._submit_lookup)

        btn_sb = Gtk.Button(label="🔬 Superblocks")
        btn_sb.add_css_class("mini-btn")
        btn_sb.set_valign(Gtk.Align.CENTER)
        btn_sb.set_tooltip_text("Open Superblock Analysis & Scraper Convergence (Z)")
        btn_sb.connect("clicked", lambda *_: self._on_sb() if self._on_sb else None)

        for w_item in (self.e_lookup, btn_go, btn_sb):
            top_bar.append(w_item)
        self.append(top_bar)

        self.table = _StickyTablePanel(columns=self._MAINNET_COLS, on_inspect=on_inspect)
        self.append(self.table)

    def _submit_lookup(self, *_):
        if self._on_lookup:
            q = self.e_lookup.get_text().strip()
            self._on_lookup(q)

    def update(self, blocks, is_testnet=False):
        self.table._set_columns(self._TESTNET_COLS if is_testnet else self._MAINNET_COLS)

        def _build(b):
            btype = b.get("type") or "PoS"
            type_css = "accent" if b.get("is_superblock") else ("status-ok" if btype == "PoS+POR" else "muted")
            cpid = b.get("cpid") or "-"
            mag = float(b.get("magnitude") or 0.0)
            cpid_txt = f"{cpid[:10]} ({mag:.0f})" if cpid not in ("-", "Investor") and mag > 0 else cpid
            mint = float(b.get("mint") or 0.0)
            cells = [
                (f"{b.get('height', 0):,}", ("accent", "mono"), None),
                (gridcoin_rpc.fmt_age(b.get("time")), "muted", gridcoin_rpc.fmt_timestamp(b.get("time"))),
                (btype, type_css, b.get("flags") or btype),
                (str(b.get("tx_count", 0)), "mono", None),
                (f"{float(b.get('difficulty') or 0.0):.4f}", "mono", None),
                (f"{mint:,.2f}" if mint else "-", "status-ok" if mint > 0 else "muted", None),
            ]
            if is_testnet:
                org = b.get("organization") or "-"
                cver = b.get("client_version") or "-"
                org_tip = f"org={org}" + (f" ({cver})" if cver != "-" else "") if org != "-" else "No org tag set on staker"
                cells.append((org, ("accent", "mono") if org != "-" else "muted", org_tip))
                cells.append((cver, ("status-ok", "mono") if cver != "-" else "muted", f"Staker client: {cver}"))
            cells.extend([
                (cpid_txt, "mono", f"CPID: {cpid} | Mag: {mag:.2f}"),
                (b.get("hash_short") or "-", ("muted", "mono"), b.get("hash") or ""),
            ])
            return cells

        self.table.render_rows(blocks, _build, empty_text="Waiting for block data from gridcoinresearchd...")


class TransactionsPanel(Gtk.Box):
    """Tab 2: Earnings summary bar + Export CSV/JSON + Recent Wallet Transactions."""

    def __init__(self, on_inspect=None, on_export=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        self._on_export = on_export

        top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.lbl_earnings = Gtk.Label(label="Loading earnings summary...", xalign=0, hexpand=True, wrap=True)
        self.lbl_earnings.add_css_class("accent")
        btn_csv = Gtk.Button(label="💾 Export CSV")
        btn_csv.add_css_class("mini-btn")
        btn_csv.set_tooltip_text("Export loaded transactions to CSV (e)")
        btn_csv.connect("clicked", lambda *_: self._on_export("csv") if self._on_export else None)
        btn_json = Gtk.Button(label="💾 JSON")
        btn_json.add_css_class("mini-btn")
        btn_json.set_tooltip_text("Export loaded transactions & earnings summary to JSON")
        btn_json.connect("clicked", lambda *_: self._on_export("json") if self._on_export else None)
        for w_item in (self.lbl_earnings, btn_csv, btn_json):
            top_bar.append(w_item)
        self.append(top_bar)

        self.table = _StickyTablePanel(
            columns=[
                ("TIME", 0.0, 152, False),
                ("TYPE", 0.0, 90, False),
                ("AMOUNT (GRC)", 1.0, 120, False),
                ("CONF", 1.0, 62, False),
                ("ADDRESS / LABEL", 0.0, 180, True),
                ("TXID", 0.0, 160, False),
            ],
            on_inspect=on_inspect,
        )
        self.append(self.table)

    def update(self, txs, earnings_summary=None, is_testnet=False):
        unit = "tGRC" if is_testnet else "GRC"
        self.table._set_columns([
            ("TIME", 0.0, 152, False),
            ("TYPE", 0.0, 90, False),
            (f"AMOUNT ({unit})", 1.0, 120, False),
            ("CONF", 1.0, 62, False),
            ("ADDRESS / LABEL", 0.0, 180, True),
            ("TXID", 0.0, 160, False),
        ])
        summary = earnings_summary if isinstance(earnings_summary, dict) and earnings_summary else earnings.summarize_transactions(txs)
        self.lbl_earnings.set_text(earnings.format_earnings_bar(summary, unit=unit))

        def _build(tx):
            kind = tx.get("type") or "Tx"
            amt = float(tx.get("amount") or 0.0)
            if kind in ("Staked", "Received"):
                type_css = "status-ok"
            elif kind in ("Immature",):
                type_css = "status-warn"
            elif kind in ("Sent", "Orphan"):
                type_css = "status-err"
            else:
                type_css = "muted"
            amt_css = "status-ok" if amt > 0 else ("status-err" if amt < 0 else "muted")
            sign = "+" if amt > 0 else ""
            addr_lbl = tx.get("label") or tx.get("address") or "-"
            return [
                (gridcoin_rpc.fmt_timestamp(tx.get("time")), ("muted", "mono"), None),
                (kind, type_css, tx.get("category")),
                (f"{sign}{amt:,.4f}", (amt_css, "mono"), None),
                (str(tx.get("confirmations", 0)), "mono", None),
                (addr_lbl, "mono", tx.get("address") or addr_lbl),
                (tx.get("txid_short") or "-", ("muted", "mono"), tx.get("txid") or ""),
            ]

        self.table.render_rows(txs, _build, empty_text="No recent wallet transactions found.")


class PeersPanel(Gtk.Box):
    """Tab 3: Connected Network Peers with Add/Disconnect/Ban controls."""

    def __init__(self, on_inspect=None, on_manage=None, on_disconnect=None, on_ban=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        self._on_manage = on_manage
        self._on_disconnect = on_disconnect
        self._on_ban = on_ban

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.lbl_summary = Gtk.Label(label="Connected peers", xalign=0, hexpand=True)
        self.lbl_summary.add_css_class("muted")
        btn_manage = Gtk.Button(label="➕ Add / Manage Peers & Bans")
        btn_manage.add_css_class("mini-btn")
        btn_manage.set_tooltip_text("Connect peer (addnode) or view/unban banned IPs")
        btn_manage.connect("clicked", lambda *_: self._on_manage() if self._on_manage else None)
        bar.append(self.lbl_summary)
        bar.append(btn_manage)
        self.append(bar)

        self.table = _StickyTablePanel(
            columns=[
                ("ADDRESS", 0.0, 185, False),
                ("DIR", 0.0, 44, False),
                ("CLIENT / SUBVERSION", 0.0, 175, True),
                ("PING", 1.0, 74, False),
                ("SYNCED", 1.0, 88, False),
                ("TRAFFIC (TX / RX)", 1.0, 142, False),
                ("CONNECTED", 1.0, 82, False),
            ],
            on_inspect=on_inspect,
        )
        self.append(self.table)

    def update(self, peers):
        in_c = sum(1 for p in (peers or []) if p.get("inbound"))
        out_c = len(peers or []) - in_c
        self.lbl_summary.set_text(f"{len(peers or [])} connected peer(s)  ({in_c} inbound / {out_c} outbound)")

        def _build(p):
            ping = p.get("ping_ms")
            if ping is None:
                ping_s, ping_css = "-", "muted"
            else:
                ping_s = f"{ping:.0f} ms"
                ping_css = "status-ok" if ping < 120 else ("status-warn" if ping < 300 else "status-err")
            dir_s = p.get("direction") or "Out"
            traf = f"{gridcoin_rpc.fmt_bytes(p.get('bytes_sent', 0))} / {gridcoin_rpc.fmt_bytes(p.get('bytes_recv', 0))}"
            return [
                (p.get("addr") or "-", "mono", None),
                (dir_s, "accent" if dir_s == "In" else "muted", None),
                (p.get("subver") or "-", "mono", p.get("subver") or ""),
                (ping_s, (ping_css, "mono"), None),
                (f"{p.get('synced_blocks', 0):,}", "mono", None),
                (traf, ("muted", "mono"), None),
                (gridcoin_rpc.fmt_age(p.get("conntime")), "muted", gridcoin_rpc.fmt_timestamp(p.get("conntime"))),
            ]

        def _extra_btns(p):
            btns = []
            if self._on_disconnect:
                b_disc = Gtk.Button(label="✕")
                b_disc.add_css_class("mini-btn")
                b_disc.set_tooltip_text(f"Disconnect {p.get('addr', '')}")
                b_disc.connect("clicked", lambda _b, peer=p: self._on_disconnect(peer))
                btns.append(b_disc)
            if self._on_ban:
                b_ban = Gtk.Button(label="🚫")
                b_ban.add_css_class("mini-btn")
                b_ban.set_tooltip_text(f"Ban {p.get('addr', '')} for 24h")
                b_ban.connect("clicked", lambda _b, peer=p: self._on_ban(peer))
                btns.append(b_ban)
            return btns

        self.table.render_rows(
            peers,
            _build,
            empty_text="No connected peers reported.",
            extra_buttons_builder=_extra_btns,
        )
