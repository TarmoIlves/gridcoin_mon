"""Interactive JSON-RPC Console dialog for GTK 4 (strict secret redaction)."""

import threading
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk

from core import rpc_console
from gui.gtk_theme import scale_dialog_size, style_dialog_window


class RpcConsoleDialog(Gtk.Window):
    """Non-blocking JSON-RPC console with quick commands and redacted ↑/↓ history."""

    def __init__(self, parent, node_cfg, is_testnet=False):
        w, h = scale_dialog_size(parent, 860, 580)
        node_name = (node_cfg or {}).get("name") or (node_cfg or {}).get("host") or "Node"
        net_tag = " [TESTNET]" if is_testnet or (node_cfg or {}).get("network") == "testnet" else ""
        super().__init__(
            title=f"RPC Console — {node_name}{net_tag}",
            transient_for=parent,
            modal=False,
            default_width=w,
            default_height=h,
        )
        self.set_titlebar(Gtk.HeaderBar())
        style_dialog_window(self, parent)
        self._node_cfg = dict(node_cfg or {})
        self._busy = False
        self._history = []
        self._hist_pos = 0

        kc = Gtk.EventControllerKey()
        kc.connect("key-pressed", lambda _c, kv, _kc, _st: (self.close(), True)[1] if kv == Gdk.KEY_Escape else False)
        self.add_controller(kc)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for m in ("top", "bottom", "start", "end"):
            getattr(root, f"set_margin_{m}")(14)
        self.set_child(root)

        hdr = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl_info = Gtk.Label(
            label="Enter Gridcoin JSON-RPC commands (e.g. help, getinfo, getblock \"<hash>\"). Sensitive arguments are redacted from history.",
            xalign=0,
            hexpand=True,
            wrap=True,
        )
        lbl_info.add_css_class("muted")
        btn_copy = Gtk.Button(label="📋 Copy")
        btn_copy.add_css_class("mini-btn")
        btn_copy.connect("clicked", self._on_copy)
        btn_clear = Gtk.Button(label="Clear")
        btn_clear.add_css_class("mini-btn")
        btn_clear.connect("clicked", self._on_clear)
        for widget in (lbl_info, btn_copy, btn_clear):
            hdr.append(widget)
        root.append(hdr)

        # Quick-command presets
        preset_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        lbl_q = Gtk.Label(label="Quick:", xalign=0)
        lbl_q.add_css_class("muted")
        preset_row.append(lbl_q)
        for cmd in rpc_console.QUICK_COMMANDS:
            btn = Gtk.Button(label=cmd)
            btn.add_css_class("mini-btn")
            btn.connect("clicked", lambda _b, c=cmd: self._run_command(c))
            preset_row.append(btn)
        root.append(preset_row)

        # Output log view
        self.tv = Gtk.TextView(editable=False, cursor_visible=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.tv.add_css_class("log-view")
        self.buf = self.tv.get_buffer()
        self._tag_cmd = self.buf.create_tag("cmd", foreground="#00d7ff", weight=700)
        self._tag_err = self.buf.create_tag("err", foreground="#f87171")
        self._tag_ok = self.buf.create_tag("ok", foreground="#e2e8f0")
        self._tag_muted = self.buf.create_tag("muted", foreground="#8fa6bf")

        self.sc = Gtk.ScrolledWindow(vexpand=True)
        self.sc.set_child(self.tv)
        root.append(self.sc)

        # Command input row
        in_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl_prompt = Gtk.Label(label=">")
        lbl_prompt.add_css_class("accent")
        self.entry = Gtk.Entry(placeholder_text="Type RPC command and press Enter (↑/↓ for history)...", hexpand=True)
        self.entry.connect("activate", lambda *_: self._run_command(self.entry.get_text()))

        ek = Gtk.EventControllerKey()
        ek.connect("key-pressed", self._on_entry_key)
        self.entry.add_controller(ek)

        self.btn_run = Gtk.Button(label="Run")
        self.btn_run.add_css_class("suggested-action")
        self.btn_run.connect("clicked", lambda *_: self._run_command(self.entry.get_text()))
        for widget in (lbl_prompt, self.entry, self.btn_run):
            in_row.append(widget)
        root.append(in_row)

        self._append_text(
            f"Connected RPC Console for {node_name}{net_tag}. Type 'help' to list daemon commands.\n\n",
            self._tag_muted,
        )
        GLib.idle_add(lambda: (self.entry.grab_focus(), False)[1])

    def _append_text(self, text, tag=None):
        end_it = self.buf.get_end_iter()
        if tag is not None:
            self.buf.insert_with_tags(end_it, text, tag)
        else:
            self.buf.insert(end_it, text)
        GLib.idle_add(self._scroll_bottom)

    def _scroll_bottom(self):
        adj = self.sc.get_vadjustment()
        if adj is not None:
            adj.set_value(adj.get_upper())
        return False

    def _on_clear(self, *_):
        self.buf.set_text("")

    def _on_copy(self, *_):
        display = Gdk.Display.get_default()
        if display is None:
            return
        txt = self.buf.get_text(self.buf.get_start_iter(), self.buf.get_end_iter(), False)
        display.get_clipboard().set(txt)

    def _on_entry_key(self, _ctrl, keyval, _keycode, _state):
        if not self._history:
            return False
        if keyval == Gdk.KEY_Up:
            self._hist_pos = max(0, self._hist_pos - 1)
            self.entry.set_text(self._history[self._hist_pos])
            self.entry.set_position(-1)
            return True
        if keyval == Gdk.KEY_Down:
            if self._hist_pos + 1 < len(self._history):
                self._hist_pos += 1
                self.entry.set_text(self._history[self._hist_pos])
            else:
                self._hist_pos = len(self._history)
                self.entry.set_text("")
            self.entry.set_position(-1)
            return True
        return False

    def _run_command(self, raw_cmd):
        cmd_text = (raw_cmd or "").strip()
        if not cmd_text or self._busy:
            return
        self._busy = True
        self.entry.set_text("")
        self.entry.set_sensitive(False)
        self.btn_run.set_sensitive(False)

        safe_hist = rpc_console.format_command_for_history(cmd_text)
        if safe_hist and (not self._history or self._history[-1] != safe_hist):
            self._history.append(safe_hist)
            if len(self._history) > 100:
                self._history = self._history[-100:]
        self._hist_pos = len(self._history)

        self._append_text(f"> {safe_hist}\n", self._tag_cmd)

        def _worker():
            res = rpc_console.execute_rpc_command(self._node_cfg, cmd_text, timeout=12.0)
            GLib.idle_add(self._on_done, res)

        threading.Thread(target=_worker, name="gridcoin-rpc-console", daemon=True).start()

    def _on_done(self, res):
        self._busy = False
        self.entry.set_sensitive(True)
        self.btn_run.set_sensitive(True)
        tag = self._tag_ok if res.get("ok") else self._tag_err
        out = res.get("output") or ""
        self._append_text(out + "\n\n", tag)
        self.entry.grab_focus()
        return False
