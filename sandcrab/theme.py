"""SandCrab visual theme — dark shell with coral / sand accents."""

from __future__ import annotations

import customtkinter as ctk

# Palette
BG_DARK = "#0d1117"
BG_PANEL = "#161b22"
BG_CARD = "#1c2333"
BG_HOVER = "#243044"
BORDER = "#30363d"
CORAL = "#ff6b4a"
CORAL_DIM = "#c44f35"
SAND = "#e8c49a"
TEAL = "#3d coa"
ACCENT = "#ff7a5c"
TEXT = "#e6edf3"
TEXT_MUTED = "#8b949e"
SUCCESS = "#3fb950"
WARNING = "#d29922"
DANGER = "#f85149"
INFO = "#58a6ff"

# Fix accidental space in TEAL
TEAL = "#3dc9a0"


def apply_theme() -> None:
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("dark-blue")


FONTS = {
    "title": ("Segoe UI Semibold", 22),
    "heading": ("Segoe UI Semibold", 16),
    "body": ("Segoe UI", 13),
    "small": ("Segoe UI", 11),
    "mono": ("Cascadia Mono", 12),
    "mono_sm": ("Consolas", 11),
    "stat": ("Segoe UI Semibold", 18),
    "stat_lg": ("Segoe UI Semibold", 28),
}
