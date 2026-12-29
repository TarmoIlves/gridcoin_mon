"""GTK 4 dialogs: Detail Inspector, SSH Secret Prompt, Help, and About."""

import json
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk

from core.help_text import SHORTCUT_SECTIONS
from core.version import APP_AUTHOR, APP_DESCRIPTION, APP_LICENSE, APP_NAME, APP_VERSION, REPO_URL, get_about_info, open_url
from gui.gtk_theme import scale_dialog_size, style_dialog_window


def _attach_escape_close(win):
    kc = Gtk.EventControllerKey()
    kc.connect("key-pressed", lambda _c, kv, _kc, _st: (win.close(), True)[1] if kv == Gdk.KEY_Escape else False)
    win.add_controller(kc)


class DetailInspectorDialog(Gtk.Window):
    """Inspect a Block, Transaction, or Peer with clean summary fields + raw JSON."""

    def __init__(self, parent, title, summary_pairs, raw_obj, extra_actions=None):
        w, h = scale_dialog_size(parent, 760, 560)
        super().__init__(title=title, transient_for=parent, modal=True, default_width=w, default_height=h)
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape_close(self)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(16)
        self.set_child(root)

        nb = Gtk.Notebook(vexpand=True)
        root.append(nb)

        # Tab 1: Structured fields
        sc_sum = Gtk.ScrolledWindow(vexpand=True)
        grid = Gtk.Grid(column_spacing=16, row_spacing=6)
        for m in ("top", "bottom", "start", "end"):
            getattr(grid, f"set_margin_{m}")(12)
        for r_idx, (k, v) in enumerate(summary_pairs):
            lk = Gtk.Label(label=f"{k}:", xalign=0)
            lk.add_css_class("muted")
            lv = Gtk.Label(label=str(v), xalign=0, selectable=True, wrap=True, hexpand=True)
            lv.add_css_class("mono")
            grid.attach(lk, 0, r_idx, 1, 1)
            grid.attach(lv, 1, r_idx, 1, 1)
        sc_sum.set_child(grid)
        nb.append_page(sc_sum, Gtk.Label(label="Details"))

        # Tab 2: Raw JSON
        raw_text = json.dumps(raw_obj, indent=2, default=str)
        sc_raw = Gtk.ScrolledWindow(vexpand=True)
        tv = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        tv.add_css_class("log-view")
        tv.get_buffer().set_text(raw_text)
        sc_raw.set_child(tv)
        nb.append_page(sc_raw, Gtk.Label(label="Raw JSON"))

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        for act_lbl, act_cb in (extra_actions or ()):
            btn_act = Gtk.Button(label=act_lbl)
            btn_act.connect("clicked", lambda _b, cb=act_cb: cb(self))
            btn_row.append(btn_act)
        btn_row.append(Gtk.Box(hexpand=True))
        btn_copy = Gtk.Button(label="📋 Copy JSON")
        btn_copy.connect("clicked", lambda *_: self._copy_json(raw_text))
        btn_close = Gtk.Button(label="Close")
        btn_close.add_css_class("suggested-action")
        btn_close.connect("clicked", lambda *_: self.close())
        btn_row.append(btn_copy)
        btn_row.append(btn_close)
        root.append(btn_row)

    def _copy_json(self, text):
        disp = Gdk.Display.get_default()
        if disp is not None:
            disp.get_clipboard().set(text)


class SshSecretDialog(Gtk.Window):
    """Memory-only SSH password / key passphrase prompt (never saved to disk)."""

    def __init__(self, parent, node_cfg, on_submit):
        w, _ = scale_dialog_size(parent, 480, -1)
        super().__init__(title="SSH Authentication", transient_for=parent, modal=True, default_width=w)
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape_close(self)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{m}")(16)
        self.set_child(box)

        user = node_cfg.get("ssh_user") or "(current user)"
        host = node_cfg.get("host") or ""
        lbl = Gtk.Label(
            label=(
                f"Enter SSH key passphrase or password for {user}@{host}.\n"
                "Stored strictly in memory for this session only (never written to disk)."
            ),
            xalign=0,
            wrap=True,
        )
        box.append(lbl)

        self.entry = Gtk.PasswordEntry(show_peek_icon=True)
        self.entry.set_property("placeholder-text", "SSH passphrase or password")
        box.append(self.entry)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_cancel = Gtk.Button(label="Cancel")
        btn_cancel.connect("clicked", lambda *_: self.close())
        btn_ok = Gtk.Button(label="Connect")
        btn_ok.add_css_class("suggested-action")

        def _submit(*_):
            sec = self.entry.get_text()
            if sec:
                on_submit(sec)
                self.close()

        self.entry.connect("activate", _submit)
        btn_ok.connect("clicked", _submit)
        btn_row.append(btn_cancel)
        btn_row.append(btn_ok)
        box.append(btn_row)


