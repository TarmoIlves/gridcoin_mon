"""Center tabbed tables for GTK 4: Recent Blocks, Transactions, and Peers."""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Pango

from core import gridcoin_rpc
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

    def render_rows(self, items, row_builder, empty_text="No items available."):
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

            btn_i = Gtk.Button(label="ℹ")
            btn_i.add_css_class("mini-btn")
            btn_i.set_tooltip_text("Inspect full details & raw JSON")
            btn_i.connect("clicked", lambda _b, it=item: self._on_inspect(it) if self._on_inspect else None)
            self._btn_group.add_widget(btn_i)
            row.append(btn_i)
            self.rows_box.append(row)


class BlocksPanel(_StickyTablePanel):
    """Tab 1: Recent Blocks (automatically adds mandatory ORG column on testnet)."""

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
        ("HEIGHT", 1.0, 90, False),
        ("AGE", 0.0, 84, False),
        ("TYPE", 0.0, 90, False),
        ("TXS", 1.0, 42, False),
        ("DIFFICULTY", 1.0, 92, False),
        ("MINT (tGRC)", 1.0, 96, False),
        ("ORG", 0.0, 170, False),
        ("CPID / MAG", 0.0, 130, False),
        ("BLOCK HASH", 0.0, 160, True),
    ]

    def __init__(self, on_inspect=None):
        super().__init__(columns=self._MAINNET_COLS, on_inspect=on_inspect)

    def update(self, blocks, is_testnet=False):
        self._set_columns(self._TESTNET_COLS if is_testnet else self._MAINNET_COLS)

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
                cver = b.get("client_version") or ""
                org_tip = f"org={org}" + (f" ({cver})" if cver else "") if org != "-" else "No org tag set on staker"
                cells.append((org, ("accent", "mono") if org != "-" else "muted", org_tip))
            cells.extend([
                (cpid_txt, "mono", f"CPID: {cpid} | Mag: {mag:.2f}"),
                (b.get("hash_short") or "-", ("muted", "mono"), b.get("hash") or ""),
            ])
            return cells

        self.render_rows(blocks, _build, empty_text="Waiting for block data from gridcoinresearchd...")


class TransactionsPanel(_StickyTablePanel):
    """Tab 2: Recent Wallet Transactions."""

    def __init__(self, on_inspect=None):
        super().__init__(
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

    def update(self, txs):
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

        self.render_rows(txs, _build, empty_text="No recent wallet transactions found.")


class PeersPanel(_StickyTablePanel):
    """Tab 3: Connected Network Peers."""

    def __init__(self, on_inspect=None):
        super().__init__(
            columns=[
                ("ADDRESS", 0.0, 185, False),
                ("DIR", 0.0, 44, False),
                ("CLIENT / SUBVERSION", 0.0, 180, True),
                ("PING", 1.0, 74, False),
                ("SYNCED", 1.0, 88, False),
                ("TRAFFIC (TX / RX)", 1.0, 148, False),
                ("CONNECTED", 1.0, 86, False),
            ],
            on_inspect=on_inspect,
        )

    def update(self, peers):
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

        self.render_rows(peers, _build, empty_text="No connected peers reported.")
