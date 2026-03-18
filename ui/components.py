"""
ui/components.py
----------------
Theme-aware UI component library — Aurora Purple edition.
All widgets accept an optional `theme` parameter; when omitted
they fall back to aurora-dark defaults.
"""

import customtkinter as ctk
from tkinter import Canvas
from typing import Optional


# ── helpers ───────────────────────────────────────────────────────────────────

def _c(theme, attr: str, fallback: str) -> str:
    """Safely read a color from a Theme object (or use fallback)."""
    if theme is None:
        return fallback
    return getattr(theme, attr, fallback)


# ── components ────────────────────────────────────────────────────────────────

class ModernCard(ctk.CTkFrame):
    """Glassmorphism card with aurora theming."""
    def __init__(self, parent, title="", theme=None,
                 bg_color=None, border_color=None, accent_color=None, **kwargs):

        bg     = bg_color     or _c(theme, "card",        "#1C1730")
        border = border_color or _c(theme, "card_border", "#2D2650")
        accent = accent_color or _c(theme, "primary",     "#8B5CF6")

        super().__init__(parent, fg_color=bg, corner_radius=16,
                         border_width=2, border_color=border, **kwargs)
        self.accent_color = accent
        if title:
            tf = ctk.CTkFrame(self, fg_color="transparent")
            tf.pack(fill="x", padx=20, pady=(15, 10))
            ctk.CTkLabel(tf, text=title, font=("Segoe UI", 14, "bold"),
                         text_color=_c(theme, "text", "#F0EEFF")).pack(anchor="w")

        self.content_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.content_frame.pack(fill="both", expand=True, padx=20, pady=(10, 20))


class AnimatedGauge(ctk.CTkFrame):
    """Circular progress gauge with aurora color."""
    def __init__(self, parent, value=75, label="", color=None, theme=None, **kwargs):
        super().__init__(parent, fg_color="transparent", **kwargs)

        col    = color or _c(theme, "primary", "#8B5CF6")
        bg_col = _c(theme, "bg",        "#0D0B1E")
        card   = _c(theme, "card",       "#1C1730")
        border = _c(theme, "card_border","#2D2650")
        text   = _c(theme, "text",       "#F0EEFF")
        muted  = _c(theme, "muted",      "#9892B8")

        canvas = Canvas(self, width=130, height=130, bg=bg_col,
                        highlightthickness=0, relief="flat")
        canvas.pack()

        bbox = (10, 10, 120, 120)
        canvas.create_oval(bbox, fill=card, outline=border, width=2)
        canvas.create_arc(bbox, start=90, extent=-int(value * 3.6),
                          fill=col, outline=col, width=0, style="arc")
        canvas.create_text(65, 55, text=f"{int(value)}%",
                           font=("Segoe UI", 18, "bold"), fill=text)
        canvas.create_text(65, 76, text=label,
                           font=("Segoe UI", 9), fill=muted)


class GradientBar(ctk.CTkFrame):
    """Progress bar with color that reflects value."""
    def __init__(self, parent, value=50, label="", theme=None, **kwargs):
        super().__init__(parent, fg_color="transparent", **kwargs)

        green  = _c(theme, "green",  "#34D399")
        orange = _c(theme, "orange", "#F59E0B")
        red    = _c(theme, "red",    "#F87171")
        muted  = _c(theme, "muted",  "#9892B8")
        surf   = _c(theme, "surface_dark", "#160F2D")

        if label:
            lf = ctk.CTkFrame(self, fg_color="transparent")
            lf.pack(fill="x", pady=(0, 5))
            ctk.CTkLabel(lf, text=label, font=("Segoe UI", 11),
                         text_color=muted).pack(anchor="w")

        color = red if value < 33 else (orange if value < 66 else green)

        bar = ctk.CTkFrame(self, fg_color=surf, corner_radius=10, height=18)
        bar.pack(fill="x")
        bar.pack_propagate(False)

        w = max(4, int(value * 2))
        fill = ctk.CTkFrame(bar, fg_color=color, corner_radius=8, width=w, height=14)
        fill.pack(side="left", padx=2, pady=2)
        fill.pack_propagate(False)

        ctk.CTkLabel(self, text=f"{int(value)}%",
                     font=("Segoe UI", 10, "bold"),
                     text_color=color).pack(anchor="e", pady=(4, 0))


class KPICard(ctk.CTkFrame):
    """KPI card — icon / title / value / optional change line."""
    def __init__(self, parent, icon="", title="", value="", change="",
                 color=None, theme=None, **kwargs):
        card   = _c(theme, "card",        "#1C1730")
        border = _c(theme, "card_border", "#2D2650")
        col    = color or _c(theme, "primary", "#8B5CF6")
        text   = _c(theme, "text",  "#F0EEFF")
        muted  = _c(theme, "muted", "#9892B8")
        green  = _c(theme, "green", "#34D399")

        super().__init__(parent, fg_color=card, corner_radius=14,
                         border_width=1, border_color=border, **kwargs)

        inner = ctk.CTkFrame(self, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=15, pady=15)

        if icon:
            ctk.CTkLabel(inner, text=icon, font=("Segoe UI", 28)).pack(anchor="w")

        ctk.CTkLabel(inner, text=title, font=("Segoe UI", 10),
                     text_color=muted).pack(anchor="w", pady=(8, 3))
        ctk.CTkLabel(inner, text=value, font=("Segoe UI", 18, "bold"),
                     text_color=col).pack(anchor="w")
        if change:
            ctk.CTkLabel(inner, text=change, font=("Segoe UI", 9),
                         text_color=green).pack(anchor="w", pady=(4, 0))


