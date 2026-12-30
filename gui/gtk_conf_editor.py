"""GTK 4 gridcoinresearch.conf Editor & Live Addnode Health Checker dialog (zero pip deps)."""

import threading
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from core import gridcoin_conf
from gui.gtk_theme import clear_box, scale_dialog_size, style_dialog_window


def _attach_escape(win):
    kc = Gtk.EventControllerKey()
    kc.connect("key-pressed", lambda _c, kv, _kc, _st: (win.close(), True)[1] if kv == Gdk.KEY_Escape else False)
    win.add_controller(kc)


class _PasteTestAddnodesDialog(Gtk.Window):
    """Sub-dialog to paste a community addnode list, test concurrently, and import only online nodes."""

    def __init__(self, parent, node_cfg, network, on_import):
        w, h = scale_dialog_size(parent, 640, 520)
        super().__init__(
            title="Paste & Test Addnode List",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._node_cfg = dict(node_cfg or {})
        self._network = network
        self._on_import = on_import
        self._results = []
        self._probing = False
        self._closing = False
        self.connect("close-request", lambda *_: (setattr(self, "_closing", True), False)[1])

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(14)
        self.set_child(root)

        lbl_info = Gtk.Label(
            label="Paste addnode lines or hostnames below (accepts 'addnode=host[:port]' or plain hostnames, comments ignored):",
            xalign=0,
            wrap=True,
        )
        lbl_info.add_css_class("muted")
        root.append(lbl_info)

        self.tv_input = Gtk.TextView(monospace=True)
        self.tv_input.add_css_class("log-view")
        sc_in = Gtk.ScrolledWindow()
        sc_in.set_min_content_height(130)
        sc_in.set_child(self.tv_input)
        root.append(sc_in)

        act_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_probe = Gtk.Button(label="🔍 Test Candidates", valign=Gtk.Align.CENTER)
        self.btn_probe.add_css_class("suggested-action")
        self.btn_probe.connect("clicked", self._on_probe_clicked)
        self.lbl_summary = Gtk.Label(
            label="",
            xalign=0,
            hexpand=True,
            ellipsize=Pango.EllipsizeMode.END,
            valign=Gtk.Align.CENTER,
        )
        self.lbl_summary.add_css_class("muted")
        act_bar.append(self.btn_probe)
        act_bar.append(self.lbl_summary)
        root.append(act_bar)

        self.res_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        sc_res = Gtk.ScrolledWindow(vexpand=True)
        sc_res.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sc_res.set_child(self.res_box)
        root.append(sc_res)

        btn_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        self.btn_import_all = Gtk.Button(label="Import All Parsed")
        self.btn_import_all.set_sensitive(False)
        self.btn_import_all.connect("clicked", lambda *_: self._finish_import(only_online=False))

        self.btn_import_ok = Gtk.Button(label="➕ Import Online Only")
        self.btn_import_ok.add_css_class("suggested-action")
        self.btn_import_ok.set_sensitive(False)
        self.btn_import_ok.connect("clicked", lambda *_: self._finish_import(only_online=True))

        btn_cancel = Gtk.Button(label="Cancel")
        btn_cancel.connect("clicked", lambda *_: self.close())

        btn_bar.append(btn_cancel)
        btn_bar.append(self.btn_import_all)
        btn_bar.append(self.btn_import_ok)
        root.append(btn_bar)

    def _get_input_text(self):
        buf = self.tv_input.get_buffer()
        return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)

    def _on_probe_clicked(self, *_):
        if self._probing:
            return
        candidates = gridcoin_conf.parse_addnode_candidates(self._get_input_text())
        if not candidates:
            self.lbl_summary.set_text("No valid addnode hostnames found in text.")
            return
        self._probing = True
        self.btn_probe.set_sensitive(False)
        self.btn_import_ok.set_sensitive(False)
        self.btn_import_all.set_sensitive(False)
        self.lbl_summary.set_text(f"Testing {len(candidates)} candidate node(s) concurrently...")
        clear_box(self.res_box)

        def _worker():
            results, summary = gridcoin_conf.probe_addnodes(
                candidates, node_cfg=self._node_cfg, network=self._network, timeout=2.5
            )
            GLib.idle_add(self._on_probe_done, results, summary)

        threading.Thread(target=_worker, name="gridcoin-paste-probe", daemon=True).start()

    def _on_probe_done(self, results, summary):
        self._probing = False
        if self._closing:
            return False
        self._results = results
        self.btn_probe.set_sensitive(True)
        self.btn_import_all.set_sensitive(bool(results))
        self.btn_import_ok.set_sensitive(summary.get("online", 0) > 0)
        txt = (
            f"Tested {summary['total']}: "
            f"{summary['online']} online ({summary['connected']} connected), {summary['dead']} dead"
        )
        self.lbl_summary.set_text(txt)
        self.lbl_summary.set_tooltip_text(txt)

        clear_box(self.res_box)
        for idx, r in enumerate(results):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")

            l_host = Gtk.Label(
                label=r["entry"],
                xalign=0,
                hexpand=True,
                ellipsize=Pango.EllipsizeMode.END,
                valign=Gtk.Align.CENTER,
            )
            l_host.add_css_class("mono")

            if r["status"] == "connected":
                st_txt = f"● {r['reason']}"
                st_cls = "status-ok"
            elif r["status"] == "online":
                st_txt = f"● {r['reason']}"
                st_cls = "accent"
            else:
                st_txt = f"✕ Dead ({r['reason']})"
                st_cls = "status-err"

            l_st = Gtk.Label(label=st_txt, xalign=1, valign=Gtk.Align.CENTER)
            l_st.add_css_class(st_cls)
            row.append(l_host)
            row.append(l_st)
            self.res_box.append(row)
        return False

    def _finish_import(self, only_online=True):
        chosen = [r for r in self._results if (r.get("online") if only_online else True)]
        if chosen and callable(self._on_import):
            self._on_import(chosen)
        self.close()


