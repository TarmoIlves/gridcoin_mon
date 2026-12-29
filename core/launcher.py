"""Unified CLI launcher (`gridcoin-mon`) that selects GTK 4 on desktop or Terminal TUI on headless/TTY."""

import importlib.util
import os
import sys

from core.version import APP_NAME, APP_VERSION


def _has_display(env=None, platform_name=None):
    plat = platform_name or sys.platform
    if plat in ("win32", "darwin"):
        return True
    env_map = os.environ if env is None else env
    return bool((env_map.get("DISPLAY") or "").strip() or (env_map.get("WAYLAND_DISPLAY") or "").strip())


def _has_gtk4():
    if importlib.util.find_spec("gi") is None:
        return False
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        return True
    except (ImportError, ValueError):
        return False


def select_frontend(argv=None, env=None, platform_name=None, gtk_available=None):
    """Return ('gtk' | 'tui' | 'version' | 'help', remaining_args)."""
    args = list(sys.argv[1:] if argv is None else argv)
    if "--version" in args or "-V" in args:
        return "version", []
    if "--help" in args or "-h" in args:
        return "help", []

    force_tui = False
    force_gtk = False
    rest = []
    for a in args:
        if a in ("--tui", "--cli", "--terminal"):
            force_tui = True
        elif a in ("--gtk", "--gui"):
            force_gtk = True
        else:
            rest.append(a)

    if force_tui:
        return "tui", rest
    if force_gtk:
        return "gtk", rest

    has_disp = _has_display(env=env, platform_name=platform_name)
    has_gtk = _has_gtk4() if gtk_available is None else bool(gtk_available)
    if has_disp and has_gtk:
        return "gtk", rest
    return "tui", rest


def _print_help():
    print(
        f"{APP_NAME} v{APP_VERSION}\n\n"
        "Usage: gridcoin-mon [--gtk | --tui] [--demo] [--version | --help]\n\n"
        "  (default)       Launch GTK 4 GUI when a desktop display & GTK 4 are available,\n"
        "                  otherwise fall back automatically to the Terminal TUI.\n"
        "  --gtk, --gui    Launch the GTK 4 desktop interface (same as `gridcoin-gtk`).\n"
        "  --tui, --cli    Launch the interactive Terminal TUI (same as `gridcoin-watch`).\n"
        "  --demo          Launch offline synthetic demo mode (zero network/SSH/disk I/O,\n"
        "                  safe for public screenshots and UI previews).\n"
        "  -V, --version   Show version and exit.\n"
        "  -h, --help      Show this help message and exit."
    )


def main(argv=None):
    mode, rest = select_frontend(argv=argv)
    if mode == "version":
        print(f"{APP_NAME} {APP_VERSION}")
        return 0
    if mode == "help":
        _print_help()
        return 0

    sys.argv = [sys.argv[0]] + rest
    if mode == "gtk":
        import gridcoin_gtk
        return gridcoin_gtk.main()

    import gridcoin_watch
    return gridcoin_watch.main()


if __name__ == "__main__":
    raise SystemExit(main())
