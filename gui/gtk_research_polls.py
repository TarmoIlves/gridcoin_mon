"""GTK 4 Research (BOINC projects & superblock) and Polls & Voting panels."""

import threading
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from core import gridcoin_rpc
from core.version import open_url
from gui.gtk_tabs import _StickyTablePanel, _make_cell
from gui.gtk_theme import clear_box, scale_dialog_size, style_dialog_window


def _attach_escape(win):
    kc = Gtk.EventControllerKey()
    kc.connect("key-pressed", lambda _c, kv, _kc, _st: (win.close(), True)[1] if kv == Gdk.KEY_Escape else False)
    win.add_controller(kc)


class ResearchPanel(Gtk.Box):
    """Tab 4: Superblock summary + MRC / Side-Staking strip + Whitelisted BOINC projects."""

    def __init__(self, on_inspect=None, on_mrc=None, on_sidestakes=None, on_superblock_analysis=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        self._on_mrc = on_mrc
        self._on_sidestakes = on_sidestakes
        self._on_sb = on_superblock_analysis

        top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.lbl_summary = Gtk.Label(
            label="Loading superblock & BOINC project whitelist...",
            xalign=0,
            hexpand=True,
        )
        self.lbl_summary.set_ellipsize(Pango.EllipsizeMode.END)
        self.lbl_summary.set_valign(Gtk.Align.CENTER)
        self.lbl_summary.add_css_class("muted")
        self.btn_sb = Gtk.Button(label="🔬 Superblocks")
        self.btn_sb.add_css_class("mini-btn")
        self.btn_sb.set_valign(Gtk.Align.CENTER)
        self.btn_sb.set_tooltip_text("Superblock Analysis, Intervals & Scraper Convergence (Z)")
        self.btn_sb.connect("clicked", lambda *_: self._on_sb() if self._on_sb else None)
        self.btn_mrc = Gtk.Button(label="⚡ MRC Claim")
        self.btn_mrc.add_css_class("mini-btn")
        self.btn_mrc.set_valign(Gtk.Align.CENTER)
        self.btn_mrc.set_tooltip_text("Manual Reward Claim (getmrcinfo / createmrcrequest) (M)")
        self.btn_mrc.connect("clicked", lambda *_: self._on_mrc() if self._on_mrc else None)
        self.btn_ss = Gtk.Button(label="⇄ Side-Stakes")
        self.btn_ss.add_css_class("mini-btn")
        self.btn_ss.set_valign(Gtk.Align.CENTER)
        self.btn_ss.set_tooltip_text("Inspect active local & mandatory sidestaking splits")
        self.btn_ss.connect("clicked", lambda *_: self._on_sidestakes() if self._on_sidestakes else None)
        for w_item in (self.lbl_summary, self.btn_sb, self.btn_mrc, self.btn_ss):
            top_bar.append(w_item)
        self.append(top_bar)

        self.table = _StickyTablePanel(
            columns=[
                ("PROJECT", 0.0, 175, False),
                ("STATUS", 0.0, 130, False),
                ("YOUR RAC", 1.0, 110, False),
                ("YOUR MAG", 1.0, 88, False),
                ("SHARE", 1.0, 74, False),
                ("URL", 0.0, 180, True),
            ],
            on_inspect=on_inspect,
        )
        self.append(self.table)

    def update(self, research):
        r = research if isinstance(research, dict) else {}
        sb = r.get("superblock") or {}
        sb_h = sb.get("height", 0)
        sb_age = sb.get("age_str", "N/A")
        tot_mag = float(r.get("total_magnitude") or 0.0)
        earn_c = int(r.get("earning_project_count") or 0)
        act_c = int(r.get("active_project_count") or 0)
        tot_c = len(r.get("projects") or [])
        mrc = r.get("mrc") if isinstance(r.get("mrc"), dict) else {}
        ss = r.get("sidestakes") if isinstance(r.get("sidestakes"), list) else []
        extra = ""
        if mrc.get("available"):
            paid_c = int(mrc.get("total_mrcs_paid") or 0)
            q_c = int(mrc.get("queue_count") or 0)
            if paid_c > 0:
                extra += f"  •  MRCs Paid: {paid_c}"
            elif q_c > 0:
                extra += f"  •  MRC Queue: {q_c}"
        if ss:
            tot_pct = sum(float(x.get("allocation_pct") or 0.0) for x in ss)
            extra += f"  •  Side-Stakes: {len(ss)} ({tot_pct:.1f}%)"
            self.btn_ss.set_label(f"⇄ Side-Stakes ({len(ss)})")
        else:
            self.btn_ss.set_label("⇄ Side-Stakes")
        sum_txt = (
            f"Superblock #{sb_h:,}  •  Age: {sb_age}  •  "
            f"Whitelist: {act_c} active / {tot_c} total  •  "
            f"Your Magnitude: {tot_mag:.2f} ({earn_c} earning){extra}"
        )
        self.lbl_summary.set_text(sum_txt)
        self.lbl_summary.set_tooltip_text(sum_txt)

        def _build(p):
            st = p.get("status") or "Active"
            st_low = st.lower()
            st_css = "status-warn" if "grey" in st_low else ("status-err" if "remov" in st_low else "status-ok")
            mag = float(p.get("magnitude") or 0.0)
            rac = float(p.get("rac") or 0.0)
            share = float(p.get("share_pct") or 0.0)
            return [
                (p.get("display_name") or p.get("name") or "-", "accent" if mag > 0 else None, p.get("name")),
                (st, st_css, st),
                (f"{rac:,.1f}" if rac > 0 else "-", ("mono", "status-ok") if rac > 0 else ("mono", "muted"), None),
                (f"{mag:.2f}" if mag > 0 else "-", ("mono", "accent") if mag > 0 else ("mono", "muted"), None),
                (f"{share:.1f}%" if share > 0 else "-", ("mono", "muted"), None),
                (p.get("url") or "-", ("muted", "mono"), p.get("url") or ""),
            ]

        self.table.render_rows(
            r.get("projects") or [],
            _build,
            empty_text="No research projects reported by daemon.",
        )


class PollVoteDialog(Gtk.Window):
    """Inspect live poll results (`getpollresults`) and cast a vote (`votebyid`)."""

    def __init__(self, parent, node_cfg, poll, summary, on_voted=None):
        w, h = scale_dialog_size(parent, 700, 560)
        super().__init__(
            title=f"Poll — {poll.get('title', 'Gridcoin Poll')}",
            transient_for=parent,
            modal=True,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape(self)

        self._node_cfg = dict(node_cfg)
        self._poll = dict(poll)
        self._summary = dict(summary or {})
        self._on_voted = on_voted
        self._choice_widgets = []
        self._busy = False

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(16)
        self.set_child(root)

        lbl_title = Gtk.Label(label=poll.get("title") or "(untitled)", xalign=0, wrap=True)
        lbl_title.add_css_class("metric-big")
        root.append(lbl_title)

        q = (poll.get("question") or "").strip()
        if q:
            lbl_q = Gtk.Label(label=q, xalign=0, wrap=True)
            root.append(lbl_q)

        from core import poll_utils

        cd_short, cd_detail, cd_sev = poll_utils.format_poll_countdown(
            poll.get("expiration_ts", 0.0), expired=bool(poll.get("expired"))
        )
        meta = (
            f"Type: {poll.get('poll_type', '-')}  •  Weight: {poll.get('weight_type', '-')}  •  "
            f"Mode: {poll.get('response_type', '-')}  •  {cd_detail} ({poll.get('expiration', '-')})"
        )
        lbl_meta = Gtk.Label(label=meta, xalign=0, wrap=True)
        lbl_meta.add_css_class("status-warn" if cd_sev in ("warn", "err") else "muted")
        root.append(lbl_meta)

        if poll.get("url"):
            btn_url = Gtk.Button(label="🔗 Open Discussion URL", halign=Gtk.Align.START)
            btn_url.add_css_class("mini-btn")
            btn_url.set_tooltip_text(poll["url"])
            btn_url.connect("clicked", lambda *_: open_url(poll["url"]))
            root.append(btn_url)

        # Quorum & Validation Progress + Already Voted card
        q_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        q_card.add_css_class("card-box")
        q_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.lbl_res_summary = Gtk.Label(label="Loading live poll results...", xalign=0, wrap=True, hexpand=True)
        self.lbl_res_summary.add_css_class("accent")
        self.lbl_voted_badge = Gtk.Label(label="✓ Already Voted", xalign=1, visible=bool(poll.get("voted")))
        self.lbl_voted_badge.add_css_class("status-ok")
        q_top.append(self.lbl_res_summary)
        q_top.append(self.lbl_voted_badge)
        q_card.append(q_top)

        self.pb_quorum = Gtk.ProgressBar(fraction=0.0)
        self.lbl_quorum = Gtk.Label(label="Checking AVW quorum progress...", xalign=0, wrap=True)
        self.lbl_quorum.add_css_class("muted")
        q_card.append(self.pb_quorum)
        q_card.append(self.lbl_quorum)
        root.append(q_card)

        sc = Gtk.ScrolledWindow(vexpand=True)
        self.choices_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        sc.set_child(self.choices_box)
        root.append(sc)

        self._build_choice_rows(None)

        self.lbl_msg = Gtk.Label(label="", xalign=0, wrap=True, visible=False)
        root.append(self.lbl_msg)

        lock_state = self._summary.get("lock_state", "locked")
        if lock_state in ("locked", "staking"):
            lbl_w = Gtk.Label(
                label="Note: Voting requires a fully unlocked wallet (not Locked / Staking Only) and a tiny tx fee.",
                xalign=0,
                wrap=True,
            )
            lbl_w.add_css_class("status-warn")
            root.append(lbl_w)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_close = Gtk.Button(label="Close")
        btn_close.connect("clicked", lambda *_: self.close())
        self.btn_vote = Gtk.Button(label="🗳 Cast Vote")
        self.btn_vote.add_css_class("suggested-action")
        self.btn_vote.connect("clicked", self._on_vote_clicked)
        btn_row.append(btn_close)
        btn_row.append(self.btn_vote)
        root.append(btn_row)

        self._load_results_async()

    def _build_choice_rows(self, results):
        clear_box(self.choices_box)
        self._choice_widgets = []
        is_multi = bool(self._poll.get("is_multi"))
        resp_by_id = {}
        tot_w = 0.0
        if isinstance(results, dict):
            tot_w = float(results.get("total_weight") or 0.0)
            for item in (results.get("responses") or []):
                if isinstance(item, dict):
                    resp_by_id[int(item.get("id") or 0)] = item

        group_head = None
        for ch in (self._poll.get("choices") or []):
            cid = int(ch.get("id") or 0)
            clabel = ch.get("label") or f"Choice {cid}"
            r_info = resp_by_id.get(cid, {})
            votes = int(r_info.get("votes") or 0)
            w_val = float(r_info.get("weight") or 0.0)
            pct = (w_val / tot_w * 100.0) if tot_w > 0 else 0.0

            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            card.add_css_class("wallet-subcard")
            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            chk = Gtk.CheckButton(label=f"[{cid}] {clabel}", hexpand=True)
            if not is_multi:
                if group_head is None:
                    group_head = chk
                else:
                    chk.set_group(group_head)
            lbl_v = Gtk.Label(label=f"{votes} vote(s)  •  {pct:.1f}%", xalign=1)
            lbl_v.add_css_class("muted")
            top.append(chk)
            top.append(lbl_v)
            card.append(top)

            pb = Gtk.ProgressBar(fraction=max(0.0, min(1.0, pct / 100.0)))
            card.append(pb)
            self.choices_box.append(card)
            self._choice_widgets.append((cid, clabel, chk))

    def _load_results_async(self):
        def _worker():
            res, err = gridcoin_rpc.get_poll_results(self._node_cfg, self._poll.get("id"))
            GLib.idle_add(self._on_results, res, err)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_results(self, res, err):
        from core import poll_utils

        if err or not isinstance(res, dict):
            self.lbl_res_summary.set_text(err or "Could not load poll results.")
            return False
        expired = bool(res.get("poll_expired"))
        votes = int(res.get("votes") or 0)
        avw = res.get("vote_percent_avw")
        validated = res.get("poll_results_validated")
        avw_txt = f"  •  AVW: {float(avw):.1f}%" if avw is not None else ""
        top = res.get("top_choice") or "-"
        st = "Finished" if expired else "Active"
        self.lbl_res_summary.set_text(f"Status: {st}  •  Total Votes: {votes}{avw_txt}  •  Leading: {top}")

        q_info = poll_utils.assess_poll_quorum(self._poll.get("poll_type", ""), avw, validated=validated, expired=expired)
        self.pb_quorum.set_fraction(float(q_info["progress_fraction"]))
        for c in ("muted", "status-ok", "status-warn", "status-err"):
            self.lbl_quorum.remove_css_class(c)
        q_css = {"ok": "status-ok", "warn": "status-warn", "err": "status-err"}.get(q_info["severity"], "muted")
        self.lbl_quorum.add_css_class(q_css)
        self.lbl_quorum.set_text(q_info["status_label"])

        v_info = poll_utils.detect_poll_voted(self._node_cfg, self._poll.get("id"), results=res)
        if v_info["voted"]:
            self.lbl_voted_badge.set_visible(True)

        if expired:
            self.btn_vote.set_sensitive(False)
            self.btn_vote.set_tooltip_text("This poll has ended")
        self._build_choice_rows(res)
        return False

    def _set_msg(self, text, is_err=False):
        for c in ("status-ok", "status-err"):
            self.lbl_msg.remove_css_class(c)
        self.lbl_msg.add_css_class("status-err" if is_err else "status-ok")
        self.lbl_msg.set_text(text)
        self.lbl_msg.set_visible(True)

    def _on_vote_clicked(self, *_):
        if self._busy:
            return
        picked = [(cid, lbl) for cid, lbl, chk in self._choice_widgets if chk.get_active()]
        if not picked:
            self._set_msg("Please select at least one choice.", is_err=True)
            return

        dlg = Gtk.Window(title="Confirm Poll Vote", transient_for=self, modal=True, default_width=460)
        dlg.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(dlg, self)
        _attach_escape(dlg)
        b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(b, f"set_margin_{m}")(16)
        dlg.set_child(b)

        choice_str = "\n".join(f"  • [{cid}] {lbl}" for cid, lbl in picked)
        b.append(Gtk.Label(label=f"Cast vote on '{self._poll.get('title', '')}'?\n\n{choice_str}", xalign=0, wrap=True))
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_no = Gtk.Button(label="Cancel")
        btn_no.connect("clicked", lambda *_: dlg.close())
        btn_yes = Gtk.Button(label="Confirm Vote")
        btn_yes.add_css_class("suggested-action")

        def _do(*_):
            dlg.close()
            self._submit_vote([cid for cid, _ in picked])

        btn_yes.connect("clicked", _do)
        row.append(btn_no)
        row.append(btn_yes)
        b.append(row)
        dlg.present()

    def _submit_vote(self, choice_ids):
        self._busy = True
        self.btn_vote.set_sensitive(False)
        self._set_msg("Submitting vote to network...", is_err=False)

        def _worker():
            ok, res = gridcoin_rpc.vote_poll(self._node_cfg, self._poll.get("id"), choice_ids)
            GLib.idle_add(self._after_vote, ok, res)

        threading.Thread(target=_worker, daemon=True).start()

    def _after_vote(self, ok, res):
        self._busy = False
        self.btn_vote.set_sensitive(True)
        if ok:
            self._set_msg("Vote submitted successfully!", is_err=False)
            self._load_results_async()
            if self._on_voted:
                self._on_voted("Poll vote submitted")
        else:
            self._set_msg(str(res), is_err=True)
        return False


class PollsPanel(Gtk.Box):
    """Tab 5: Active / Finished Gridcoin Network Polls with inline Vote, Create & Inspect buttons."""

    def __init__(self, on_vote=None, on_inspect=None, on_filter_changed=None, on_create=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        self._on_vote = on_vote
        self._on_inspect = on_inspect
        self._on_filter_changed = on_filter_changed
        self._on_create = on_create

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.chk_finished = Gtk.CheckButton(label="Include Finished Polls")
        self.chk_finished.connect("toggled", self._on_toggle)
        self.lbl_count = Gtk.Label(label="", xalign=1, hexpand=True)
        self.lbl_count.add_css_class("muted")
        btn_new = Gtk.Button(label="➕ Create Poll")
        btn_new.add_css_class("mini-btn")
        btn_new.set_tooltip_text("Create a new Gridcoin network poll via `addpoll` (N)")
        btn_new.connect("clicked", lambda *_: self._on_create() if self._on_create else None)
        bar.append(self.chk_finished)
        bar.append(self.lbl_count)
        bar.append(btn_new)
        self.append(bar)

        self._columns = [
            ("TITLE", 0.0, 220, True),
            ("RESULT / QUORUM", 0.0, 185, False),
            ("TYPE", 0.0, 92, False),
            ("VOTES", 1.0, 56, False),
            ("TIME LEFT", 0.0, 128, False),
        ]
        self._size_groups = [Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL) for _ in self._columns]
        self._act_group = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)

        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        hdr.add_css_class("table-header-row")
        for idx, (title, xalign, min_w, hexp) in enumerate(self._columns):
            lbl = _make_cell(title, xalign=xalign, css="muted", hexpand=hexp, min_width=min_w)
            self._size_groups[idx].add_widget(lbl)
            hdr.append(lbl)
        sp = Gtk.Label(label="")
        sp.set_size_request(100, -1)
        self._act_group.add_widget(sp)
        hdr.append(sp)
        self.append(hdr)
        self.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        sc = Gtk.ScrolledWindow(vexpand=True)
        self.rows_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        sc.set_child(self.rows_box)
        self.append(sc)

    def _on_toggle(self, chk):
        if self._on_filter_changed:
            self._on_filter_changed(bool(chk.get_active()))

    def show_finished(self):
        return bool(self.chk_finished.get_active())

    def update(self, polls):
        clear_box(self.rows_box)
        items = list(polls or [])
        self.lbl_count.set_text(f"{len(items)} poll(s)")
        if not items:
            lbl = Gtk.Label(
                label="No active polls right now (check 'Include Finished Polls' to view past polls).",
                xalign=0,
            )
            lbl.add_css_class("muted")
            lbl.set_margin_top(10)
            lbl.set_margin_start(6)
            self.rows_box.append(lbl)
            return

        for idx, p in enumerate(items):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.add_css_class("table-row")
            if idx % 2 == 1:
                row.add_css_class("table-row-alt")

            expired = bool(p.get("expired"))
            res_txt = p.get("result_summary") or ("Finished" if expired else "Active")
            if p.get("voted"):
                res_txt = f"✓ Voted • {res_txt}"
            q_info = p.get("quorum") if isinstance(p.get("quorum"), dict) else {}
            q_tip = q_info.get("status_label") or res_txt
            if expired:
                res_css = "status-warn" if p.get("validated") is False else ("status-ok" if p.get("top_choice") else "muted")
            else:
                res_css = "status-ok" if p.get("voted") or q_info.get("quorum_met") is True else "accent"

            cd_short = p.get("countdown_short") or (p.get("expiration") or "-")
            cd_sev = p.get("countdown_severity") or "muted"
            cd_css = ("status-err", "mono") if cd_sev == "err" else (("status-warn", "mono") if cd_sev == "warn" else ("muted", "mono"))
            cd_tip = f"{p.get('countdown_detail') or cd_short} ({p.get('expiration') or '-'})"

            specs = [
                (p.get("title") or "-", "muted" if expired else "accent", p.get("question") or p.get("title")),
                (res_txt, res_css, q_tip),
                (p.get("poll_type") or "-", "muted", p.get("response_type")),
                (str(p.get("votes", 0)), "mono", None),
                (cd_short, cd_css, cd_tip),
            ]
            for c_i, (txt, css, tip) in enumerate(specs):
                _t, xal, min_w, hexp = self._columns[c_i]
                lbl = _make_cell(txt, xalign=xal, css=css, ellipsize=hexp, hexpand=hexp, min_width=min_w, tooltip=tip)
                self._size_groups[c_i].add_widget(lbl)
                row.append(lbl)

            act = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            btn_v = Gtk.Button(label="📊 Results" if expired else "🗳 Vote")
            btn_v.add_css_class("mini-btn")
            btn_v.set_tooltip_text("View final poll results" if expired else "View live results & cast vote")
            btn_v.connect("clicked", lambda _b, item=p: self._on_vote(item) if self._on_vote else None)
            btn_i = Gtk.Button(label="ℹ")
            btn_i.add_css_class("mini-btn")
            btn_i.set_tooltip_text("Inspect raw poll JSON")
            btn_i.connect("clicked", lambda _b, item=p: self._on_inspect(item) if self._on_inspect else None)
            act.append(btn_v)
            act.append(btn_i)
            self._act_group.add_widget(act)
            row.append(act)
            self.rows_box.append(row)