class SectionHeader(ctk.CTkFrame):
    """Section header row with icon, title and optional subtitle."""
    def __init__(self, parent, icon="", title="", subtitle="", theme=None, **kwargs):
        super().__init__(parent, fg_color="transparent", **kwargs)

        text  = _c(theme, "text",  "#F0EEFF")
        muted = _c(theme, "muted", "#9892B8")

        hf = ctk.CTkFrame(self, fg_color="transparent")
        hf.pack(fill="x", pady=(0, 10))

        if icon:
            ctk.CTkLabel(hf, text=icon, font=("Segoe UI", 20)).pack(side="left", padx=(0, 10))

        tf = ctk.CTkFrame(hf, fg_color="transparent")
        tf.pack(side="left", fill="both", expand=True)
        if title:
            ctk.CTkLabel(tf, text=title, font=("Segoe UI", 16, "bold"),
                         text_color=text).pack(anchor="w")
        if subtitle:
            ctk.CTkLabel(tf, text=subtitle, font=("Segoe UI", 11),
                         text_color=muted).pack(anchor="w", pady=(2, 0))


class MetricCard(ctk.CTkFrame):
    """Compact metric display."""
    def __init__(self, parent, label="", value="", unit="",
                 color=None, theme=None, **kwargs):
        card   = _c(theme, "card",        "#1C1730")
        border = _c(theme, "card_border", "#2D2650")
        col    = color or _c(theme, "primary", "#8B5CF6")
        muted  = _c(theme, "muted", "#9892B8")

        super().__init__(parent, fg_color=card, corner_radius=14,
                         border_width=1, border_color=border, **kwargs)

        inner = ctk.CTkFrame(self, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=12, pady=12)

        ctk.CTkLabel(inner, text=label, font=("Segoe UI", 9),
                     text_color=muted).pack(anchor="w")

        vf = ctk.CTkFrame(inner, fg_color="transparent")
        vf.pack(fill="x", pady=(4, 0))
        ctk.CTkLabel(vf, text=value, font=("Segoe UI", 16, "bold"),
                     text_color=col).pack(side="left")
        if unit:
            ctk.CTkLabel(vf, text=unit, font=("Segoe UI", 10),
                         text_color=muted).pack(side="left", padx=(4, 0))


class FloatingActionButton(ctk.CTkButton):
    """Aurora-styled floating action button."""
    def __init__(self, parent, text="", icon="", command=None, theme=None, **kwargs):
        btn_text = f"{icon}  {text}".strip() if icon else text
        primary  = _c(theme, "primary",   "#8B5CF6")
        secondary= _c(theme, "secondary", "#7C3AED")
        super().__init__(parent, text=btn_text,
                         fg_color=primary, hover_color=secondary,
                         corner_radius=14, font=("Segoe UI", 13, "bold"),
                         width=200, height=50, command=command, **kwargs)


class CollapsiblePanel(ctk.CTkFrame):
    """Collapsible section panel."""
    def __init__(self, parent, title="", icon="", theme=None, **kwargs):
        super().__init__(parent, fg_color="transparent", **kwargs)

        self.is_expanded = True
        card   = _c(theme, "card",        "#1C1730")
        border = _c(theme, "card_border", "#2D2650")
        prim   = _c(theme, "primary",     "#8B5CF6")
        text   = _c(theme, "text",        "#F0EEFF")

        header = ctk.CTkFrame(self, fg_color=card, corner_radius=12,
                              border_width=1, border_color=border, height=50)
        header.pack(fill="x")
        header.pack_propagate(False)

        hi = ctk.CTkFrame(header, fg_color="transparent")
        hi.pack(fill="both", expand=True, padx=15, pady=12)

        self.arrow = ctk.CTkLabel(hi, text="▼", font=("Segoe UI", 12, "bold"),
                                  text_color=prim, width=20)
        self.arrow.pack(side="left")
        if icon:
            ctk.CTkLabel(hi, text=icon, font=("Segoe UI", 14)).pack(side="left", padx=(5, 10))
        ctk.CTkLabel(hi, text=title, font=("Segoe UI", 12, "bold"),
                     text_color=text).pack(side="left", fill="x", expand=True)
        header.bind("<Button-1>", self.toggle)

        self.content_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.content_frame.pack(fill="both", expand=True, pady=(0, 10))

    def toggle(self, event=None):
        self.is_expanded = not self.is_expanded
        self.arrow.configure(text="▼" if self.is_expanded else "▶")
