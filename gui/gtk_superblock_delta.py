"""GTK 4 Superblock Delta Pane ("What Changed Since Yesterday?").

Embedded as a lazy-loaded tab inside `SuperblockAnalysisDialog`, keeping
`gui/gtk_block_explorer.py` lean while offering rich interactive project & CPID
cross-links and sortable competition shifts.
"""

import threading

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk, Pango

from core import superblock_delta
from gui.gtk_theme import clear_box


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


def _fmt_signed_num(val, is_float=False, suffix=""):
    if val is None:
        return "-", "muted"
    if is_float:
        if val > 0.005:
            return f"+{val:,.2f}{suffix}", "status-ok"
        if val < -0.005:
            return f"{val:,.2f}{suffix}", "status-err"
        return f"0.00{suffix}", "muted"
    iv = int(val)
    if iv > 0:
        return f"+{iv:,}{suffix}", "status-ok"
    if iv < 0:
        return f"{iv:,}{suffix}", "status-err"
    return f"0{suffix}", "muted"


def _fmt_comp_pct(pct):
    """Format `RAC / 1 Mag` competition delta % (negative = easier to earn = green)."""
    if pct is None:
        return "-", "muted"
    if pct < -0.05:
        return f"{pct:+.1f}% (easier)", "status-ok"
    if pct > 5.0:
        return f"{pct:+.1f}% (harder)", "status-err"
    if pct > 0.05:
        return f"{pct:+.1f}% (harder)", "status-warn"
    return "0.0%", "muted"


