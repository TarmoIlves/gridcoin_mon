"""Shared color theme presets for GTK 4 and Terminal TUI."""

DEFAULT_THEME_NAME = "Gridcoin"
DEFAULT_BG_HEX = "#160d29"
DEFAULT_ACCENT_HEX = "#b08cff"

PRESET_THEMES = {
    # Official Gridcoin brand-inspired dark palette (Pigment Indigo canvas + Portage violet accent)
    "Gridcoin": {"bg_hex": DEFAULT_BG_HEX, "accent_hex": DEFAULT_ACCENT_HEX},
    "Xed Cobalt": {"bg_hex": "#001b33", "accent_hex": "#00d7ff"},
    "Dracula": {"bg_hex": "#282a36", "accent_hex": "#ff79c6"},
    "Nord": {"bg_hex": "#2e3440", "accent_hex": "#88c0d0"},
    "Gruvbox Dark": {"bg_hex": "#282828", "accent_hex": "#fabd2f"},
    "Matrix": {"bg_hex": "#0d1117", "accent_hex": "#3fb950"},
}


def resolve_theme(cfg):
    """Return active theme dict, falling back safely to the official Gridcoin theme."""
    th = cfg.get("theme", {}) if isinstance(cfg, dict) else {}
    preset = th.get("preset", DEFAULT_THEME_NAME)
    if preset in PRESET_THEMES:
        return PRESET_THEMES[preset]
    if preset == "Custom" and th.get("bg_hex"):
        return {
            "bg_hex": th.get("bg_hex", DEFAULT_BG_HEX),
            "accent_hex": th.get("accent_hex", DEFAULT_ACCENT_HEX),
        }
    return PRESET_THEMES[DEFAULT_THEME_NAME]


def hex_to_rgb(hex_color, fallback=(22, 13, 41)):
    if not isinstance(hex_color, str):
        return fallback
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return fallback
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        return fallback
