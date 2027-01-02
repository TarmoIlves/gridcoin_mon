"""GTK 4 Network Client Version Adoption, Consensus & Orphan Monitor Dialog."""

import json
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from core import network_health
from gui.gtk_theme import clear_box, scale_dialog_size, style_dialog_window


def _lbl(text, xalign=0.0, css=None, ellipsize=False, hexpand=False, min_width=-1, selectable=False, wrap=False, tooltip=None):
    l = Gtk.Label(label=str(text), xalign=xalign, hexpand=hexpand, selectable=selectable, wrap=wrap)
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


class NetworkHealthDialog(Gtk.Window):
    """Client adoption (`versionreport`), Block v15/v16 signaling, Peer Consensus, Checkpoint & Orphans."""

    def __init__(self, parent, node_cfg, is_testnet=False, on_open_block=None):
        w, h = scale_dialog_size(parent, 1040, 690)
        net_tag = " [TESTNET]" if is_testnet else ""
        super().__init__(
            title=f"Network Health, Client Adoption & Consensus{net_tag}",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)

        self._node_cfg = dict(node_cfg or {})
        self._is_testnet = bool(is_testnet)
        self._unit = "tGRC" if self._is_testnet else "GRC"
        self._on_open_block = on_open_block
        self._window = 100
        self._seq = 0
        self._suppress_win = False
        self._raw_json = ""

        kc = Gtk.EventControllerKey()
        kc.connect("key-pressed", lambda _c, kv, _kc, _st: (self.close(), True)[1] if kv == Gdk.KEY_Escape else False)
        self.add_controller(kc)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(14)
        self.set_child(root)

        # ---- Top Controls ----
        top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        top_bar.append(_lbl("Version Window:", css="muted"))
        grp = None
        for win in network_health.BLOCK_WINDOW_CHOICES:
            tb = Gtk.ToggleButton(label=f"{win} blks")
            tb.set_valign(Gtk.Align.CENTER)
            tb.set_active(win == self._window)
            if grp is None:
                grp = tb
            else:
                tb.set_group(grp)
            tb.connect("toggled", self._on_window_toggled, win)
            top_bar.append(tb)

        self.lbl_status = _lbl("Querying versionreport, peers, checkpoint & recent blocks...", css="accent", ellipsize=True, hexpand=True)
        self.lbl_status.set_valign(Gtk.Align.CENTER)
        self.btn_refresh = Gtk.Button(label="↻ Refresh")
        self.btn_refresh.set_valign(Gtk.Align.CENTER)
        self.btn_refresh.connect("clicked", lambda *_: self._load_async())
        top_bar.append(self.lbl_status)
        top_bar.append(self.btn_refresh)
        root.append(top_bar)

        # ---- KPI Strip ----
        self.kpi_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        root.append(self.kpi_row)

        # ---- Notebook ----
        self.nb = Gtk.Notebook(vexpand=True)
        root.append(self.nb)

        # Tab 1: Adoption & Hard-Fork Readiness
        sc_ad = Gtk.ScrolledWindow(vexpand=True)
        self.ad_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(self.ad_box, f"set_margin_{m}")(10)
        sc_ad.set_child(self.ad_box)
        self.nb.append_page(sc_ad, Gtk.Label(label="📊 Adoption & Readiness"))

        # Tab 2: Consensus, Checkpoint & Orphans
        sc_con = Gtk.ScrolledWindow(vexpand=True)
        self.con_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(self.con_box, f"set_margin_{m}")(10)
        sc_con.set_child(self.con_box)
        self.lbl_con_tab = Gtk.Label(label="🛡 Consensus & Orphans")
        self.nb.append_page(sc_con, self.lbl_con_tab)

        # Tab 3: Raw JSON
        sc_raw = Gtk.ScrolledWindow(vexpand=True)
        self.tv_raw = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.tv_raw.add_css_class("log-view")
        sc_raw.set_child(self.tv_raw)
        self.nb.append_page(sc_raw, Gtk.Label(label="Raw JSON"))

        # ---- Bottom Bar ----
        bot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_copy = Gtk.Button(label="📋 Copy JSON")
        btn_copy.connect("clicked", lambda *_: _copy_clipboard(self._raw_json))
        btn_close = Gtk.Button(label="Close")
        btn_close.add_css_class("suggested-action")
        btn_close.connect("clicked", lambda *_: self.close())
        bot.append(btn_copy)
        bot.append(Gtk.Box(hexpand=True))
        bot.append(btn_close)
        root.append(bot)

        self._load_async()

    def _on_window_toggled(self, btn, win):
        if self._suppress_win or not btn.get_active() or win == self._window:
            return
        self._window = win
        self._load_async()

    def _set_status(self, text, css="muted"):
        for c in ("muted", "accent", "status-ok", "status-warn", "status-err"):
            self.lbl_status.remove_css_class(c)
        if css:
            self.lbl_status.add_css_class(css)
        self.lbl_status.set_text(str(text))
        self.lbl_status.set_tooltip_text(str(text))

    def _load_async(self):
        self._seq += 1
        seq = self._seq
        self.btn_refresh.set_sensitive(False)
        self._set_status(f"Querying versionreport ({self._window} blks), peers, checkpoint & headers...", "accent")

        def _worker():
            data, err = network_health.fetch_network_health(self._node_cfg, window=self._window, timeout=18.0)
            GLib.idle_add(self._on_loaded, seq, data, err)

        threading.Thread(target=_worker, name="gridcoin-net-health", daemon=True).start()

    def _on_loaded(self, seq, data, err):
        if seq != self._seq:
            return False
        self.btn_refresh.set_sensitive(True)
        if err or not data:
            self._set_status(f"Failed: {err or 'No data'}", "status-err")
            clear_box(self.kpi_row)
            clear_box(self.ad_box)
            self.ad_box.append(_lbl(err or "Could not query network health.", css="status-err", wrap=True))
            return False

        sev_css = {"ok": "status-ok", "warn": "status-warn", "err": "status-err"}.get(data["overall_severity"], "muted")
        self._set_status(
            f"{data['overall_status']}  •  Tip #{data['tip_height']:,}  •  versionreport: {data['staker_sample_size']:,} blks  •  Local: {data['local_version']}",
            sev_css,
        )
        self._raw_json = json.dumps(data.get("raw") or {}, indent=2, default=str)
        self.tv_raw.get_buffer().set_text(self._raw_json)
        self._render_kpis(data)
        self._render_adoption(data)
        self._render_consensus(data)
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
        r_css = "status-ok" if d["readiness_state"] in ("consensus", "ready") else ("status-warn" if d["readiness_state"] in ("rolling", "early") else "muted")
        avg_s = f"{d['avg_block_sec']:.1f}s/blk" if d.get("avg_block_sec") is not None else "N/A"
        bv_pri = (
            f"Block v{d['highest_block_version']} • {d['highest_block_version_pct']:.1f}%"
            if d.get("highest_block_version")
            else "No block data"
        )
        self.kpi_row.append(
            self._kpi_card("BLOCK VERSION", bv_pri, f"{avg_s} • {d['research_pct']:.0f}% research", primary_css=r_css)
        )

        top_st = d["staker_versions"][0] if d["staker_versions"] else None
        st_pri = f"{top_st['label']} ({top_st['pct']:.1f}%)" if top_st else "N/A"
        st_sec = f"{len(d['staker_versions'])} vers • {d['staker_sample_size']:,} blks"
        self.kpi_row.append(self._kpi_card("TOP STAKER CLIENT", st_pri, st_sec, primary_css="accent"))

        p_pri = f"{d['peers_total']} ({d['peers_outbound']} out / {d['peers_inbound']} in)"
        p_sec = f"OK: {d['peers_synced']} • Ahead: {d['peers_ahead']} • Syncing: {d['peers_behind']}"
        self.kpi_row.append(self._kpi_card("CONNECTED PEERS", p_pri, p_sec, primary_css="status-ok" if d["peers_total"] > 0 else "status-err"))

        c_css = {"ok": "status-ok", "warn": "status-warn", "err": "status-err"}.get(d["consensus_severity"], "muted")
        o_cnt = d["wallet_orphan_count"]
        tot_st = o_cnt + d["wallet_confirmed_stakes"]
        o_sec = (
            f"Wallet orphans: {o_cnt}/{tot_st} ({d['wallet_orphan_rate_pct']:.1f}%)"
            if tot_st > 0
            else "No stakes in last 100 txs"
        )
        self.kpi_row.append(self._kpi_card("CONSENSUS & ORPHANS", d["consensus_health"], o_sec, primary_css=c_css))

    def _add_bar_section(self, title, rows, subtitle=""):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.add_css_class("card-box")
        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        hdr.append(_lbl(title, css="section-title", hexpand=True))
        if subtitle:
            hdr.append(_lbl(subtitle, css="muted"))
        card.append(hdr)

        if not rows:
            card.append(_lbl("No data returned by daemon.", css="muted"))
            self.ad_box.append(card)
            return

        sg_lbl = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        sg_val = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
        for r in rows[:14]:
            line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            line.add_css_class("table-row")
            tag = f"★ {r['label']}" if r.get("is_local") else str(r["label"])
            l_name = _lbl(tag, css=("accent", "mono") if r.get("is_local") else "mono", min_width=170)
            sg_lbl.add_widget(l_name)

            pb = Gtk.ProgressBar(hexpand=True)
            pb.set_valign(Gtk.Align.CENTER)
            pb.set_fraction(max(0.0, min(1.0, float(r["pct"]) / 100.0)))

            val_s = f"{r['pct']:5.1f}%  ({r['count']:,})"
            l_val = _lbl(val_s, xalign=1.0, css="mono", min_width=125)
            sg_val.add_widget(l_val)

            line.append(l_name)
            line.append(pb)
            line.append(l_val)
            card.append(line)

        self.ad_box.append(card)

    def _render_adoption(self, d):
        clear_box(self.ad_box)
        if d.get("warnings"):
            warn_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            warn_card.add_css_class("card-box")
            warn_card.append(_lbl("⚠ DAEMON WARNING (GetWarnings)", css="status-err"))
            warn_card.append(_lbl(d["warnings"], css="status-warn", wrap=True, selectable=True))
            self.ad_box.append(warn_card)

        self._add_bar_section(
            "BLOCK VERSION SIGNALING (HARD-FORK READINESS)",
            d.get("block_versions") or [],
            subtitle=f"Last {d['blocks_scanned']} block headers  •  {d['superblocks_in_window']} superblock(s)",
        )
        src_note = (
            f"Daemon `versionreport {d['window_requested']}` ({d['staker_sample_size']:,} blocks)  •  ★ = local"
            if d["staker_source"] == "versionreport"
            else f"Scanned {d['staker_sample_size']:,} block claims  •  ★ = local"
        )
        self._add_bar_section(
            "STAKER CLIENT VERSIONS (NETWORK ADOPTION)",
            d.get("staker_versions") or [],
            subtitle=src_note,
        )
        self._add_bar_section(
            "CONNECTED PEER VERSIONS (getpeerinfo subver)",
            d.get("peer_versions") or [],
            subtitle=f"OK: {d['peers_synced']}  •  Ahead: {d['peers_ahead']}  •  Syncing: {d['peers_behind']}",
        )
        if d.get("peer_protocols"):
            self._add_bar_section(
                "CONNECTED PEER PROTOCOL VERSIONS",
                d.get("peer_protocols") or [],
                subtitle="P2P protocol version number",
            )

    def _render_consensus(self, d):
        clear_box(self.con_box)
        o_cnt = d["wallet_orphan_count"]
        self.lbl_con_tab.set_text(
            f"🛡 Consensus & Orphans ({d['peers_ahead']} ahead / {o_cnt} orph)"
            if (d["peers_ahead"] or o_cnt)
            else "🛡 Consensus & Orphans"
        )

        # Card 1: Hardened Sync Checkpoint (`getcheckpoint`)
        cp = d.get("checkpoint") or {}
        c1 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        c1.add_css_class("card-box")
        hdr1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        hdr1.append(_lbl("HARDENED SYNC CHECKPOINT (getcheckpoint)", css="section-title", hexpand=True))
        if cp.get("available") and cp.get("hash"):
            if self._on_open_block:
                b_in = Gtk.Button(label="🧱 Inspect Checkpoint")
                b_in.add_css_class("mini-btn")
                b_in.connect("clicked", lambda _b, h=cp["hash"]: self._on_open_block(h))
                hdr1.append(b_in)
            b_cp = Gtk.Button(label="📋 Copy Hash")
            b_cp.add_css_class("mini-btn")
            b_cp.connect("clicked", lambda _b, h=cp["hash"]: _copy_clipboard(h))
            hdr1.append(b_cp)
        c1.append(hdr1)

        if not cp.get("available"):
            c1.append(_lbl("Checkpoint data not returned by daemon.", css="muted"))
        else:
            g1 = Gtk.Grid(column_spacing=20, row_spacing=4)
            above_s = f"+{cp['blocks_above']:,} blocks above checkpoint" if cp.get("blocks_above") is not None else "-"
            for idx, (k, v, css) in enumerate((
                ("Checkpoint Height", f"#{cp['height']:,}  ({above_s})", "status-ok"),
                ("Checkpoint Timestamp", cp.get("timestamp") or "-", "mono"),
                ("Checkpoint Hash", cp.get("hash") or "-", "mono"),
            )):
                g1.attach(_lbl(f"{k}:", css="muted"), 0, idx, 1, 1)
                g1.attach(_lbl(v, css=(css, "mono") if css != "mono" else "mono", selectable=True, hexpand=True, ellipsize=True, tooltip=v), 1, idx, 1, 1)
            c1.append(g1)
        self.con_box.append(c1)

        # Card 2: Peer Height Consensus (`getpeerinfo`)
        c2 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        c2.add_css_class("card-box")
        c2.append(
            _lbl(
                f"PEER HEIGHT CONSENSUS (Tip #{d['tip_height']:,} — {d['peers_synced']} OK, {d['peers_ahead']} ahead, {d['peers_behind']} syncing)",
                css="section-title",
            )
        )
        pcons = d.get("peer_consensus") or []
        if not pcons:
            c2.append(_lbl("No connected peers.", css="muted"))
        else:
            cols = [
                ("PEER ADDRESS", 0.0, 195, True),
                ("DIR", 0.0, 42, False),
                ("CLIENT", 0.0, 110, False),
                ("HEIGHT", 1.0, 96, False),
                ("Δ TIP", 1.0, 76, False),
                ("PING", 1.0, 70, False),
                ("BAN", 1.0, 48, False),
                ("STATUS", 0.0, 78, False),
            ]
            sgs = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in cols]
            hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            hdr.add_css_class("table-header-row")
            for idx, (t, xa, mw, hx) in enumerate(cols):
                l = _lbl(t, xalign=xa, css="muted", hexpand=hx, min_width=mw)
                sgs[idx].add_widget(l)
                hdr.append(l)
            c2.append(hdr)
            for r_i, p in enumerate(pcons[:40]):
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                row.add_css_class("table-row")
                if r_i % 2 == 1:
                    row.add_css_class("table-row-alt")
                p_css = {"ok": "status-ok", "warn": "status-warn", "err": "status-err"}.get(p["severity"], "muted")
                dh = p.get("delta_blocks")
                dh_s = f"{dh:+,}" if dh is not None else "-"
                ping_s = f"{int(p['ping_ms'])}ms" if p.get("ping_ms") is not None else "-"
                cells = [
                    (p["addr"], "mono"),
                    (p["direction"], "muted"),
                    (p["version"], "mono"),
                    (f"#{p['height']:,}" if p["height"] > 0 else "-", "mono"),
                    (dh_s, (p_css, "mono")),
                    (ping_s, "mono"),
                    (str(p["banscore"]), ("status-warn" if p["banscore"] > 0 else "muted", "mono")),
                    (p["status"], (p_css, "mono")),
                ]
                for idx, (txt, css) in enumerate(cells):
                    _t, xa, mw, hx = cols[idx]
                    l = _lbl(txt, xalign=xa, css=css, ellipsize=hx, hexpand=hx, min_width=mw)
                    sgs[idx].add_widget(l)
                    row.append(l)
                c2.append(row)
        self.con_box.append(c2)

        # Card 3: Local Wallet Orphan / Conflicted Stakes (`listtransactions`)
        c3 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        c3.add_css_class("card-box")
        tot_st = o_cnt + d["wallet_confirmed_stakes"]
        c3.append(
            _lbl(
                f"WALLET ORPHAN STAKES (Last 100 wallet txs — {o_cnt} orphan / {tot_st} stakes, {d['wallet_orphan_rate_pct']:.1f}%)",
                css="section-title",
            )
        )
        c3.append(
            _lbl(
                "Note: Gridcoin daemons do not expose Bitcoin Core's global `getchaintips` RPC; "
                "this panel tracks your own wallet's orphaned/conflicted PoS stakes alongside peer height consensus above.",
                css="muted",
                wrap=True,
            )
        )
        orphs = d.get("wallet_orphan_stakes") or []
        if not orphs:
            c3.append(_lbl("No orphaned stakes detected in your last 100 wallet transactions.", css="status-ok"))
        else:
            for r_i, o in enumerate(orphs[:15]):
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                row.add_css_class("table-row")
                if r_i % 2 == 1:
                    row.add_css_class("table-row-alt")
                row.append(_lbl(o["time_str"], css="mono", min_width=165))
                row.append(_lbl(o["category"], css=("status-warn", "mono"), min_width=85))
                row.append(_lbl(f"{o['amount']:,.4f} {self._unit}", xalign=1.0, css="mono", min_width=120))
                row.append(_lbl(f"conf {o['confirmations']}", css=("status-err", "mono"), min_width=70))
                row.append(_lbl(o["txid_short"], css="muted", hexpand=True, ellipsize=True, tooltip=o["txid"]))
                c3.append(row)
        self.con_box.append(c3)
