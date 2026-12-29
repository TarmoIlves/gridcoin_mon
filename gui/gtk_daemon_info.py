"""Backend Daemon Info & Release Update Inspector Dialog for GTK 4."""

import threading
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk

from core import daemon_update, gridcoin_rpc
from core.version import open_url
from gui.gtk_theme import clear_box, scale_dialog_size, style_dialog_window


def _fmt_bytes(n):
    val = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return "0 B"


class DaemonInfoDialog(Gtk.Window):
    """Displays live gridcoinresearchd version, uptime, sync, transport, wallet & update status."""

    def __init__(self, parent, node_cfg, release_info=None, on_release_checked=None):
        w, h = scale_dialog_size(parent, 740, 560)
        node_name = (node_cfg or {}).get("name") or (node_cfg or {}).get("host") or "Node"
        super().__init__(
            title=f"Daemon Info — {node_name}",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        self._node_cfg = dict(node_cfg or {})
        self._release_info = dict(release_info) if isinstance(release_info, dict) else None
        self._on_release_checked = on_release_checked
        self._release_url = daemon_update.GRIDCOIN_RELEASES_URL

        kc = Gtk.EventControllerKey()
        kc.connect("key-pressed", lambda _c, kv, _kc, _st: (self.close(), True)[1] if kv == Gdk.KEY_Escape else False)
        self.add_controller(kc)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(16)
        self.set_child(root)

        self.lbl_status = Gtk.Label(label="Loading daemon diagnostics...", xalign=0, wrap=True)
        self.lbl_status.add_css_class("muted")
        root.append(self.lbl_status)

        sc = Gtk.ScrolledWindow(vexpand=True)
        self.content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        sc.set_child(self.content_box)
        root.append(sc)

        btn_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_check = Gtk.Button(label="↻ Check Daemon Updates")
        self.btn_check.connect("clicked", lambda *_: self._load_async(force_update_check=True))
        self.btn_open_rel = Gtk.Button(label="🌐 Open Release Page", visible=False)
        self.btn_open_rel.add_css_class("suggested-action")
        self.btn_open_rel.connect("clicked", lambda *_: open_url(self._release_url))
        spacer = Gtk.Box(hexpand=True)
        btn_close = Gtk.Button(label="Close")
        btn_close.connect("clicked", lambda *_: self.close())
        for widget in (self.btn_check, self.btn_open_rel, spacer, btn_close):
            btn_bar.append(widget)
        root.append(btn_bar)

        self._load_async(force_update_check=False)

    def _load_async(self, force_update_check=False):
        self.btn_check.set_sensitive(False)
        self.lbl_status.set_text("Fetching daemon diagnostics & release status...")

        def _worker():
            err = ""
            info = {}
            try:
                info = gridcoin_rpc.get_daemon_info(self._node_cfg, timeout=8.0)
            except Exception as exc:
                err = str(exc)

            rel = self._release_info
            if force_update_check or not rel or not rel.get("ok"):
                rel = daemon_update.fetch_latest_gridcoin_release(force=force_update_check, timeout=6.0)
            GLib.idle_add(self._on_loaded, info, rel, err)

        threading.Thread(target=_worker, name="gridcoin-daemon-info", daemon=True).start()

    def _add_section(self, title, rows):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        card.add_css_class("card-box")
        lbl_h = Gtk.Label(label=title, xalign=0)
        lbl_h.add_css_class("section-title")
        card.append(lbl_h)

        grid = Gtk.Grid(column_spacing=16, row_spacing=4)
        for r_i, (k, v, cls) in enumerate(rows):
            lk = Gtk.Label(label=f"{k}:", xalign=0)
            lk.add_css_class("muted")
            lv = Gtk.Label(label=str(v), xalign=0, hexpand=True, selectable=True, wrap=True)
            if cls:
                lv.add_css_class(cls)
            grid.attach(lk, 0, r_i, 1, 1)
            grid.attach(lv, 1, r_i, 1, 1)
        card.append(grid)
        self.content_box.append(card)

    def _on_loaded(self, info, rel, err):
        self.btn_check.set_sensitive(True)
        clear_box(self.content_box)
        if rel and rel.get("ok"):
            self._release_info = dict(rel)
            if self._on_release_checked:
                self._on_release_checked(rel)

        if err or not info:
            self.lbl_status.set_text(f"Error loading daemon info: {err or 'No response'}")
            return False

        cmp_res = daemon_update.compare_daemon_to_release(info, rel)
        self._release_url = cmp_res.get("release_url") or daemon_update.GRIDCOIN_RELEASES_URL
        self.btn_open_rel.set_visible(bool(cmp_res.get("update_available")))

        st = cmp_res.get("status")
        st_cls = {
            "mandatory_update": "status-err",
            "leisure_update": "status-warn",
            "up_to_date": "status-ok",
            "dev_build": "accent",
        }.get(st, "muted")

        self.lbl_status.set_text(cmp_res.get("summary_line") or "")
        for c in ("status-ok", "status-warn", "status-err", "accent", "muted"):
            self.lbl_status.remove_css_class(c)
        self.lbl_status.add_css_class(st_cls)

        if info.get("is_testnet"):
            self.set_title(f"Daemon Info — {info.get('node_name', 'Node')} [TESTNET]")

        daemon_rows = [
            ("Client / Version", info.get("subversion") or "gridcoinresearchd", "accent"),
            ("Protocol / Clock Offset", f"protocol {info.get('protocolversion', '-')}  •  timeoffset {int(info.get('timeoffset') or 0):+d}s", ""),
        ]
        clk = info.get("clock_stats")
        if isinstance(clk, dict):
            q_lbl = "Active (Network Quorum)" if clk.get("time_quorum") else "Local Clock Fallback (No Peer Quorum)"
            q_cls = "status-ok" if clk.get("time_quorum") else "status-warn"
            daemon_rows.append((
                "Clock Quorum",
                f"{q_lbl}  •  median {int(clk.get('peer_median') or 0):+d}s  •  "
                f"lead>16s: {int(clk.get('lead_over_16') or 0)} / {int(clk.get('blocks_seen') or 0):,} blocks",
                q_cls,
            ))
        daemon_rows.extend([
            ("Release Status", cmp_res.get("summary_line", "-"), st_cls),
            ("Latest Official Release", f"{cmp_res.get('release_name') or '-'}", ""),
            ("Daemon Warnings", info.get("warnings") or "None", "status-warn" if info.get("warnings") else "muted"),
        ])
        self._add_section("DAEMON & VERSION", daemon_rows)

        chain_cls = "status-warn" if info.get("is_testnet") else "status-ok"
        chain_lbl = f"{info.get('chain', 'main').upper()} (TESTNET)" if info.get("is_testnet") else str(info.get("chain", "main")).title()
        self._add_section("BLOCKCHAIN & NETWORK", [
            ("Chain", chain_lbl, chain_cls),
            ("Blocks / Headers", f"{info.get('blocks', 0):,} / {info.get('headers', 0):,}  ({info.get('sync_pct', 0.0):.2f}%)", ""),
            ("Superblock", f"#{info.get('superblock_height', 0):,}  (age: {info.get('superblock_age_str', 'N/A')})", ""),
            ("Peers (In / Out)", f"{info.get('connections', 0)} total  ({info.get('inbound_peers', 0)} in / {info.get('outbound_peers', 0)} out)", ""),
            ("Network Traffic", f"Recv {_fmt_bytes(info.get('bytes_recv', 0))}  /  Sent {_fmt_bytes(info.get('bytes_sent', 0))}", ""),
            ("Local Services", info.get("localservices") or "-", "muted"),
        ])

        self._add_section("CONNECTION & WALLET", [
            ("Transport", info.get("transport") or "-", "accent"),
            ("Auth Source", info.get("auth_source") or "-", ""),
            ("Wallet Version", str(info.get("walletversion") or "-"), ""),
            ("Transactions / Keypool", f"{info.get('txcount', 0):,} txs  •  keypool {info.get('keypoolsize', 0):,}", ""),
            ("Pay Tx Fee", f"{float(info.get('paytxfee') or 0.0):.8f} GRC/kB", ""),
        ])
        return False