class HelpDialog(Gtk.Window):
    def __init__(self, parent):
        w, h = scale_dialog_size(parent, 680, 500)
        super().__init__(title="Help & Keyboard Shortcuts", transient_for=parent, modal=True, default_width=w, default_height=h)
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape_close(self)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(16)
        self.set_child(root)

        sc = Gtk.ScrolledWindow(vexpand=True)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for title, items in SHORTCUT_SECTIONS:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            card.add_css_class("card-box")
            lh = Gtk.Label(label=title.upper(), xalign=0)
            lh.add_css_class("section-title")
            card.append(lh)
            grid = Gtk.Grid(column_spacing=18, row_spacing=4)
            for idx, (k, desc) in enumerate(items):
                lk = Gtk.Label(label=k, xalign=0)
                lk.add_css_class("accent")
                lk.add_css_class("mono")
                ld = Gtk.Label(label=desc, xalign=0, wrap=True, hexpand=True)
                grid.attach(lk, 0, idx, 1, 1)
                grid.attach(ld, 1, idx, 1, 1)
            card.append(grid)
            content.append(card)
        sc.set_child(content)
        root.append(sc)

        btn_close = Gtk.Button(label="Close", halign=Gtk.Align.END)
        btn_close.add_css_class("suggested-action")
        btn_close.connect("clicked", lambda *_: self.close())
        root.append(btn_close)


class AboutDialog(Gtk.Window):
    def __init__(self, parent):
        w, _ = scale_dialog_size(parent, 520, -1)
        super().__init__(title=f"About {APP_NAME}", transient_for=parent, modal=True, default_width=w)
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        _attach_escape_close(self)

        gtk_ver = f"GTK {Gtk.get_major_version()}.{Gtk.get_minor_version()}.{Gtk.get_micro_version()}"
        info = get_about_info(extra_runtime=gtk_ver)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for m in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{m}")(20)
        self.set_child(box)

        hdr_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        try:
            import os as _os
            from gui.gtk_tray import ICON_SVG_PATH
            if _os.path.isfile(ICON_SVG_PATH):
                img = Gtk.Image.new_from_file(ICON_SVG_PATH)
            else:
                img = Gtk.Image.new_from_icon_name("gridcoin-mon")
            img.set_pixel_size(34)
            hdr_row.append(img)
        except Exception:
            pass
        lt = Gtk.Label(label=f"{APP_NAME}  v{APP_VERSION}", xalign=0)
        lt.add_css_class("metric-big")
        hdr_row.append(lt)
        ld = Gtk.Label(label=APP_DESCRIPTION, xalign=0, wrap=True)
        lr = Gtk.Label(label=info["runtime_summary"], xalign=0, wrap=True)
        lr.add_css_class("muted")
        la = Gtk.Label(label=f"Author: {APP_AUTHOR}  •  {APP_LICENSE}", xalign=0)
        la.add_css_class("muted")

        for w_item in (hdr_row, ld, lr, la):
            box.append(w_item)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        btn_repo = Gtk.Button(label="GitHub Repo")
        btn_repo.connect("clicked", lambda *_: open_url(REPO_URL))
        btn_close = Gtk.Button(label="Close")
        btn_close.add_css_class("suggested-action")
        btn_close.connect("clicked", lambda *_: self.close())
        btn_row.append(btn_repo)
        btn_row.append(btn_close)
        box.append(btn_row)
