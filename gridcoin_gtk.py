#!/usr/bin/env python3
import os
import sys
import tempfile
import traceback


def _report_startup_error(err_text, out_file=None):
    """Write redacted startup crash log (0600 on POSIX)."""
    safe_text = err_text
    log_path = out_file
    try:
        from core import config_manager
        safe_text = config_manager.redact_secrets(err_text)
        if not log_path:
            config_manager.ensure_private_dir(
                config_manager.CONFIG_DIR, secure=not config_manager.is_portable_mode()
            )
            log_path = os.path.join(config_manager.CONFIG_DIR, "crash.log")
    except Exception:
        if not log_path:
            log_path = os.path.join(tempfile.gettempdir(), "gridcoin_mon_crash.log")
    try:
        with open(log_path, "w", encoding="utf-8") as f:
            f.write(safe_text)
        if sys.platform != "win32":
            try:
                os.chmod(log_path, 0o600)
            except OSError:
                pass
    except OSError:
        pass
    if sys.stderr is not None:
        sys.stderr.write(safe_text + "\n")


def _run_smoke_test(out_file=None):
    lines = []
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk
        from core import config_manager, gridcoin_rpc, ssh_remote, ssh_tunnel
        from core.version import APP_VERSION
        from gui.gtk_window import GridcoinMonitorWindow

        assert GridcoinMonitorWindow is not None
        assert config_manager and gridcoin_rpc and ssh_remote and ssh_tunnel
        lines.append(f"GRIDCOIN_MON_VERSION={APP_VERSION}")
        lines.append(f"GTK={Gtk.get_major_version()}.{Gtk.get_minor_version()}.{Gtk.get_micro_version()}")
        lines.append("SMOKE_TEST=OK")
        msg = "\n".join(lines) + "\n"
        if out_file:
            with open(out_file, "w", encoding="utf-8") as f:
                f.write(msg)
        else:
            sys.stdout.write(msg)
        return 0
    except Exception:
        _report_startup_error(traceback.format_exc(), out_file=out_file)
        return 1


def main():
    args = sys.argv[1:]
    if "--smoke-test" in args:
        out_f = None
        if "--smoke-test-out" in args:
            i = args.index("--smoke-test-out")
            if i + 1 < len(args):
                out_f = args[i + 1]
        return _run_smoke_test(out_file=out_f)

    if "--demo" in args:
        from core import demo_data
        demo_data.enable_demo_mode()

    try:
        import gi
        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk
        from core import gridcoin_rpc, ssh_remote, ssh_tunnel
        from gui.gtk_window import GridcoinMonitorWindow

        class GridcoinMonitorApp(Gtk.Application):
            def __init__(self):
                super().__init__(application_id="org.gridcoin.monitor")
                self._win = None

            def do_activate(self):
                if self._win is None:
                    self._win = GridcoinMonitorWindow(self)
                self._win.present()

        app = GridcoinMonitorApp()
        try:
            return app.run([sys.argv[0]])
        finally:
            gridcoin_rpc.clear_caches()
            ssh_tunnel.close_all_tunnels()
            ssh_remote.close_all_sockets()
    except Exception:
        _report_startup_error(traceback.format_exc())
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