class SuperblockDeltaPane(Gtk.Box):
    """Interactive Superblock Delta view comparing the latest two superblocks."""

    def __init__(
        self,
        node_cfg,
        cpid="",
        is_testnet=False,
        on_open_project=None,
        on_open_cpid=None,
        on_inspect_height=None,
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8, vexpand=True)
        for m in ("top", "bottom", "start", "end"):
            getattr(self, f"set_margin_{m}")(8)

        self._node_cfg = dict(node_cfg or {})
        self._cpid = str(cpid or "")
        self._is_testnet = bool(is_testnet)
        self._unit = "tGRC" if self._is_testnet else "GRC"
        self._on_open_project = on_open_project
        self._on_open_cpid = on_open_cpid
        self._on_inspect_height = on_inspect_height
        self._data = None
        self._seq = 0
        self._sort_key = "comp_abs"

        # ---- Top Controls Bar ----
        ctrl = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.lbl_status = _lbl(
            "Select Δ Daily Delta to compare the latest two superblock contracts.",
            css="muted",
            ellipsize=True,
            hexpand=True,
        )
        self.lbl_status.set_valign(Gtk.Align.CENTER)

        lbl_sort = _lbl("Sort:", css="muted")
        lbl_sort.set_valign(Gtk.Align.CENTER)
        self.dd_sort = Gtk.DropDown.new_from_strings([lbl for _k, lbl in superblock_delta.DELTA_SORT_KEYS])
        self.dd_sort.set_valign(Gtk.Align.CENTER)
        self.dd_sort.connect("notify::selected", self._on_sort_changed)

        self.btn_refresh = Gtk.Button(label="↻ Reload")
        self.btn_refresh.set_valign(Gtk.Align.CENTER)
        self.btn_refresh.connect("clicked", lambda *_: self.ensure_loaded(force=True))

        for w in (self.lbl_status, lbl_sort, self.dd_sort, self.btn_refresh):
            ctrl.append(w)
        self.append(ctrl)

        # ---- Scrollable Body ----
        sc = Gtk.ScrolledWindow(vexpand=True)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        sc.set_child(self.body)
        self.append(sc)

    def ensure_loaded(self, force=False):
        if not force and self._data is not None:
            return
        self._seq += 1
        seq = self._seq
        self.btn_refresh.set_sensitive(False)
        self._set_status("Loading latest two superblock contracts (`superblocks 2 true`)...", "accent")

        def _worker():
            data, err = superblock_delta.fetch_superblock_delta(
                self._node_cfg, cpid=self._cpid, lookback=2, timeout=18.0
            )
            GLib.idle_add(self._on_loaded, seq, data, err)

        threading.Thread(target=_worker, name="gridcoin-sb-delta", daemon=True).start()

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
        self.btn_refresh.set_sensitive(True)
        if err or not data:
            self._set_status(f"Delta unavailable: {err or 'No data'}", "status-err")
            clear_box(self.body)
            self.body.append(_lbl(err or "Could not load two superblock contracts.", css="status-err", wrap=True))
            return False
        self._data = data
        lat = data["latest"]
        prv = data["prev"]
        iv = f"{data['interval_hours']:.1f}h" if data.get("interval_hours") is not None else "-"
        blks = f"{data['interval_blocks']:,} blks" if data.get("interval_blocks") is not None else ""
        self._set_status(
            f"Comparing SB #{prv['height']:,} → #{lat['height']:,}  •  {iv} ({blks})  •  {len(data['project_deltas'])} projects",
            "status-ok",
        )
        self._render()
        return False

    def _on_sort_changed(self, *_):
        idx = int(self.dd_sort.get_selected())
        if 0 <= idx < len(superblock_delta.DELTA_SORT_KEYS):
            self._sort_key = superblock_delta.DELTA_SORT_KEYS[idx][0]
            if self._data:
                self._render()

    def _kpi_card(self, title, primary, secondary, primary_css="accent"):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True)
        card.add_css_class("card-box")
        card.append(_lbl(title, css="section-title"))
        card.append(_lbl(primary, css=(primary_css, "mono"), selectable=True, ellipsize=True, tooltip=primary))
        card.append(_lbl(secondary, css="muted", ellipsize=True, tooltip=secondary))
        return card

    def _render(self):
        clear_box(self.body)
        d = self._data
        if not d:
            return

        lat = d["latest"]
        prv = d["prev"]
        user = d["user"]
        unit = self._unit

        # ---- 1. Top KPI Strip ----
        kpi_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

        if user.get("mag_now") is not None and user.get("mag_prev") is not None:
            dm_txt, dm_css = _fmt_signed_num(user.get("mag_delta"), True, " Mag")
            gd_s = f"{user['grc_day_delta']:+.2f} {unit}/day" if user.get("grc_day_delta") is not None else "-"
            kpi_row.append(
                self._kpi_card(
                    "YOUR MAGNITUDE Δ",
                    f"{dm_txt}  ({gd_s})",
                    f"{user['mag_prev']:.2f} → {user['mag_now']:.2f} Mag",
                    primary_css=dm_css,
                )
            )
        else:
            kpi_row.append(
                self._kpi_card(
                    "PROJECT MAG POOL",
                    f"{lat['project_mag_pool']:,.0f} Mag / proj",
                    f"Pool shift: {d['pool_delta_pct']:+.2f}%  ({prv['active_projects']} → {lat['active_projects']} active)",
                    primary_css="accent",
                )
            )

        dp_txt, dp_css = _fmt_signed_num(d.get("active_projects_delta"), False)
        kpi_row.append(
            self._kpi_card(
                "ACTIVE PROJECTS",
                f"{prv['active_projects']} → {lat['active_projects']}  ({dp_txt})",
                f"Pool / proj: {lat['project_mag_pool']:,.0f} Mag ({d['pool_delta_pct']:+.1f}%)",
                primary_css="status-warn" if d.get("status_changes") else dp_css,
            )
        )

        db_txt, db_css = _fmt_signed_num(d.get("beacons_delta"), False)
        dc_txt, _dc_css = _fmt_signed_num(d.get("cpids_delta"), False)
        kpi_row.append(
            self._kpi_card(
                "BEACONS & CPIDS Δ",
                f"Beacons {db_txt}  •  CPIDs {dc_txt}",
                f"{lat['active_beacons']:,} active beacons  •  {lat['total_cpids']:,} CPIDs",
                primary_css=db_css,
            )
        )

        big = d.get("biggest_shift")
        if big:
            b_txt, b_css = _fmt_comp_pct(big["pct_rac_per_1_mag"])
            kpi_row.append(
                self._kpi_card(
                    "BIGGEST COMPETITION SHIFT",
                    f"{big['display_name']}: {b_txt}",
                    f"RAC/1Mag: {big['rac_per_1_mag_prev']:,.0f} → {big['rac_per_1_mag_now']:,.0f}",
                    primary_css=b_css,
                )
            )
        else:
            kpi_row.append(
                self._kpi_card(
                    "BIGGEST COMPETITION SHIFT",
                    "No contract shift data",
                    f"SB #{prv['height']:,} → #{lat['height']:,}",
                    primary_css="muted",
                )
            )

        self.body.append(kpi_row)

        # ---- 2. Whitelist <-> Greylist & Project Status Transitions ----
        c_st = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        c_st.add_css_class("card-box")
        st_changes = d.get("status_changes") or []
        c_st.append(_lbl(f"WHITELIST ↔ GREYLIST & STATUS TRANSITIONS ({len(st_changes)})", css="section-title"))
        if not st_changes:
            c_st.append(
                _lbl(
                    f"No whitelist/greylist transitions between SB #{prv['height']:,} and SB #{lat['height']:,}.",
                    css="status-ok",
                )
            )
        else:
            for sc in st_changes:
                r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                r.add_css_class("table-row")
                sev_css = {"ok": "status-ok", "warn": "status-warn", "err": "status-err"}.get(sc["severity"], "muted")
                if self._on_open_project:
                    btn_p = Gtk.Button(label=sc["display_name"])
                    btn_p.add_css_class("mini-btn")
                    btn_p.connect("clicked", lambda _b, nm=sc["name"]: self._on_open_project(nm))
                    r.append(btn_p)
                else:
                    r.append(_lbl(sc["display_name"], css=("accent", "mono"), min_width=180))
                r.append(_lbl(sc["label"], css=(sev_css, "mono"), min_width=180))
                if sc.get("detail"):
                    r.append(_lbl(sc["detail"], css="muted", hexpand=True, ellipsize=True, tooltip=sc["detail"]))
                c_st.append(r)
        self.body.append(c_st)

        # ---- 3. Your CPID Daily Breakdown ("Why Did My Magnitude Change?") ----
        c_u = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        c_u.add_css_class("card-box")
        c_u.append(_lbl("WHY DID MY MAGNITUDE CHANGE? (CPID DAILY IMPACT)", css="section-title"))
        c_u.append(_lbl(user.get("explanation") or "-", css="mono", wrap=True, selectable=True))

        u_projs = user.get("projects") or []
        if u_projs:
            u_cols = [
                ("PROJECT", 0.0, 175, True),
                ("YOUR RAC", 1.0, 95, False),
                ("YOUR MAG", 1.0, 82, False),
                (f"{unit}/DAY", 1.0, 85, False),
                ("RAC/1MAG Δ%", 1.0, 130, False),
                ("EST. COMP ΔMAG", 1.0, 115, False),
            ]
            u_sgs = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in u_cols]
            uh = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            uh.add_css_class("table-header-row")
            for idx, (t, xa, mw, hx) in enumerate(u_cols):
                l = _lbl(t, xalign=xa, css="muted", hexpand=hx, min_width=mw)
                u_sgs[idx].add_widget(l)
                uh.append(l)
            c_u.append(uh)
            for r_i, p in enumerate(u_projs):
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                row.add_css_class("table-row")
                if r_i % 2 == 1:
                    row.add_css_class("table-row-alt")
                comp_txt, comp_css = _fmt_comp_pct(p.get("pct_rac_per_1_mag"))
                em_txt, em_css = _fmt_signed_num(p.get("est_comp_mag_delta"), True)
                if p.get("status_changed"):
                    comp_txt = f"{p['status_prev']}→{p['status_now']}"
                    comp_css = "status-warn" if p["status_now"] != "Active" else "status-ok"
                cells = [
                    (p["display_name"], "accent"),
                    (f"{p['user_rac']:,.0f}" if p["user_rac"] > 0 else "-", "mono"),
                    (f"{p['user_mag']:.2f}", ("accent", "mono")),
                    (f"{p['user_grc_day']:.2f}", "mono"),
                    (comp_txt, (comp_css, "mono")),
                    (em_txt, (em_css, "mono")),
                ]
                for idx, (txt, css) in enumerate(cells):
                    _t, xa, mw, hx = u_cols[idx]
                    l = _lbl(txt, xalign=xa, css=css, ellipsize=hx, hexpand=hx, min_width=mw)
                    u_sgs[idx].add_widget(l)
                    row.append(l)
                if self._on_open_project:
                    btn_p = Gtk.Button(label="🔎")
                    btn_p.add_css_class("mini-btn")
                    btn_p.set_tooltip_text(f"Inspect {p['display_name']}")
                    btn_p.connect("clicked", lambda _b, nm=p["name"]: self._on_open_project(nm))
                    row.append(btn_p)
                c_u.append(row)
        self.body.append(c_u)

        # ---- 4. All Projects Competition Shifts Table ----
        c_p = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        c_p.add_css_class("card-box")
        p_rows = superblock_delta.sort_project_deltas(d.get("project_deltas") or [], self._sort_key, ascending=(self._sort_key == "name"))
        c_p.append(_lbl(f"PROJECT COMPETITION SHIFTS ({len(p_rows)} projects — lower RAC/1Mag = easier to earn)", css="section-title"))

        if not d.get("has_contracts") or not p_rows:
            c_p.append(_lbl("Contract project breakdown was not returned by daemon for these superblocks.", css="muted"))
        else:
            p_cols = [
                ("PROJECT", 0.0, 175, True),
                ("STATUS", 0.0, 105, False),
                ("TOTAL RAC Δ%", 1.0, 96, False),
                ("CPIDS Δ", 1.0, 72, False),
                ("RAC / 1 MAG (Prev → Now)", 1.0, 185, False),
                ("COMPETITION Δ%", 1.0, 132, False),
            ]
            p_sgs = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in p_cols]
            ph = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            ph.add_css_class("table-header-row")
            for idx, (t, xa, mw, hx) in enumerate(p_cols):
                l = _lbl(t, xalign=xa, css="muted", hexpand=hx, min_width=mw)
                p_sgs[idx].add_widget(l)
                ph.append(l)
            c_p.append(ph)

            for r_i, p in enumerate(p_rows):
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                row.add_css_class("table-row")
                if r_i % 2 == 1:
                    row.add_css_class("table-row-alt")

                if p["status_changed"]:
                    st_txt = f"{p['status_prev'][:4]}→{p['status_now'][:6]}"
                    st_css = "status-ok" if p["status_now"] == "Active" else "status-warn"
                else:
                    st_txt = p["status_now"]
                    st_css = "status-ok" if st_txt == "Active" else "status-warn"

                rac_pct = p.get("pct_total_rac")
                if rac_pct is None:
                    rac_txt, rac_css = "-", "muted"
                else:
                    rac_txt = f"{rac_pct:+.1f}%"
                    rac_css = "status-warn" if rac_pct > 2.0 else ("status-ok" if rac_pct < -2.0 else "mono")

                cp_txt, cp_css = _fmt_signed_num(p.get("delta_cpids"), False)
                if p["rac_per_1_mag_prev"] > 0 and p["rac_per_1_mag_now"] > 0:
                    r1m_txt = f"{p['rac_per_1_mag_prev']:,.0f} → {p['rac_per_1_mag_now']:,.0f}"
                elif p["rac_per_1_mag_now"] > 0:
                    r1m_txt = f"- → {p['rac_per_1_mag_now']:,.0f}"
                else:
                    r1m_txt = "-"

                comp_txt, comp_css = _fmt_comp_pct(p.get("pct_rac_per_1_mag"))
                name_css = ("accent", "mono") if p.get("user_mag", 0) > 0 else "mono"
                dname = f"★ {p['display_name']}" if p.get("user_mag", 0) > 0 else p["display_name"]

                cells = [
                    (dname, name_css),
                    (st_txt, (st_css, "mono")),
                    (rac_txt, (rac_css, "mono")),
                    (cp_txt, (cp_css, "mono")),
                    (r1m_txt, "mono"),
                    (comp_txt, (comp_css, "mono")),
                ]
                for idx, (txt, css) in enumerate(cells):
                    _t, xa, mw, hx = p_cols[idx]
                    l = _lbl(txt, xalign=xa, css=css, ellipsize=hx, hexpand=hx, min_width=mw)
                    p_sgs[idx].add_widget(l)
                    row.append(l)
                if self._on_open_project:
                    btn_p = Gtk.Button(label="🔎")
                    btn_p.add_css_class("mini-btn")
                    btn_p.set_tooltip_text(f"Inspect {p['display_name']} & What-If Calculator")
                    btn_p.connect("clicked", lambda _b, nm=p["name"]: self._on_open_project(nm))
                    row.append(btn_p)
                c_p.append(row)
        self.body.append(c_p)

        # ---- 5. Top Network CPID Movers (when contract magnitudes are available) ----
        gainers = d.get("top_gainers") or []
        losers = d.get("top_losers") or []
        if gainers or losers:
            movers_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            for title, items, val_css in (
                ("TOP NETWORK GAINERS (Δ MAG)", gainers[:8], "status-ok"),
                ("TOP NETWORK LOSERS (Δ MAG)", losers[:8], "status-err"),
            ):
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
                card.add_css_class("card-box")
                card.append(_lbl(title, css="section-title"))
                if not items:
                    card.append(_lbl("None in this superblock.", css="muted"))
                for idx, m in enumerate(items):
                    r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                    r.add_css_class("table-row")
                    if idx % 2 == 1:
                        r.add_css_class("table-row-alt")
                    cid_short = m["cpid"][:10] + "…" + m["cpid"][-6:] if len(m["cpid"]) > 18 else m["cpid"]
                    if m.get("is_user"):
                        cid_short = f"★ {cid_short}"
                    r.append(_lbl(cid_short, css=("accent" if m.get("is_user") else "mono",), hexpand=True, ellipsize=True, tooltip=m["cpid"]))
                    r.append(_lbl(f"{m['mag_prev']:.1f}→{m['mag_now']:.1f}", css=("muted", "mono"), xalign=1.0, min_width=105))
                    r.append(_lbl(f"{m['delta_mag']:+.2f}", css=(val_css, "mono"), xalign=1.0, min_width=72))
                    if self._on_open_cpid:
                        bc = Gtk.Button(label="🔬")
                        bc.add_css_class("mini-btn")
                        bc.set_tooltip_text(f"Inspect CPID {m['cpid']}")
                        bc.connect("clicked", lambda _b, c=m["cpid"]: self._on_open_cpid(c))
                        r.append(bc)
                    card.append(r)
                movers_row.append(card)
            self.body.append(movers_row)