class ConfEditorDialog(Gtk.Window):
    """Curated + Raw INI gridcoinresearch.conf editor with built-in Addnode Health Checker."""

    def __init__(self, parent, node_cfg, summary=None):
        w, h = scale_dialog_size(parent, 940, 680)
        node_name = (node_cfg or {}).get("name") or (node_cfg or {}).get("host") or "Node"
        is_test = bool((summary or {}).get("is_testnet")) or (node_cfg or {}).get("network") == "testnet"
        tag = " [TESTNET]" if is_test else ""
        super().__init__(
            title=f"gridcoinresearch.conf Editor — {node_name}{tag}",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._node_cfg = dict(node_cfg or {})
        self._network = "testnet" if is_test else "mainnet"
        self._conf_path = ""
        self._orig_text = ""
        self._target_section = ""
        self._is_demo = False
        self._widgets = {}        # canonical_key -> (kind, widget)
        self._addnodes = []       # ordered list of host[:port]
        self._probe_map = {}      # entry -> probe result dict
        self._probing = False
        self._closing = False
        self._raw_page_idx = 5
        self._last_page_idx = 0
        self._syncing_tabs = False
        self.connect("close-request", lambda *_: (setattr(self, "_closing", True), False)[1])

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(14)
        self.set_child(root)

        # Top path / section bar
        top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.lbl_path = Gtk.Label(
            label="Loading gridcoinresearch.conf...",
            xalign=0,
            hexpand=True,
            ellipsize=Pango.EllipsizeMode.MIDDLE,
            valign=Gtk.Align.CENTER,
        )
        self.lbl_path.add_css_class("accent")
        self.btn_reload = Gtk.Button(label="↻ Reload", valign=Gtk.Align.CENTER)
        self.btn_reload.connect("clicked", lambda *_: self._load_async())
        top_bar.append(self.lbl_path)
        top_bar.append(self.btn_reload)
        root.append(top_bar)

        lbl_note = Gtk.Label(
            label="Changes to gridcoinresearch.conf apply after restarting gridcoinresearchd (except ⚡ Apply Live addnodes). Atomic 0600 save + .bak backup.",
            xalign=0,
            wrap=True,
        )
        lbl_note.add_css_class("muted")
        root.append(lbl_note)

        # Notebook (5 curated tabs + Raw INI)
        self.nb = Gtk.Notebook(vexpand=True)
        self.nb.connect("switch-page", self._on_switch_page)
        root.append(self.nb)

        for cat_id, cat_title, cat_desc in gridcoin_conf.CONF_CATEGORIES:
            if cat_id == "network":
                page = self._build_network_tab(cat_desc)
            else:
                page = self._build_category_tab(cat_id, cat_desc)
            self.nb.append_page(page, Gtk.Label(label=cat_title))

        # Tab 6: Raw INI
        raw_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for m in ("top", "bottom", "start", "end"):
            getattr(raw_box, f"set_margin_{m}")(10)
        lbl_raw = Gtk.Label(
            label="Direct INI view synced with structured tabs. Comments, unknown keys, and other [main]/[test] sections are preserved.",
            xalign=0,
            wrap=True,
        )
        lbl_raw.add_css_class("muted")
        raw_box.append(lbl_raw)
        self.tv_raw = Gtk.TextView(monospace=True)
        self.tv_raw.add_css_class("log-view")
        sc_raw = Gtk.ScrolledWindow(vexpand=True)
        sc_raw.set_child(self.tv_raw)
        raw_box.append(sc_raw)
        self._raw_page_idx = self.nb.append_page(raw_box, Gtk.Label(label="📝 Raw INI"))

        # Bottom action bar
        foot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.lbl_feedback = Gtk.Label(
            label="",
            xalign=0,
            hexpand=True,
            ellipsize=Pango.EllipsizeMode.END,
            valign=Gtk.Align.CENTER,
        )
        self.lbl_feedback.add_css_class("muted")
        btn_cancel = Gtk.Button(label="Close", valign=Gtk.Align.CENTER)
        btn_cancel.connect("clicked", lambda *_: self.close())
        self.btn_save = Gtk.Button(label="💾 Save gridcoinresearch.conf", valign=Gtk.Align.CENTER)
        self.btn_save.add_css_class("suggested-action")
        self.btn_save.connect("clicked", self._on_save_clicked)

        foot.append(self.lbl_feedback)
        foot.append(btn_cancel)
        foot.append(self.btn_save)
        root.append(foot)

        self._load_async()

    def _make_option_row(self, opt):
        row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        row.add_css_class("wallet-subcard")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        lbl_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, hexpand=True, valign=Gtk.Align.CENTER)
        l_name = Gtk.Label(label=opt["label"], xalign=0, valign=Gtk.Align.CENTER)
        l_name.add_css_class("accent")
        l_key = Gtk.Label(label=f"({opt['key']})", xalign=0, valign=Gtk.Align.CENTER)
        l_key.add_css_class("muted")
        l_key.add_css_class("mono")
        lbl_box.append(l_name)
        lbl_box.append(l_key)
        top.append(lbl_box)

        kind = opt["kind"]
        if kind == "bool":
            dd = Gtk.DropDown.new_from_strings(["(unset / default)", "1 — Enabled", "0 — Disabled"])
            dd.set_valign(Gtk.Align.CENTER)
            dd.set_size_request(190, -1)
            top.append(dd)
            self._widgets[opt["key"]] = ("bool", dd)
        elif kind == "choice":
            choices = list(opt.get("choices") or ("",))
            labels = [c if c else "(unset / default)" for c in choices]
            dd = Gtk.DropDown.new_from_strings(labels)
            dd.set_valign(Gtk.Align.CENTER)
            dd.set_size_request(190, -1)
            top.append(dd)
            self._widgets[opt["key"]] = ("choice", (dd, choices))
        elif kind == "secret":
            sec_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, valign=Gtk.Align.CENTER)
            ent = Gtk.Entry(visibility=False, placeholder_text=opt.get("placeholder", ""))
            ent.set_size_request(240, -1)
            chk = Gtk.CheckButton(label="Show", valign=Gtk.Align.CENTER)
            chk.connect("toggled", lambda b, e=ent: e.set_visibility(b.get_active()))
            sec_box.append(ent)
            sec_box.append(chk)
            top.append(sec_box)
            self._widgets[opt["key"]] = ("str", ent)
        else:
            ent = Gtk.Entry(placeholder_text=opt.get("placeholder", ""), valign=Gtk.Align.CENTER)
            ent.set_size_request(290, -1)
            top.append(ent)
            self._widgets[opt["key"]] = (kind, ent)

        row.append(top)

        desc_txt = opt["desc"]
        if opt.get("default"):
            desc_txt += f"  [Default: {opt['default']}]"
        l_desc = Gtk.Label(label=desc_txt, xalign=0, wrap=True)
        l_desc.add_css_class("muted")
        row.append(l_desc)
        return row

    def _build_category_tab(self, cat_id, cat_desc):
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for m in ("top", "bottom", "start", "end"):
            getattr(inner, f"set_margin_{m}")(10)

        l_hdr = Gtk.Label(label=cat_desc, xalign=0, wrap=True)
        l_hdr.add_css_class("muted")
        inner.append(l_hdr)

        for opt in gridcoin_conf.CONF_OPTIONS:
            if opt["cat"] == cat_id:
                inner.append(self._make_option_row(opt))

        if cat_id == "research":
            ss_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            ss_card.add_css_class("wallet-subcard")
            l_ss = Gtk.Label(label="Side-Staking Allocations (sidestake=)", xalign=0)
            l_ss.add_css_class("accent")
            l_ss_d = Gtk.Label(
                label="One entry per line in format: <GRC_address>,<percent>,<description>  (requires enablesidestaking=1)",
                xalign=0,
                wrap=True,
            )
            l_ss_d.add_css_class("muted")
            self.tv_sidestakes = Gtk.TextView(monospace=True)
            self.tv_sidestakes.add_css_class("log-view")
            sc_ss = Gtk.ScrolledWindow()
            sc_ss.set_min_content_height(78)
            sc_ss.set_child(self.tv_sidestakes)
            ss_card.append(l_ss)
            ss_card.append(l_ss_d)
            ss_card.append(sc_ss)
            inner.append(ss_card)

        if cat_id == "rpc":
            sec_tip = Gtk.Label(
                label="Security note (Variant B): Always keep rpcbind=127.0.0.1 and rpcallowip=127.0.0.1 on remote servers and connect through Gridcoin Monitor's encrypted SSH tunnel.",
                xalign=0,
                wrap=True,
            )
            sec_tip.add_css_class("status-warn")
            inner.append(sec_tip)

        if cat_id == "logging":
            self.lbl_extra_opts = Gtk.Label(label="", xalign=0, wrap=True, visible=False)
            self.lbl_extra_opts.add_css_class("muted")
            inner.append(self.lbl_extra_opts)

        sc = Gtk.ScrolledWindow(vexpand=True)
        sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sc.set_child(inner)
        return sc

    def _build_network_tab(self, cat_desc):
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for m in ("top", "bottom", "start", "end"):
            getattr(outer, f"set_margin_{m}")(10)

        # Compact scrollable top area for network options, or clean vertical paned/box
        exp = Gtk.Expander(label="Network & Proxy Options (listen, maxconnections, proxy, onlynet)")
        exp_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        exp_box.set_margin_top(6)
        for opt in gridcoin_conf.CONF_OPTIONS:
            if opt["cat"] == "network":
                exp_box.append(self._make_option_row(opt))
        exp.set_child(exp_box)
        outer.append(exp)

        # Dedicated Addnodes & Live Health Checker card (primary focus of Network tab)
        an_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, vexpand=True)
        an_card.add_css_class("card-box")

        hdr_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        p2p_port = gridcoin_conf.default_p2p_port(self._network)
        lbl_an = Gtk.Label(
            label=f"Addnodes (addnode=  •  default P2P port {p2p_port})",
            xalign=0,
            hexpand=True,
            ellipsize=Pango.EllipsizeMode.END,
            valign=Gtk.Align.CENTER,
        )
        lbl_an.add_css_class("section-title")
        self.lbl_probe_summary = Gtk.Label(
            label="",
            xalign=1,
            ellipsize=Pango.EllipsizeMode.END,
            valign=Gtk.Align.CENTER,
        )
        self.lbl_probe_summary.add_css_class("muted")
        hdr_row.append(lbl_an)
        hdr_row.append(self.lbl_probe_summary)
        an_card.append(hdr_row)

        # Controls bar
        ctrl_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.ent_addnode = Gtk.Entry(
            placeholder_text="host or host:port (e.g. node.gridcoin.us)",
            hexpand=True,
            valign=Gtk.Align.CENTER,
        )
        self.ent_addnode.connect("activate", self._on_add_single_addnode)
        b_add = Gtk.Button(label="➕ Add", valign=Gtk.Align.CENTER)
        b_add.connect("clicked", self._on_add_single_addnode)

        self.btn_test_all = Gtk.Button(label="🔍 Test All", valign=Gtk.Align.CENTER)
        self.btn_test_all.add_css_class("suggested-action")
        self.btn_test_all.set_tooltip_text("Probe DNS + TCP P2P port + live daemon peer status for all addnodes")
        self.btn_test_all.connect("clicked", self._on_test_all_addnodes)

        self.btn_paste_list = Gtk.Button(label="📋 Paste & Test", valign=Gtk.Align.CENTER)
        self.btn_paste_list.set_tooltip_text("Paste a community addnode list, test concurrently, and import only online nodes")
        self.btn_paste_list.connect("clicked", self._on_paste_test_clicked)

        self.btn_prune_dead = Gtk.Button(label="🗑 Remove Dead", valign=Gtk.Align.CENTER)
        self.btn_prune_dead.set_sensitive(False)
        self.btn_prune_dead.set_tooltip_text("Remove all addnodes that tested Dead / DNS failed / Timeout")
        self.btn_prune_dead.connect("clicked", self._on_prune_dead_clicked)

        self.btn_apply_live = Gtk.Button(label="⚡ Apply Live", valign=Gtk.Align.CENTER)
        self.btn_apply_live.set_tooltip_text("Send live `addnode <host> add` RPC calls to running daemon without restarting")
        self.btn_apply_live.connect("clicked", self._on_apply_live_addnodes)

        for w in (self.ent_addnode, b_add, self.btn_test_all, self.btn_paste_list, self.btn_prune_dead, self.btn_apply_live):
            ctrl_row.append(w)
        an_card.append(ctrl_row)

        self.addnodes_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        sc_an = Gtk.ScrolledWindow(vexpand=True)
        sc_an.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sc_an.set_child(self.addnodes_box)
        an_card.append(sc_an)

        outer.append(an_card)
        return outer

    def _set_feedback(self, text, cls="muted"):
        for c in ("muted", "status-ok", "status-warn", "status-err", "accent"):
            self.lbl_feedback.remove_css_class(c)
        self.lbl_feedback.add_css_class(cls)
        self.lbl_feedback.set_text(text)
        self.lbl_feedback.set_tooltip_text(text)

    def _load_async(self):
        self.btn_reload.set_sensitive(False)
        self.btn_save.set_sensitive(False)
        self._set_feedback("Loading gridcoinresearch.conf...", "muted")

        def _worker():
            data, err = gridcoin_conf.load_gridcoin_conf(self._node_cfg)
            GLib.idle_add(self._on_loaded, data, err)

        threading.Thread(target=_worker, name="gridcoin-conf-load", daemon=True).start()

    def _on_loaded(self, data, err):
        if self._closing:
            return False
        self.btn_reload.set_sensitive(True)
        if err or not data:
            self._set_feedback(f"Load failed: {err or 'Unknown error'}", "status-err")
            return False

        self._conf_path = data["path"]
        self._orig_text = data["raw_text"]
        self._is_demo = bool(data.get("is_demo"))
        parsed = data["parsed"]
        self._target_section = parsed.get("target_section", "")
        loc_tag = "Demo" if self._is_demo else ("Remote SSH" if data.get("is_remote") else "Local")
        sec_tag = f"[{self._target_section}]" if self._target_section else "Global (root)"
        ex_tag = "" if data.get("exists") else " (new file)"
        path_lbl = f"{self._conf_path}{ex_tag}  •  {loc_tag}  •  Section: {sec_tag}"
        self.lbl_path.set_text(path_lbl)
        self.lbl_path.set_tooltip_text(path_lbl)

        self._populate_from_parsed(parsed)
        self.tv_raw.get_buffer().set_text(self._orig_text)
        self._probe_map.clear()
        self._render_addnodes()
        self.btn_save.set_sensitive(True)
        self._set_feedback(
            "Loaded (read-only --demo simulation)" if self._is_demo else "Loaded gridcoinresearch.conf",
            "status-warn" if self._is_demo else "status-ok",
        )
        return False

    def _populate_from_parsed(self, parsed):
        vals = parsed.get("values") or {}
        for key, (kind, widget) in self._widgets.items():
            v = str(vals.get(key, "") or "")
            if kind == "bool":
                if v == "1":
                    widget.set_selected(1)
                elif v == "0":
                    widget.set_selected(2)
                else:
                    widget.set_selected(0)
            elif kind == "choice":
                dd, choices = widget
                dd.set_selected(choices.index(v) if v in choices else 0)
            else:
                widget.set_text(v)

        self._addnodes = list(parsed.get("addnodes") or [])
        self.tv_sidestakes.get_buffer().set_text("\n".join(parsed.get("sidestakes") or []))

        extras = parsed.get("extra_options") or []
        if extras:
            names = ", ".join(f"{k}={v}" for k, v in extras[:10])
            if len(extras) > 10:
                names += f", ... (+{len(extras) - 10} more)"
            self.lbl_extra_opts.set_text(f"Preserved custom keys in this section (edit via Raw INI tab): {names}")
            self.lbl_extra_opts.set_visible(True)
        else:
            self.lbl_extra_opts.set_visible(False)

    def _collect_structured(self):
        values = {}
        for key, (kind, widget) in self._widgets.items():
            if kind == "bool":
                idx = widget.get_selected()
                values[key] = "1" if idx == 1 else ("0" if idx == 2 else "")
            elif kind == "choice":
                dd, choices = widget
                idx = dd.get_selected()
                values[key] = choices[idx] if 0 <= idx < len(choices) else ""
            else:
                values[key] = widget.get_text().strip()

        buf_ss = self.tv_sidestakes.get_buffer()
        ss_raw = buf_ss.get_text(buf_ss.get_start_iter(), buf_ss.get_end_iter(), True)
        sidestakes = [ln.strip() for ln in ss_raw.splitlines() if ln.strip() and not ln.strip().startswith(("#", ";"))]
        return values, list(self._addnodes), sidestakes

    def _on_switch_page(self, _nb, _page, page_num):
        if self._syncing_tabs:
            return
        self._syncing_tabs = True
        try:
            if page_num == self._raw_page_idx and self._last_page_idx != self._raw_page_idx:
                values, addnodes, sidestakes = self._collect_structured()
                try:
                    merged = gridcoin_conf.merge_conf_text(
                        self._orig_text,
                        values,
                        addnodes=addnodes,
                        sidestakes=sidestakes,
                        network=self._network,
                        conf_path=self._conf_path,
                        target_section=self._target_section,
                    )
                    self.tv_raw.get_buffer().set_text(merged)
                    self._set_feedback("Synced structured tabs -> Raw INI", "muted")
                except ValueError as exc:
                    self._set_feedback(f"Validation warning: {exc}", "status-warn")
            elif self._last_page_idx == self._raw_page_idx and page_num != self._raw_page_idx:
                buf = self.tv_raw.get_buffer()
                raw = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
                self._orig_text = raw
                parsed = gridcoin_conf.parse_conf_for_editor(raw, network=self._network, conf_path=self._conf_path)
                self._target_section = parsed.get("target_section", self._target_section)
                self._populate_from_parsed(parsed)
                self._render_addnodes()
            self._last_page_idx = page_num
        finally:
            self._syncing_tabs = False

    def _render_addnodes(self):
        clear_box(self.addnodes_box)
        if not self._addnodes:
            lbl = Gtk.Label(
                label="No addnode entries configured in this section. Add a host above or click '📋 Paste & Test' to import live nodes.",
                xalign=0,
                wrap=True,
            )
            lbl.add_css_class("muted")
            lbl.set_margin_top(6)
            self.addnodes_box.append(lbl)
            self.lbl_probe_summary.set_text("0 addnodes")
            self.btn_prune_dead.set_sensitive(False)
            self.btn_test_all.set_sensitive(False)
            self.btn_apply_live.set_sensitive(False)
            return

        self.btn_test_all.set_sensitive(not self._probing)
        self.btn_apply_live.set_sensitive(not self._probing)
        tested = 0
        online_c = 0
        conn_c = 0
        dead_c = 0

        for idx, entry in enumerate(self._addnodes):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")

            l_entry = Gtk.Label(
                label=entry,
                xalign=0,
                hexpand=True,
                ellipsize=Pango.EllipsizeMode.END,
                valign=Gtk.Align.CENTER,
            )
            l_entry.add_css_class("mono")
            l_entry.set_tooltip_text(entry)

            pr = self._probe_map.get(entry)
            if pr is None:
                l_ip = Gtk.Label(label="", xalign=1, valign=Gtk.Align.CENTER)
                l_st = Gtk.Label(label="○ Not tested", xalign=1, valign=Gtk.Align.CENTER)
                l_st.add_css_class("muted")
            else:
                tested += 1
                l_ip = Gtk.Label(label=pr.get("resolved_ip", ""), xalign=1, valign=Gtk.Align.CENTER)
                l_ip.add_css_class("muted")
                l_ip.add_css_class("mono")
                if pr["status"] == "connected":
                    online_c += 1
                    conn_c += 1
                    rtt = f" • {pr['rtt_ms']:.0f}ms" if pr.get("rtt_ms") is not None else ""
                    l_st = Gtk.Label(label=f"● {pr['reason']}{rtt}", xalign=1, valign=Gtk.Align.CENTER)
                    l_st.add_css_class("status-ok")
                elif pr["status"] == "online":
                    online_c += 1
                    l_st = Gtk.Label(label=f"● {pr['reason']}", xalign=1, valign=Gtk.Align.CENTER)
                    l_st.add_css_class("accent")
                else:
                    dead_c += 1
                    l_st = Gtk.Label(label=f"✕ Dead ({pr['reason']})", xalign=1, valign=Gtk.Align.CENTER)
                    l_st.add_css_class("status-err")

            b_rm = Gtk.Button(label="✕", valign=Gtk.Align.CENTER)
            b_rm.add_css_class("mini-btn")
            b_rm.set_tooltip_text(f"Remove {entry}")
            b_rm.connect("clicked", lambda *_, e=entry: self._remove_addnode(e))

            row.append(l_entry)
            row.append(l_ip)
            row.append(l_st)
            row.append(b_rm)
            self.addnodes_box.append(row)

        if tested:
            s_txt = f"{len(self._addnodes)} total  •  {online_c} online ({conn_c} connected)  •  {dead_c} dead"
        else:
            s_txt = f"{len(self._addnodes)} addnode(s)  •  click 'Test All' to check reachability"
        self.lbl_probe_summary.set_text(s_txt)
        self.lbl_probe_summary.set_tooltip_text(s_txt)
        self.btn_prune_dead.set_sensitive(dead_c > 0 and not self._probing)

    def _on_add_single_addnode(self, *_):
        raw = self.ent_addnode.get_text().strip()
        cands = gridcoin_conf.parse_addnode_candidates(raw)
        if not cands:
            return
        added = 0
        for c in cands:
            if c not in self._addnodes:
                self._addnodes.append(c)
                added += 1
        self.ent_addnode.set_text("")
        if added:
            self._render_addnodes()
            self._set_feedback(f"Added {added} addnode(s). Click 'Test All' to verify or Save to persist.", "accent")

    def _remove_addnode(self, entry):
        self._addnodes = [e for e in self._addnodes if e != entry]
        self._probe_map.pop(entry, None)
        self._render_addnodes()

    def _on_test_all_addnodes(self, *_):
        if self._probing or not self._addnodes:
            return
        self._probing = True
        self.btn_test_all.set_sensitive(False)
        self.btn_prune_dead.set_sensitive(False)
        self.lbl_probe_summary.set_text(f"Testing {len(self._addnodes)} addnode(s) concurrently...")
        self._set_feedback(f"Probing {len(self._addnodes)} addnode(s) (DNS + TCP P2P port + live peers)...", "muted")
        snap = list(self._addnodes)

        def _worker():
            results, summary = gridcoin_conf.probe_addnodes(
                snap, node_cfg=self._node_cfg, network=self._network, timeout=2.5
            )
            GLib.idle_add(self._on_probe_done, snap, results, summary)

        threading.Thread(target=_worker, name="gridcoin-addnode-probe", daemon=True).start()

    def _on_probe_done(self, snap, results, summary):
        self._probing = False
        if self._closing:
            return False
        for orig_entry, r in zip(snap, results):
            self._probe_map[orig_entry] = r
        self._render_addnodes()
        cls = "status-ok" if summary["dead"] == 0 else ("status-warn" if summary["online"] > 0 else "status-err")
        self._set_feedback(
            f"Addnode test complete: {summary['online']}/{summary['total']} online ({summary['connected']} connected), {summary['dead']} dead.",
            cls,
        )
        return False

    def _on_prune_dead_clicked(self, *_):
        before = len(self._addnodes)
        kept = []
        for e in self._addnodes:
            pr = self._probe_map.get(e)
            if pr is not None and not pr.get("online"):
                self._probe_map.pop(e, None)
                continue
            kept.append(e)
        removed = before - len(kept)
        self._addnodes = kept
        self._render_addnodes()
        if removed:
            self._set_feedback(f"Removed {removed} dead addnode(s). Click Save to write gridcoinresearch.conf.", "status-ok")

    def _on_paste_test_clicked(self, *_):
        def _import(chosen_results):
            added = 0
            for r in chosen_results:
                e = r["entry"]
                if e not in self._addnodes:
                    self._addnodes.append(e)
                    added += 1
                self._probe_map[e] = r
            self._render_addnodes()
            self._set_feedback(f"Imported {added} new addnode(s) from tested list.", "status-ok")

        _PasteTestAddnodesDialog(self, self._node_cfg, self._network, _import).present()

    def _on_apply_live_addnodes(self, *_):
        if not self._addnodes:
            return
        # Prefer only online nodes if we already tested; otherwise apply all listed
        if self._probe_map:
            targets = [e for e in self._addnodes if (self._probe_map.get(e) or {}).get("online", True)]
        else:
            targets = list(self._addnodes)
        if not targets:
            self._set_feedback("No online addnodes to apply live.", "status-warn")
            return
        self.btn_apply_live.set_sensitive(False)
        self._set_feedback(f"Applying {len(targets)} addnode(s) live via RPC...", "muted")

        def _worker():
            ok, msg = gridcoin_conf.apply_live_addnodes(self._node_cfg, targets)
            GLib.idle_add(self._on_apply_live_done, ok, msg)

        threading.Thread(target=_worker, name="gridcoin-apply-addnodes", daemon=True).start()

    def _on_apply_live_done(self, ok, msg):
        if self._closing:
            return False
        self.btn_apply_live.set_sensitive(True)
        self._set_feedback(msg, "status-ok" if ok else "status-err")
        return False

    def _on_save_clicked(self, *_):
        cur_page = self.nb.get_current_page()
        if cur_page == self._raw_page_idx:
            buf = self.tv_raw.get_buffer()
            final_text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
        else:
            values, addnodes, sidestakes = self._collect_structured()
            try:
                final_text = gridcoin_conf.merge_conf_text(
                    self._orig_text,
                    values,
                    addnodes=addnodes,
                    sidestakes=sidestakes,
                    network=self._network,
                    conf_path=self._conf_path,
                    target_section=self._target_section,
                )
            except ValueError as exc:
                self._set_feedback(f"Validation error: {exc}", "status-err")
                return

        self.btn_save.set_sensitive(False)
        self._set_feedback("Saving gridcoinresearch.conf (0600 + .bak backup)...", "muted")

        def _worker():
            ok, msg = gridcoin_conf.save_gridcoin_conf(self._node_cfg, self._conf_path, final_text)
            GLib.idle_add(self._on_saved, ok, msg, final_text)

        threading.Thread(target=_worker, name="gridcoin-conf-save", daemon=True).start()

    def _on_saved(self, ok, msg, final_text):
        if self._closing:
            return False
        self.btn_save.set_sensitive(True)
        if ok:
            self._orig_text = final_text
            self.tv_raw.get_buffer().set_text(final_text)
            self._set_feedback(msg, "status-ok")
        else:
            self._set_feedback(msg, "status-warn" if self._is_demo else "status-err")
        return False
