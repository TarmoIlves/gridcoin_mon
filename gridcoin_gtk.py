#!/usr/bin/env python3
import os
import sys
import tempfile
import traceback


def _configure_windows_runtime():
    """Configure bundled GTK 4 paths and safe default Cairo renderer on Windows."""
    if sys.platform != "win32":
        return

    override = (os.environ.get("GRIDCOIN_MON_RENDERER") or "").strip()
    if override:
        os.environ["GSK_RENDERER"] = override
    else:
        os.environ.setdefault("GSK_RENDERER", "cairo")

    base_dir = getattr(sys, "_MEIPASS", None)
    if base_dir and os.path.isdir(base_dir):
        add_dll = getattr(os, "add_dll_directory", None)
        if callable(add_dll):
            try:
                add_dll(base_dir)
            except OSError:
                pass

        typelibs = os.path.join(base_dir, "lib", "girepository-1.0")
        if os.path.isdir(typelibs):
            existing_gi = os.environ.get("GI_TYPELIB_PATH", "")
            os.environ["GI_TYPELIB_PATH"] = f"{typelibs};{existing_gi}" if existing_gi else typelibs

        schemas = os.path.join(base_dir, "share", "glib-2.0", "schemas")
        if os.path.isdir(schemas):
            os.environ.setdefault("GSETTINGS_SCHEMA_DIR", schemas)

        share_dir = os.path.join(base_dir, "share")
        if os.path.isdir(share_dir):
            os.environ.setdefault("GTK_DATA_PREFIX", base_dir)
            existing_xdg = os.environ.get("XDG_DATA_DIRS", "")
            os.environ["XDG_DATA_DIRS"] = f"{share_dir};{existing_xdg}" if existing_xdg else share_dir

        loaders_dir = os.path.join(base_dir, "lib", "gdk-pixbuf-2.0", "2.10.0", "loaders")
        if os.path.isdir(loaders_dir):
            os.environ.setdefault("GDK_PIXBUF_MODULEDIR", loaders_dir)
            if callable(add_dll):
                try:
                    add_dll(loaders_dir)
                except OSError:
                    pass

        loaders_cache = os.path.join(base_dir, "lib", "gdk-pixbuf-2.0", "2.10.0", "loaders.cache")
        if os.path.isfile(loaders_cache):
            try:
                with open(loaders_cache, "r", encoding="utf-8", errors="ignore") as f:
                    raw = f.read()
                prefix_fwd = base_dir.replace("\\", "/").rstrip("/")
                resolved = raw.replace(
                    '"lib/gdk-pixbuf-2.0/2.10.0/loaders/',
                    f'"{prefix_fwd}/lib/gdk-pixbuf-2.0/2.10.0/loaders/',
                )
                rt_cache = os.path.join(tempfile.gettempdir(), "gridcoin_mon_loaders.cache")
                with open(rt_cache, "w", encoding="utf-8", newline="\n") as f:
                    f.write(resolved)
                os.environ["GDK_PIXBUF_MODULE_FILE"] = rt_cache
            except OSError:
                os.environ.setdefault("GDK_PIXBUF_MODULE_FILE", loaders_cache)

        font_cfg = os.path.join(base_dir, "etc", "fonts")
        if os.path.isdir(font_cfg):
            os.environ.setdefault("FONTCONFIG_PATH", font_cfg)

        ca_dir = os.path.join(base_dir, "etc", "ssl", "certs")
        for ca_name in ("ca-bundle.crt", "cert.pem"):
            ca_file = os.path.join(ca_dir, ca_name)
            if os.path.isfile(ca_file):
                os.environ.setdefault("SSL_CERT_FILE", ca_file)
                break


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
        from core.version import APP_VERSION, create_ssl_context
        from gui.gtk_window import GridcoinMonitorWindow

        assert GridcoinMonitorWindow is not None
        assert config_manager and gridcoin_rpc and ssh_remote and ssh_tunnel
        ssl_ctx = create_ssl_context()
        ca_count = int((ssl_ctx.cert_store_stats() or {}).get("x509_ca", 0))
        lines.append(f"GRIDCOIN_MON_VERSION={APP_VERSION}")
        lines.append(f"GTK={Gtk.get_major_version()}.{Gtk.get_minor_version()}.{Gtk.get_micro_version()}")
        lines.append(f"SSL_CA_COUNT={ca_count}")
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
    _configure_windows_runtime()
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
