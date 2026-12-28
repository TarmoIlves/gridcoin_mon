"""Bottom debug.log viewer panel (matching boinc_mon EventLogPanel UX)."""

import os
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk

from core.gridcoin_rpc import (
    LOG_FILTER_LABELS,
    LOG_FILTER_MODES,
    filter_log_entries,
    format_log_text,
)
from gui.gtk_theme import style_dialog_window


class DebugLogPanel(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, vexpand=True)
        self.add_css_class("card-box")
        self._last_sig = None
        self._filter_mode = "all"
        self._search_query = ""
        self._node_name = "Localhost"
        self._all_entries = []
        self._feedback_timer = None

        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl_m = Gtk.Label(label="DEBUG.LOG", xalign=0)
        lbl_m.add_css_class("section-title")
        self.lbl_count = Gtk.Label(label="", xalign=0, hexpand=True)
        self.lbl_count.add_css_class("muted")
        self.lbl_feedback = Gtk.Label(label="", xalign=1)
        self.lbl_feedback.add_css_class("muted")

        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text("Search debug.log...")
        self.search_entry.set_size_request(200, -1)
        self.search_entry.set_tooltip_text("Filter debug.log lines by keyword")
        self.search_entry.connect("search-changed", self._on_search_changed)

        self.dd_filter = Gtk.DropDown.new_from_strings([LOG_FILTER_LABELS[m] for m in LOG_FILTER_MODES])
        self.dd_filter.set_tooltip_text("Filter debug.log by severity")
        self.dd_filter.connect("notify::selected", self._on_filter_changed)

        self.btn_copy = Gtk.Button(label="📋 Copy")
        self.btn_copy.set_tooltip_text("Copy visible debug.log lines to clipboard")
        self.btn_copy.connect("clicked", self._on_copy_clicked)

        self.btn_save = Gtk.Button(label="💾 Save")
        self.btn_save.set_tooltip_text("Export debug.log lines to a text file")
        self.btn_save.connect("clicked", self._on_save_clicked)

        for w in (lbl_m, self.lbl_count, self.lbl_feedback, self.search_entry, self.dd_filter, self.btn_copy, self.btn_save):
            hdr.append(w)
        self.append(hdr)

        self.scroll = Gtk.ScrolledWindow(vexpand=True)
        self.scroll.set_min_content_height(130)

        self.view = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.view.add_css_class("log-view")
        self.scroll.set_child(self.view)
        self.append(self.scroll)

        buf = self.view.get_buffer()
        self._tags = {
            "time": buf.create_tag("time", foreground="#7f97b0"),
            "error": buf.create_tag("error", foreground="#f87171", weight=700),
            "warn": buf.create_tag("warn", foreground="#facc15"),
            "ok": buf.create_tag("ok", foreground="#4ade80"),
            "info": buf.create_tag("info", foreground="#e2e8f0"),
        }

    def apply_display_lines(self, lines, log_font_pt=12):
        """Show/hide debug.log panel and size viewport height to match configured line count."""
        try:
            n_lines = max(0, int(lines))
        except (TypeError, ValueError):
            n_lines = 8
        if n_lines <= 0:
            self.set_visible(False)
            return
        self.set_visible(True)
        try:
            pt = max(8.0, min(24.0, float(log_font_pt)))
        except (TypeError, ValueError):
            pt = 12.0
        line_px = max(14, int(round(pt * 1.65)))
        target_h = min(460, max(44, n_lines * line_px + 8))
        self.scroll.set_min_content_height(target_h)

    def _visible_entries(self):
        return filter_log_entries(self._all_entries, self._filter_mode, self._search_query)

    def _show_feedback(self, text, is_err=False):
        if self._feedback_timer is not None:
            GLib.source_remove(self._feedback_timer)
            self._feedback_timer = None
        for cls in ("status-err", "status-ok", "muted"):
            self.lbl_feedback.remove_css_class(cls)
        self.lbl_feedback.add_css_class("status-err" if is_err else "status-ok")
        self.lbl_feedback.set_text(text)

        def _clear():
            self._feedback_timer = None
            self.lbl_feedback.set_text("")
            return False

        self._feedback_timer = GLib.timeout_add(3000, _clear)

    def _on_search_changed(self, entry):
        self._search_query = entry.get_text().strip()
        self._last_sig = None
        self.update(self._all_entries)

    def _on_filter_changed(self, *_):
        idx = self.dd_filter.get_selected()
        if 0 <= idx < len(LOG_FILTER_MODES):
            self._filter_mode = LOG_FILTER_MODES[idx]
            self._last_sig = None
            self.update(self._all_entries)

    def _on_copy_clicked(self, *_):
        shown = self._visible_entries()
        if not shown:
            self._show_feedback("Nothing to copy", is_err=True)
            return
        display = Gdk.Display.get_default()
        if display is None:
            self._show_feedback("Clipboard unavailable", is_err=True)
            return
        display.get_clipboard().set(format_log_text(shown))
        self._show_feedback(f"Copied {len(shown)} line(s)")

    def _on_save_clicked(self, *_):
        if not self._all_entries:
            self._show_feedback("No log entries to export", is_err=True)
            return
        shown = self._visible_entries()
        has_filter = self._filter_mode != "all" or bool(self._search_query)
        parent = self.get_root()
        dlg = Gtk.Window(
            title="Export debug.log",
            transient_for=parent if isinstance(parent, Gtk.Window) else None,
            modal=True,
            default_width=520,
        )
        dlg.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(dlg, parent)

        kc = Gtk.EventControllerKey()
        kc.connect("key-pressed", lambda _c, kv, _kc, _st: (dlg.close(), True)[1] if kv == Gdk.KEY_Escape else False)
        dlg.add_controller(kc)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{m}")(16)
        dlg.set_child(box)

        lbl = Gtk.Label(
            label=f"Export debug.log for {self._node_name} ({len(shown)} visible / {len(self._all_entries)} buffered):",
            xalign=0,
            wrap=True,
        )
        box.append(lbl)

        chk_filtered = Gtk.CheckButton(label=f"Export filtered lines only ({len(shown)} line(s))")
        chk_filtered.set_active(has_filter)
        chk_filtered.set_sensitive(has_filter)
        box.append(chk_filtered)

        safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in self._node_name).strip("_") or "node"
        e_path = Gtk.Entry(text=os.path.expanduser(f"~/gridcoin_debug_{safe_name}.log"))
        box.append(e_path)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_cancel = Gtk.Button(label="Cancel")
        btn_cancel.connect("clicked", lambda *_: dlg.close())
        btn_save = Gtk.Button(label="Save")
        btn_save.add_css_class("suggested-action")

        def _do_save(*_):
            out_path = os.path.expanduser(e_path.get_text().strip())
            if not out_path:
                return
            entries = shown if chk_filtered.get_active() else self._all_entries
            try:
                with open(out_path, "w", encoding="utf-8") as f:
                    f.write(format_log_text(entries) + "\n")
                self._show_feedback(f"Saved {len(entries)} line(s)")
                dlg.close()
            except OSError as exc:
                self._show_feedback(f"Save failed: {exc}", is_err=True)

        btn_save.connect("clicked", _do_save)
        btn_row.append(btn_cancel)
        btn_row.append(btn_save)
        box.append(btn_row)
        dlg.present()

    def update(self, entries, node_name=None, log_error=""):
        if node_name:
            self._node_name = node_name
        self._all_entries = list(entries or [])
        shown = self._visible_entries()

        sig = (
            self._filter_mode,
            self._search_query,
            log_error,
            len(shown),
            shown[-1].get("raw") if shown else "",
            shown[0].get("raw") if shown else "",
        )
        if sig == self._last_sig:
            return
        self._last_sig = sig

        if log_error and not self._all_entries:
            self.lbl_count.set_text(f"({log_error})")
        else:
            err_c = sum(1 for e in self._all_entries if e.get("severity") == "error")
            wrn_c = sum(1 for e in self._all_entries if e.get("severity") == "warn")
            meta = f"{len(shown)}/{len(self._all_entries)} lines"
            if err_c or wrn_c:
                meta += f"  •  {err_c} err, {wrn_c} warn"
            self.lbl_count.set_text(meta)

        buf = self.view.get_buffer()
        buf.set_text("")
        if not shown:
            end = buf.get_end_iter()
            msg = log_error or "No debug.log entries available."
            buf.insert_with_tags(end, msg, self._tags["time"])
            return

        for idx, e in enumerate(shown):
            end = buf.get_end_iter()
            if idx > 0:
                buf.insert(end, "\n")
                end = buf.get_end_iter()
            ts = e.get("time") or ""
            sev = e.get("severity") or "info"
            tag_lbl = {"error": "[ERR]", "warn": "[WRN]", "ok": "[OK ]"}.get(sev, "[INF]")
            if ts:
                buf.insert_with_tags(end, f"{ts} ", self._tags["time"])
                end = buf.get_end_iter()
            buf.insert_with_tags(end, f"{tag_lbl} ", self._tags.get(sev, self._tags["info"]))
            end = buf.get_end_iter()
            buf.insert_with_tags(end, e.get("body") or "", self._tags.get(sev, self._tags["info"]))

        # Scroll smoothly to the newest log lines at bottom
        def _scroll_bottom():
            adj = self.scroll.get_vadjustment()
            if adj is not None:
                adj.set_value(adj.get_upper())
            return False

        GLib.idle_add(_scroll_bottom)
