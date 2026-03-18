"""
ui/theme.py
-----------
Aurora Purple Theme Engine — dark and light palettes.

Single source of truth for every color used in the application.
Import and instantiate once; the DashboardWindow holds a reference.

Usage::

    from ui.theme import Theme
    T = Theme(mode="dark")      # or "light"
    T.apply()                   # calls ctk.set_appearance_mode()
    T.toggle()                  # flip dark ↔ light, re-apply
    print(T.bg)                 # "#0D0B1E"
"""

from __future__ import annotations
import customtkinter as ctk


class Theme:
    """
    Aurora Purple Theme.

    Attributes (all hex strings)
    ----------------------------
    bg            Main window background
    sidebar       Left sidebar background
    card          Glass card background
    card_border   Glass card border
    card_hover    Card hover highlight
    primary       Primary accent (aurora violet)
    secondary     Secondary accent (deep violet)
    tertiary      Tertiary accent (aurora purple-pink)
    text          Primary text
    muted         Secondary / muted text
    green         Success / positive (aurora teal-green)
    orange        Warning / moderate (aurora amber)
    red           Error / danger (aurora red)
    blue          Info / cool (aurora cyan-blue)
    pink          Aurora magenta
    surface       Slightly lighter than card (input bg)
    surface_dark  Slightly darker (nested containers)
    """

    # ── DARK AURORA ──────────────────────────────────────────────────────────
    _DARK = {
        "bg":           "#0D0B1E",
        "sidebar":      "#110E27",
        "card":         "#1C1730",
        "card_border":  "#2D2650",
        "card_hover":   "#251F40",
        "primary":      "#8B5CF6",
        "secondary":    "#7C3AED",
        "tertiary":     "#A855F7",
        "text":         "#F0EEFF",
        "muted":        "#9892B8",
        "green":        "#34D399",
        "orange":       "#F59E0B",
        "red":          "#F87171",
        "blue":         "#60A5FA",
        "pink":         "#E879F9",
        "surface":      "#221C3A",
        "surface_dark": "#160F2D",
        "ctk_mode":     "dark",
    }

    # ── LIGHT AURORA ─────────────────────────────────────────────────────────
    _LIGHT = {
        "bg":           "#F5F3FF",
        "sidebar":      "#EDE8FF",
        "card":         "#FFFFFF",
        "card_border":  "#D8D0F5",
        "card_hover":   "#F0EBFF",
        "primary":      "#7C3AED",
        "secondary":    "#6D28D9",
        "tertiary":     "#9333EA",
        "text":         "#1A0E3D",
        "muted":        "#6B5E8C",
        "green":        "#059669",
        "orange":       "#D97706",
        "red":          "#DC2626",
        "blue":         "#2563EB",
        "pink":         "#C026D3",
        "surface":      "#FAF8FF",
        "surface_dark": "#EDE8FF",
        "ctk_mode":     "light",
    }

    def __init__(self, mode: str = "dark") -> None:
        self._mode = mode.lower()
        self._load()

    # ── load palette ─────────────────────────────────────────────────────────

    def _load(self) -> None:
        palette = self._DARK if self._mode == "dark" else self._LIGHT
        for k, v in palette.items():
            setattr(self, k, v)
        self.mode = self._mode

    # ── switch ────────────────────────────────────────────────────────────────

    def apply(self) -> None:
        """Apply customtkinter appearance mode."""
        ctk.set_appearance_mode(self.ctk_mode)  # type: ignore[attr-defined]

    def toggle(self) -> None:
        """Flip between dark and light, reload palette, apply."""
        self._mode = "light" if self._mode == "dark" else "dark"
        self._load()
        self.apply()

    def set_mode(self, mode: str) -> None:
        """Set a specific mode ('dark' or 'light')."""
        self._mode = mode.lower()
        self._load()
        self.apply()

    def is_dark(self) -> bool:
        return self._mode == "dark"

    # ── named shortcuts ───────────────────────────────────────────────────────

    @property
    def urgency_color(self) -> dict:
        """Map urgency level 1-5 → color string."""
        return {
            1: self.green,
            2: self.green,
            3: self.orange,
            4: self.red,
            5: self.red,
        }

    @property
    def stress_color(self) -> dict:
        return {
            "low":    self.green,
            "medium": self.orange,
            "high":   self.red,
        }

    def __repr__(self) -> str:
        return f"Theme(mode={self._mode!r})"
