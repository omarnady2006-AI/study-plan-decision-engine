"""
ui/dashboard.py
---------------
Study Plan Dashboard — Aurora Purple Edition.

Features
--------
• Aurora Purple color palette (dark + light)
• Theme toggle persisted via SettingsStore
• Settings view: real backend (read/write JSON), live search bar
• All original 8 analytics panels intact
"""

import customtkinter as ctk
from tkinter import messagebox
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
import numpy as np
import datetime, os, json
from datetime import timedelta
from pathlib import Path

import sys
_PROJ = Path(__file__).parent.parent
if str(_PROJ) not in sys.path:
    sys.path.insert(0, str(_PROJ))

from db import Database
from app.planner import StudyPlanner
from app.settings_store import SettingsStore, SETTINGS_META, _USER_DEFAULTS
from ui.theme import Theme
from ui.components import GradientBar, MetricCard


# ══════════════════════════════════════════════════════════════════════════════
class DashboardWindow(ctk.CTkToplevel):

    def __init__(self, user_data: dict, initial_mode: str = "dark"):
        super().__init__()

        self.user_data = user_data
        self.db        = Database()
        self.engine    = StudyPlanner()

        # ── settings backend ──────────────────────────────────────────────────
        self.settings = SettingsStore(user_data["id"])

        # ── theme ─────────────────────────────────────────────────────────────
        saved_mode = "light" if not self.settings.get("dark_mode", True) else "dark"
        self.theme = Theme(mode=saved_mode)
        self.theme.apply()

        self.title(f"Study Plan Assistant — {user_data['username']}")
        self.geometry("1420x900")
        self.state("zoomed")
        self.configure(fg_color=self.theme.bg)

        self.current_plan = None
        self.current_view = "dashboard"
        self._load_plan()
        self._setup_ui()

    # ─────────────────────────────────────────────────────────────────────────
    # COLOR SHORTCUTS (read from live theme so dark/light works everywhere)
    # ─────────────────────────────────────────────────────────────────────────

    @property
    def T(self) -> Theme:
        return self.theme

    # ── aliases kept so internal methods need no edits ────────────────────────
    @property
    def bg_dark(self):      return self.T.bg
    @property
    def sidebar_dark(self): return self.T.sidebar
    @property
    def glass_bg(self):     return self.T.card
    @property
    def glass_border(self): return self.T.card_border
    @property
    def accent_purple(self):return self.T.primary
    @property
    def accent_blue(self):  return self.T.secondary
    @property
    def text_light(self):   return self.T.text
    @property
    def text_muted(self):   return self.T.muted
    @property
    def neon_green(self):   return self.T.green
    @property
    def neon_orange(self):  return self.T.orange
    @property
    def neon_red(self):     return self.T.red

    # ─────────────────────────────────────────────────────────────────────────
    # DATA
    # ─────────────────────────────────────────────────────────────────────────

    def _load_plan(self):
        try:
            plans = self.db.get_user_plans(self.user_data["id"])
            self.current_plan = (
                self.db.get_latest_plan(self.user_data["id"]) if plans else None
            )
        except Exception:
            self.current_plan = None

    # ─────────────────────────────────────────────────────────────────────────
    # LAYOUT
    # ─────────────────────────────────────────────────────────────────────────

    def _setup_ui(self):
        root = ctk.CTkFrame(self, fg_color=self.T.bg, corner_radius=0)
        root.pack(fill="both", expand=True)
        self._create_sidebar(root)
        self.content_frame = ctk.CTkFrame(root, fg_color=self.T.bg, corner_radius=0)
        self.content_frame.pack(side="left", fill="both", expand=True)
        self.show_dashboard_view()

    def _reload_ui(self):
        """Destroy and rebuild the entire window after a theme switch."""
        for w in self.winfo_children():
            w.destroy()
        self.configure(fg_color=self.T.bg)
        self._setup_ui()

    def _create_sidebar(self, parent):
        T = self.T
        sidebar = ctk.CTkFrame(parent, width=88, fg_color=T.sidebar, corner_radius=0)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        # Logo badge
        badge = ctk.CTkFrame(sidebar, fg_color=T.primary, corner_radius=16,
                             width=52, height=52)
        badge.pack(pady=(28, 32))
        badge.pack_propagate(False)
        ctk.CTkLabel(badge, text="✦", font=("Segoe UI", 22, "bold"),
                     text_color="#FFFFFF").pack(expand=True)

        nav_items = [
            ("🏠", "Home",      "home"),
            ("📊", "Dashboard", "dashboard"),
            ("📅", "Plan",      "plan"),
            ("📚", "History",   "history"),
            ("👤", "Profile",   "profile"),
            ("⚙️", "Settings",  "settings"),
        ]
        self.nav_buttons = {}
        for icon, label, view in nav_items:
            btn = ctk.CTkButton(
                sidebar, text=icon, width=60, height=60, corner_radius=14,
                fg_color="transparent", hover_color=T.card,
                font=("Segoe UI", 22),
                command=lambda v=view: self.switch_view(v),
            )
            btn.pack(pady=5)
            self.nav_buttons[view] = btn

        self.nav_buttons["dashboard"].configure(
            fg_color=T.card, border_width=2, border_color=T.primary
        )

        # Theme toggle at bottom
        ctk.CTkFrame(sidebar, fg_color=T.card_border, height=1).pack(
            fill="x", padx=12, pady=20
        )
        icon = "☀" if T.is_dark() else "☾"
        self._theme_btn = ctk.CTkButton(
            sidebar, text=icon, width=50, height=50, corner_radius=14,
            fg_color="transparent", hover_color=T.card,
            font=("Segoe UI", 20), command=self._toggle_theme,
        )
        self._theme_btn.pack()

    def switch_view(self, view: str):
        for btn in self.nav_buttons.values():
            btn.configure(fg_color="transparent", border_width=0)
        T = self.T
        self.nav_buttons[view].configure(
            fg_color=T.card, border_width=2, border_color=T.primary
        )
        for w in self.content_frame.winfo_children():
            w.destroy()
        self.current_view = view
        dispatch = {
            "dashboard": lambda: (self._load_plan(), self.show_dashboard_view()),
            "plan":      self.show_plan_input_view,
            "history":   self.show_history_view,
            "home":      self.show_home_view,
            "profile":   self.show_profile_view,
            "settings":  self.show_settings_view,
        }
        dispatch.get(view, lambda: None)()

    def _toggle_theme(self):
        self.theme.toggle()
        # Persist to settings
        self.settings.set("dark_mode", self.theme.is_dark())
        self.settings.set_global("appearance_mode", self.theme.mode)
        self._reload_ui()

    # ═════════════════════════════════════════════════════════════════════════
    # SETTINGS VIEW  (search + real backend)
    # ═════════════════════════════════════════════════════════════════════════

    def show_settings_view(self):
        T = self.T
        container = ctk.CTkScrollableFrame(self.content_frame, fg_color="transparent")
        container.pack(fill="both", expand=True, padx=40, pady=40)

        ctk.CTkLabel(container, text="Settings", font=("Segoe UI", 32, "bold"),
                     text_color=T.text).pack(anchor="w", pady=(0, 24))

        # ── search bar ────────────────────────────────────────────────────────
        sc = ctk.CTkFrame(container, fg_color=T.card, corner_radius=16,
                          border_width=1, border_color=T.card_border)
        sc.pack(fill="x", pady=(0, 28))
        si = ctk.CTkFrame(sc, fg_color="transparent")
        si.pack(fill="x", padx=20, pady=14)
        ctk.CTkLabel(si, text="🔍", font=("Segoe UI", 16)).pack(side="left", padx=(0, 10))
        self._search_var = ctk.StringVar()
        ctk.CTkEntry(si, textvariable=self._search_var,
                     placeholder_text="Search settings…",
                     height=40, corner_radius=10, border_width=0,
                     fg_color=T.surface, text_color=T.text,
                     placeholder_text_color=T.muted,
                     font=("Segoe UI", 13)).pack(side="left", fill="x", expand=True)

        self._search_results_frame = ctk.CTkFrame(container, fg_color="transparent")
        self._search_results_frame.pack(fill="x")
        self._full_settings_frame = ctk.CTkFrame(container, fg_color="transparent")
        self._full_settings_frame.pack(fill="x")
        self._render_full_settings(self._full_settings_frame)
        self._search_var.trace_add("write", lambda *_: self._on_search())

    def _on_search(self):
        query = self._search_var.get().strip()
        T     = self.T
        for w in self._search_results_frame.winfo_children():
            w.destroy()
        if not query:
            self._full_settings_frame.pack(fill="x")
            return
        self._full_settings_frame.pack_forget()
        results = self.settings.search(query)
        if not results:
            ctk.CTkLabel(self._search_results_frame,
                         text=f'No settings match "{query}"',
                         font=("Segoe UI", 13), text_color=T.muted).pack(pady=30)
            return
        ctk.CTkLabel(self._search_results_frame,
                     text=f'{len(results)} result(s) for "{query}"',
                     font=("Segoe UI", 12), text_color=T.muted).pack(anchor="w", pady=(0, 12))
        for key, meta, val in results:
            self._render_setting_card(self._search_results_frame, key, meta, val)

    def _render_full_settings(self, parent):
        T   = self.T
        all = self.settings.get_all()

        # section order: Appearance → Dashboard → Study Goals → Danger Zone
        sections = {
            "Appearance":  ["dark_mode"],
            "Dashboard":   ["show_analytics", "compact_view"],
            "Study Goals": ["weekly_goal_hours", "session_length_minutes"],
        }
        from app.settings_store import SETTINGS_META
        for sec_label, keys in sections.items():
            ctk.CTkLabel(parent, text=sec_label,
                         font=("Segoe UI", 16, "bold"), text_color=T.text
                         ).pack(anchor="w", pady=(0 if sec_label == "Appearance" else 24, 12))
            for key in keys:
                meta = SETTINGS_META[key]
                self._render_setting_card(parent, key, meta, all.get(key))

        # danger zone
        ctk.CTkLabel(parent, text="Danger Zone",
                     font=("Segoe UI", 16, "bold"),
                     text_color=T.red).pack(anchor="w", pady=(32, 12))
        for label, desc, cmd in [
            ("Reset Settings", "Restore all settings to defaults", self._reset_settings),
            ("Sign Out",       "Log out from this device",         self.logout),
        ]:
            card = ctk.CTkFrame(parent, fg_color=T.card, corner_radius=14,
                                border_width=1, border_color=T.red)
            card.pack(fill="x", pady=6)
            inn = ctk.CTkFrame(card, fg_color="transparent")
            inn.pack(fill="x", padx=20, pady=14)
            lf = ctk.CTkFrame(inn, fg_color="transparent")
            lf.pack(side="left", fill="both", expand=True)
            ctk.CTkLabel(lf, text=label, font=("Segoe UI", 13, "bold"),
                         text_color=T.red).pack(anchor="w")
            ctk.CTkLabel(lf, text=desc, font=("Segoe UI", 11),
                         text_color=T.muted).pack(anchor="w", pady=(2, 0))
            ctk.CTkButton(inn, text=label, width=130, height=36, corner_radius=8,
                          fg_color=T.red, hover_color="#c53030",
                          font=("Segoe UI", 11, "bold"), text_color="#FFFFFF",
                          command=cmd).pack(side="right")

    def _render_setting_card(self, parent, key: str, meta: dict, current_val):
        T    = self.T
        kind = meta.get("type", "toggle")

        card = ctk.CTkFrame(parent, fg_color=T.card, corner_radius=14,
                            border_width=1, border_color=T.card_border)
        card.pack(fill="x", pady=6)
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=20, pady=14)

        lf = ctk.CTkFrame(inner, fg_color="transparent")
        lf.pack(side="left", fill="both", expand=True)
        ctk.CTkLabel(lf, text=meta.get("label", key), font=("Segoe UI", 13, "bold"),
                     text_color=T.text).pack(anchor="w")
        ctk.CTkLabel(lf, text=meta.get("desc", ""), font=("Segoe UI", 11),
                     text_color=T.muted).pack(anchor="w", pady=(2, 0))

        if kind == "value":
            var   = ctk.StringVar(value=str(current_val if current_val is not None else ""))
            entry = ctk.CTkEntry(inner, textvariable=var, width=80, height=36,
                                 corner_radius=8, fg_color=T.surface,
                                 border_color=T.card_border,
                                 text_color=T.text, font=("Segoe UI", 12))
            entry.pack(side="right")
            def _save(e, k=key, v=var):
                raw = v.get().strip()
                try:
                    self.settings.set(k, int(raw))
                except ValueError:
                    pass
            entry.bind("<FocusOut>", _save)
            entry.bind("<Return>",   _save)
        else:
            # dark_mode gets a special command; others just persist
            if key == "dark_mode":
                cmd = self._toggle_theme
            else:
                def cmd(k=key):
                    self.settings.set(k, bool(sw.get()))
            sw = ctk.CTkSwitch(inner, text="", width=52,
                               button_color=T.primary, progress_color=T.tertiary,
                               button_hover_color=T.secondary)
            sw.pack(side="right")
            if key == "dark_mode":
                sw.configure(command=self._toggle_theme)
            else:
                sw.configure(command=lambda k=key: self.settings.set(k, bool(sw.get())))
            if current_val:
                sw.select()
            else:
                sw.deselect()

    def _reset_settings(self):
        if messagebox.askyesno("Reset Settings",
                               "Restore all settings to defaults?"):
            self.settings.reset_to_defaults()
            messagebox.showinfo("Done", "Settings reset to defaults.")
            self.switch_view("settings")

    # ═════════════════════════════════════════════════════════════════════════
    # HOME VIEW
    # ═════════════════════════════════════════════════════════════════════════

    def show_home_view(self):
        T = self.T
        container = ctk.CTkScrollableFrame(self.content_frame, fg_color="transparent")
        container.pack(fill="both", expand=True, padx=40, pady=40)

        ctk.CTkLabel(container, text=f"Welcome back, {self.user_data['username']}! 👋",
                     font=("Segoe UI", 34, "bold"), text_color=T.text).pack(pady=(0, 8), anchor="w")

        plans = self.db.get_user_plans(self.user_data["id"])

        if not plans:
            ctk.CTkLabel(container, text="No study plans yet — create your first one!",
                         font=("Segoe UI", 14), text_color=T.muted).pack(anchor="w", pady=(0, 32))
            empty = ctk.CTkFrame(container, fg_color=T.card, corner_radius=16,
                                 border_width=1, border_color=T.card_border)
            empty.pack(fill="x", pady=(0, 32))
            ei = ctk.CTkFrame(empty, fg_color="transparent")
            ei.pack(fill="both", padx=30, pady=40)
            ctk.CTkLabel(ei, text="📚", font=("Segoe UI", 48)).pack(pady=(0, 12))
            ctk.CTkLabel(ei, text="No Study Plans Yet", font=("Segoe UI", 16, "bold"),
                         text_color=T.text).pack()
            ctk.CTkLabel(ei, text="Create your first study plan to begin tracking progress",
                         font=("Segoe UI", 12), text_color=T.muted).pack(pady=(6, 0))
            goal = self.settings.get("weekly_goal_hours", 20)
            stat_items = [
                ("📚", "Total Plans",   "0",           T.primary),
                ("⏱️", "Study Hours",   "0h",          T.secondary),
                ("🎯", "Weekly Goal",   f"{goal}h",    T.orange),
                ("📊", "Success Rate",  "0%",          T.green),
            ]
        else:
            ctk.CTkLabel(container, text="Your study overview",
                         font=("Segoe UI", 14), text_color=T.muted).pack(anchor="w", pady=(0, 32))
            total_plans = len(plans)
            total_hours = sum(p.get("total_hours", 0) for p in plans)
            avg_conf    = sum(p.get("urgency", 0) * 20 for p in plans) / len(plans)
            goal = self.settings.get("weekly_goal_hours", 20)
            stat_items = [
                ("📚", "Total Plans",  str(total_plans),              T.primary),
                ("⏱️", "Study Hours",  f"{int(total_hours)}h",        T.secondary),
                ("🎯", "Weekly Goal",  f"{goal}h/wk",                T.orange),
                ("📊", "Success Rate", f"{int(min(100,avg_conf))}%",  T.green),
            ]

        stats_row = ctk.CTkFrame(container, fg_color="transparent")
        stats_row.pack(fill="x", pady=(0, 36))
        for icon, label, val, color in stat_items:
            card = ctk.CTkFrame(stats_row, fg_color=T.card, corner_radius=16,
                                border_width=1, border_color=T.card_border)
            card.pack(side="left", fill="both", expand=True, padx=8)
            ci = ctk.CTkFrame(card, fg_color="transparent")
            ci.pack(fill="both", padx=20, pady=20)
            ctk.CTkLabel(ci, text=icon, font=("Segoe UI", 28)).pack()
            ctk.CTkLabel(ci, text=label, font=("Segoe UI", 11),
                         text_color=T.muted).pack(pady=(8, 4))
            ctk.CTkLabel(ci, text=val, font=("Segoe UI", 22, "bold"),
                         text_color=color).pack()

        # Quick actions
        ctk.CTkLabel(container, text="Quick Actions", font=("Segoe UI", 18, "bold"),
                     text_color=T.text).pack(anchor="w", pady=(0, 16))
        for btn_text, desc, cmd in [
            ("⚡ Generate Plan", "Create a new AI-powered study plan",
             lambda: self.switch_view("plan")),
            ("📈 View Dashboard", "See your analytics and progress",
             lambda: self.switch_view("dashboard")),
            ("📋 Plan History", "Review and load past plans",
             lambda: self.switch_view("history")),
        ]:
            ac = ctk.CTkFrame(container, fg_color=T.card, corner_radius=14,
                              border_width=1, border_color=T.card_border)
            ac.pack(fill="x", pady=8)
            ai = ctk.CTkFrame(ac, fg_color="transparent")
            ai.pack(fill="x", padx=20, pady=14)
            lf = ctk.CTkFrame(ai, fg_color="transparent")
            lf.pack(side="left", fill="x", expand=True)
            ctk.CTkLabel(lf, text=btn_text, font=("Segoe UI", 13, "bold"),
                         text_color=T.text).pack(anchor="w")
            ctk.CTkLabel(lf, text=desc, font=("Segoe UI", 11),
                         text_color=T.muted).pack(anchor="w", pady=(2, 0))
            ctk.CTkButton(ai, text="Open →", width=90, height=34, corner_radius=8,
                          fg_color=T.primary, hover_color=T.secondary,
                          font=("Segoe UI", 11, "bold"), command=cmd).pack(side="right")

    # ═════════════════════════════════════════════════════════════════════════
    # PROFILE VIEW
    # ═════════════════════════════════════════════════════════════════════════

    def show_profile_view(self):
        T = self.T
        container = ctk.CTkScrollableFrame(self.content_frame, fg_color="transparent")
        container.pack(fill="both", expand=True, padx=40, pady=40)

        ctk.CTkLabel(container, text="Profile", font=("Segoe UI", 32, "bold"),
                     text_color=T.text).pack(anchor="w", pady=(0, 24))

        profile_card = ctk.CTkFrame(container, fg_color=T.card, corner_radius=20,
                                    border_width=1, border_color=T.card_border)
        profile_card.pack(fill="x", pady=(0, 24))
        pi = ctk.CTkFrame(profile_card, fg_color="transparent")
        pi.pack(fill="x", padx=40, pady=36)

        badge = ctk.CTkFrame(pi, fg_color=T.primary, corner_radius=40, width=80, height=80)
        badge.pack(pady=(0, 16))
        badge.pack_propagate(False)
        ctk.CTkLabel(badge, text="✦", font=("Segoe UI", 36, "bold"),
                     text_color="#FFFFFF").pack(expand=True)

        ctk.CTkLabel(pi, text=self.user_data["username"],
                     font=("Segoe UI", 22, "bold"), text_color=T.text).pack()
        ctk.CTkLabel(pi, text=self.user_data["email"],
                     font=("Segoe UI", 12), text_color=T.muted).pack(pady=(4, 0))

        info_card = ctk.CTkFrame(container, fg_color=T.card, corner_radius=14,
                                 border_width=1, border_color=T.card_border)
        info_card.pack(fill="x")
        ii = ctk.CTkFrame(info_card, fg_color="transparent")
        ii.pack(fill="x", padx=20, pady=14)
        ctk.CTkLabel(ii, text="User ID", font=("Segoe UI", 12),
                     text_color=T.muted, anchor="w").pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(ii, text=str(self.user_data.get("id", "N/A")),
                     font=("Segoe UI", 13, "bold"), text_color=T.primary).pack(side="right")

    # ═════════════════════════════════════════════════════════════════════════
    # DASHBOARD VIEW
    # ═════════════════════════════════════════════════════════════════════════

    def show_dashboard_view(self):
        if not self.current_plan:
            self._show_empty_dashboard()
            return

        T   = self.T
        pad = 16 if self.settings.get("compact_view", False) else 30
        con = ctk.CTkScrollableFrame(self.content_frame, fg_color="transparent")
        con.pack(fill="both", expand=True, padx=pad, pady=pad)

        # header
        hf = ctk.CTkFrame(con, fg_color="transparent")
        hf.pack(fill="x", pady=(0, 24))
        ctk.CTkLabel(hf, text="Study Analytics Dashboard",
                     font=("Segoe UI", 26, "bold"), text_color=T.text).pack(side="left")
        af = ctk.CTkFrame(hf, fg_color="transparent")
        af.pack(side="right")
        ctk.CTkButton(af, text="⚡ Regenerate", width=130, height=34, corner_radius=8,
                      fg_color=T.primary, hover_color=T.secondary,
                      font=("Segoe UI", 11, "bold"),
                      command=lambda: self.switch_view("plan")).pack(side="right", padx=(10, 0))
        ctk.CTkLabel(af, text=datetime.datetime.now().strftime("%B %d, %Y"),
                     font=("Segoe UI", 12), text_color=T.muted).pack(side="right", padx=(0, 16))

        self._panel_student_profile(con)
        self._panel_plan_params(con)
        if self.settings.get("show_analytics", True):
            self._panel_visualizer(con)
        self._panel_workload_stress(con)
        self._panel_top_subject(con)
        self._panel_exam_timeline(con)
        self._panel_plan_strength(con)
        self._panel_smart_recommendations(con)
        self._panel_explanation(con)

    def _show_empty_dashboard(self):
        T = self.T
        con = ctk.CTkFrame(self.content_frame, fg_color="transparent")
        con.pack(fill="both", expand=True, padx=40, pady=40)
        cf = ctk.CTkFrame(con, fg_color="transparent")
        cf.place(relx=0.5, rely=0.45, anchor="center")
        ctk.CTkLabel(cf, text="✦", font=("Segoe UI", 64), text_color=T.primary).pack(pady=(0, 16))
        ctk.CTkLabel(cf, text="No Study Plan Yet", font=("Segoe UI", 28, "bold"),
                     text_color=T.text).pack(pady=(0, 8))
        ctk.CTkLabel(cf, text="Create your first plan to see analytics",
                     font=("Segoe UI", 14), text_color=T.muted).pack(pady=(0, 28))
        ctk.CTkButton(cf, text="Generate Study Plan", height=50, width=230, corner_radius=14,
                      fg_color=T.primary, hover_color=T.secondary,
                      font=("Segoe UI", 14, "bold"),
                      command=lambda: self.switch_view("plan")).pack()

    # ── Dashboard panels ──────────────────────────────────────────────────────

    def _panel_student_profile(self, parent):
        T    = self.T
        plan = self.current_plan
        card = ctk.CTkFrame(parent, fg_color=T.card, corner_radius=16,
                            border_width=1, border_color=T.card_border)
        card.pack(fill="x", pady=(0, 18))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=28, pady=22)
        ctk.CTkLabel(inner, text="👤  Student Profile", font=("Segoe UI", 15, "bold"),
                     text_color=T.text).pack(anchor="w", pady=(0, 16))
        grid = ctk.CTkFrame(inner, fg_color="transparent")
        grid.pack(fill="x")
        items = [
            ("Student Name",       self.user_data["username"]),
            ("Education Level",    plan.get("education_level", "University")),
            ("Subjects",           f"{plan.get('subjects_count', 0)} registered"),
            ("Learning Style",     plan.get("learning_style", "Mixed")),
            ("Days Until Exam",    f"{plan.get('days_until_exam', 0)} days"),
            ("Available Hours",    f"{plan.get('hours_per_day', 0):.1f} h/day"),
        ]
        for label, value in items:
            row = ctk.CTkFrame(grid, fg_color="transparent")
            row.pack(fill="x", pady=5)
            ctk.CTkLabel(row, text=label, font=("Segoe UI", 11), text_color=T.muted,
                         width=180, anchor="w").pack(side="left")
            ctk.CTkLabel(row, text=value, font=("Segoe UI", 12, "bold"),
                         text_color=T.primary).pack(side="left", padx=(16, 0))

    def _panel_plan_params(self, parent):
        T    = self.T
        plan = self.current_plan
        card = ctk.CTkFrame(parent, fg_color=T.card, corner_radius=16,
                            border_width=1, border_color=T.card_border)
        card.pack(fill="x", pady=(0, 18))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=28, pady=22)
        ctk.CTkLabel(inner, text="⚙️  Plan Parameters", font=("Segoe UI", 15, "bold"),
                     text_color=T.text).pack(anchor="w", pady=(0, 18))
        cols = ctk.CTkFrame(inner, fg_color="transparent")
        cols.pack(fill="x")
        col1 = ctk.CTkFrame(cols, fg_color="transparent")
        col1.pack(side="left", fill="both", expand=True, padx=(0, 20))
        col2 = ctk.CTkFrame(cols, fg_color="transparent")
        col2.pack(side="left", fill="both", expand=True)

        def _param(parent, label, val, color):
            ctk.CTkLabel(parent, text=label, font=("Segoe UI", 11),
                         text_color=T.muted).pack(anchor="w", pady=(0, 4))
            ctk.CTkLabel(parent, text=val, font=("Segoe UI", 14, "bold"),
                         text_color=color).pack(anchor="w", pady=(0, 16))

        _param(col1, "Subjects",       str(plan.get("subjects_count", 0)), T.secondary)
        _param(col1, "Days Remaining", f"{plan.get('days_until_exam',0)} days", T.green)
        _param(col2, "Hours / Day",    f"{plan.get('hours_per_day',0):.1f} h", T.orange)
        _param(col2, "Learning Style", plan.get("learning_style","Mixed"), T.primary)

        ctk.CTkButton(inner, text="🔄  Regenerate Study Plan", height=44, corner_radius=10,
                      fg_color=T.primary, hover_color=T.secondary,
                      font=("Segoe UI", 12, "bold"),
                      command=lambda: self.switch_view("plan")).pack(fill="x", pady=(8, 0))

    def _panel_visualizer(self, parent):
        T    = self.T
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.pack(fill="both", expand=True, pady=(0, 18))

        for title, creator in [
            ("📈  Study Timeline",      self._chart_timeline),
            ("🔥  Subject Load Heatmap", self._chart_heatmap),
        ]:
            c = ctk.CTkFrame(frame, fg_color=T.card, corner_radius=16,
                             border_width=1, border_color=T.card_border)
            c.pack(fill="both", expand=True, side="left", padx=(0, 12) if title.startswith("📈") else (0, 0))
            ctk.CTkLabel(c, text=title, font=("Segoe UI", 13, "bold"),
                         text_color=T.text).pack(anchor="w", padx=18, pady=(14, 6))
            creator(c)

    def _chart_timeline(self, parent):
        T     = self.T
        tl    = self.current_plan.get("timeline_data", [])
        bg    = T.bg if T.is_dark() else "#FFFFFF"
        fig   = Figure(figsize=(5, 2.8), facecolor=bg, dpi=88)
        ax    = fig.add_subplot(111)
        ax.set_facecolor(bg)
        if tl:
            days  = [d["day"] for d in tl]
            hours = [d["hours"] for d in tl]
            ax.plot(days, hours, color=T.primary, linewidth=2.2)
            ax.fill_between(days, hours, alpha=0.18, color=T.primary)
        for sp in ["top", "right"]:
            ax.spines[sp].set_visible(False)
        for sp in ["left", "bottom"]:
            ax.spines[sp].set_color(T.card_border)
        ax.tick_params(colors=T.muted, labelsize=8)
        ax.grid(True, alpha=0.12, color=T.muted)
        ax.set_xlabel("Day", color=T.muted, fontsize=9)
        ax.set_ylabel("Hours", color=T.muted, fontsize=9)
        fig.tight_layout(pad=1.2)
        canvas = FigureCanvasTkAgg(fig, parent)
        canvas.draw()
        canvas.get_tk_widget().pack(fill="both", expand=True, padx=14, pady=(0, 14))

    def _chart_heatmap(self, parent):
        T   = self.T
        hm  = self.current_plan.get("heatmap_data", [])
        bg  = T.bg if T.is_dark() else "#FFFFFF"
        fig = Figure(figsize=(5, 2.8), facecolor=bg, dpi=88)
        ax  = fig.add_subplot(111)
        ax.set_facecolor(bg)
        if hm:
            subjects = [d["subject"] for d in hm]
            data     = np.array([d["days"] for d in hm])
            im = ax.imshow(data, aspect="auto", cmap="Purples", interpolation="nearest")
            ax.set_yticks(range(len(subjects)))
            ax.set_yticklabels(subjects, fontsize=8, color=T.muted)
            ax.set_xticks(range(7))
            ax.set_xticklabels(["M","T","W","T","F","S","S"], fontsize=8, color=T.muted)
            fig.colorbar(im, ax=ax, label="hrs", pad=0.04)
        ax.tick_params(colors=T.muted, labelsize=8)
        fig.tight_layout(pad=1.2)
        canvas = FigureCanvasTkAgg(fig, parent)
        canvas.draw()
        canvas.get_tk_widget().pack(fill="both", expand=True, padx=14, pady=(0, 14))

    def _panel_workload_stress(self, parent):
        T    = self.T
        plan = self.current_plan
        card = ctk.CTkFrame(parent, fg_color=T.card, corner_radius=16,
                            border_width=1, border_color=T.card_border)
        card.pack(fill="x", pady=(0, 18))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="both", padx=28, pady=22)
        ctk.CTkLabel(inner, text="⚡  Workload Stress Score", font=("Segoe UI", 14, "bold"),
                     text_color=T.text).pack()
        stress = plan.get("stress_level", "medium")
        urg    = plan.get("urgency_level", 3)
        color  = T.stress_color.get(stress, T.orange)
        emojis = {"low": "🟢", "medium": "🟡", "high": "🔴"}
        ctk.CTkLabel(inner, text=emojis.get(stress, "🟡"), font=("Segoe UI", 36)).pack(pady=(12, 4))
        ctk.CTkLabel(inner, text=stress.upper(), font=("Segoe UI", 16, "bold"),
                     text_color=color).pack()
        bar = ctk.CTkProgressBar(inner, height=8, corner_radius=4,
                                 fg_color=T.card_border, progress_color=color)
        bar.pack(fill="x", pady=(14, 0))
        bar.set(urg / 5)

    def _panel_top_subject(self, parent):
        T    = self.T
        plan = self.current_plan
        load = plan.get("subject_load", {})
        diffs= plan.get("difficulties", {})
        subjs= plan.get("subjects", [])
        if not load or not subjs:
            return
        top    = max(load.items(), key=lambda x: x[1])[0]
        t_hrs  = load[top]
        t_diff = diffs.get(top, "medium")

        card = ctk.CTkFrame(parent, fg_color=T.card, corner_radius=16,
                            border_width=2, border_color=T.secondary)
        card.pack(fill="x", pady=(0, 18))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=28, pady=22)

        hrow = ctk.CTkFrame(inner, fg_color="transparent")
        hrow.pack(fill="x", pady=(0, 16))
        icon_map = {"easy": "📖", "medium": "🧠", "hard": "⚡"}
        ib = ctk.CTkFrame(hrow, fg_color=T.surface, corner_radius=12, width=54, height=54)
        ib.pack(side="left", padx=(0, 16))
        ib.pack_propagate(False)
        ctk.CTkLabel(ib, text=icon_map.get(t_diff, "📚"),
                     font=("Segoe UI", 26), text_color=T.primary).pack(expand=True)
        nf = ctk.CTkFrame(hrow, fg_color="transparent")
        nf.pack(side="left", fill="both", expand=True)
        ctk.CTkLabel(nf, text=top, font=("Segoe UI", 16, "bold"), text_color=T.text,
                     anchor="w").pack(anchor="w")
        ctk.CTkLabel(nf, text="🎯 Top priority subject", font=("Segoe UI", 11),
                     text_color=T.muted, anchor="w").pack(anchor="w", pady=(2, 0))

        mr = ctk.CTkFrame(inner, fg_color="transparent")
        mr.pack(fill="x", pady=(0, 12))
        ctk.CTkLabel(mr, text=f"{t_hrs:.1f}h total", font=("Segoe UI", 13, "bold"),
                     text_color=T.green).pack(side="left", padx=(0, 28))
        days_left = plan.get("days_until_exam", 0)
        reason = ("🔴 Critical window" if days_left < 7
                  else "🔴 High difficulty" if t_diff == "hard"
                  else "🟡 Medium difficulty" if t_diff == "medium"
                  else "🟢 Standard load")
        reason_col = T.red if "🔴" in reason else (T.orange if "🟡" in reason else T.green)
        ctk.CTkLabel(mr, text=reason, font=("Segoe UI", 12), text_color=reason_col).pack(side="left")

        if len(load) > 1:
            ctk.CTkLabel(inner, text="Top 3 by Workload", font=("Segoe UI", 11, "bold"),
                         text_color=T.text).pack(anchor="w", pady=(8, 8))
            colors = [T.green, T.primary, T.secondary]
            for idx, (s, h) in enumerate(sorted(load.items(), key=lambda x: -x[1])[:3], 1):
                rr = ctk.CTkFrame(inner, fg_color="transparent")
                rr.pack(fill="x", pady=3)
                ctk.CTkLabel(rr, text=f"{idx}. {s}", font=("Segoe UI", 11),
                             text_color=T.text, width=160).pack(side="left")
                ctk.CTkLabel(rr, text=f"{h:.1f}h", font=("Segoe UI", 11, "bold"),
                             text_color=colors[idx - 1]).pack(side="right")

    def _panel_exam_timeline(self, parent):
        T    = self.T
        plan = self.current_plan
        facts= plan.get("facts", {})
        days = facts.get("days_until_exam", plan.get("days_until_exam", 0))
        if not days:
            return
        target = datetime.datetime.now() + timedelta(days=days)

        card = ctk.CTkFrame(parent, fg_color=T.card, corner_radius=16,
                            border_width=1, border_color=T.card_border)
        card.pack(fill="x", pady=(0, 18))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=28, pady=22)
        ctk.CTkLabel(inner, text="📅  Exam Timeline", font=("Segoe UI", 14, "bold"),
                     text_color=T.text).pack(anchor="w", pady=(0, 12))

        dc = ctk.CTkFrame(inner, fg_color=T.surface, corner_radius=12,
                          border_width=1, border_color=T.card_border)
        dc.pack(fill="x")
        di = ctk.CTkFrame(dc, fg_color="transparent")
        di.pack(fill="x", padx=18, pady=14)
        ctk.CTkLabel(di, text="🎯 Target Exam Date", font=("Segoe UI", 11),
                     text_color=T.muted).pack(anchor="w")
        ctk.CTkLabel(di, text=target.strftime("%B %d, %Y"), font=("Segoe UI", 16, "bold"),
                     text_color=T.primary).pack(anchor="w", pady=(4, 0))
        ctk.CTkLabel(di, text=f"{target.strftime('%A')} · {days} days away",
                     font=("Segoe UI", 10), text_color=T.muted).pack(anchor="w", pady=(2, 0))

    def _panel_plan_strength(self, parent):
        T    = self.T
        plan = self.current_plan
        facts= plan.get("facts", {})
        conc = plan.get("conclusions", {})
        days = facts.get("days_until_exam", plan.get("days_until_exam", 0))
        hpd  = facts.get("hours_per_day", plan.get("hours_per_day", 0))
        conf = conc.get("confidence_score", 50)
        scal = conc.get("scaling_required", False)
        score = max(20, 100 - max(0, (7 - days) * 10 if days < 7 else 0) - (15 if scal else 0))

        card = ctk.CTkFrame(parent, fg_color=T.card, corner_radius=16,
                            border_width=1, border_color=T.card_border)
        card.pack(fill="x", pady=(0, 18))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=28, pady=22)
        ctk.CTkLabel(inner, text="🛡️  Plan Strength", font=("Segoe UI", 14, "bold"),
                     text_color=T.text).pack(anchor="w", pady=(0, 14))
        GradientBar(inner, value=score, label="Overall Strength", theme=T).pack(fill="x", pady=(0, 18))
        cols = ctk.CTkFrame(inner, fg_color="transparent")
        cols.pack(fill="x")
        MetricCard(cols, label="Time Readiness", value=str(min(100, days * 5)), unit="%",
                   color=T.green if days >= 7 else T.red, theme=T).pack(
                       side="left", fill="x", expand=True, padx=(0, 8))
        MetricCard(cols, label="Study Capacity", value=f"{hpd:.1f}h", unit="/day",
                   color=T.secondary, theme=T).pack(
                       side="left", fill="x", expand=True)

    def _panel_smart_recommendations(self, parent):
        T    = self.T
        plan = self.current_plan
        conc = plan.get("conclusions", {})
        facts= plan.get("facts", {})
        urg  = conc.get("urgency", 0)
        conf = conc.get("confidence_score", 50)
        style= facts.get("learning_style", "Mixed")

        recs = []
        if urg >= 4:
            recs.append(("🚀", "Intensive Sessions",
                          "Schedule 45-min focused blocks with 15-min breaks.", T.red))
        if conc.get("fatigue_risk"):
            recs.append(("😴", "Prevent Fatigue",
                          f"You're studying {facts.get('hours_per_day',0)}h/day — take regular breaks.", T.orange))
        style_recs = {
            "Visual":   ("🎨", "Use Visual Methods",
                          "Create mind maps, flowcharts, and watch short video explanations.", T.primary),
            "Reading":  ("📖", "Deep Reading",
                          "Read textbooks thoroughly; take Cornell notes for each chapter.", T.secondary),
            "Practice": ("⚙️", "Practice Problems",
                          "Solve past-exam papers daily; use spaced repetition for weak topics.", T.green),
            "Mixed":    ("💡", "Rotate Methods",
                          "Alternate visual → notes → practice for each subject per session.", T.tertiary),
        }
        if style in style_recs:
            recs.append(style_recs[style])
        if conf < 60:
            recs.append(("📊", "Boost Confidence",
                          "Review past papers and track daily progress to build momentum.", T.orange))
        if len(facts.get("subjects", [])) > 3:
            recs.append(("🎯", "Triage by Difficulty",
                          "Study hardest subjects first while your mind is freshest.", T.primary))

        card = ctk.CTkFrame(parent, fg_color=T.card, corner_radius=16,
                            border_width=2, border_color=T.secondary)
        card.pack(fill="x", pady=(0, 18))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=28, pady=22)
        ctk.CTkLabel(inner, text="💡  Smart Recommendations", font=("Segoe UI", 15, "bold"),
                     text_color=T.text).pack(anchor="w", pady=(0, 18))

        for icon, title, desc, color in recs[:4]:
            rc = ctk.CTkFrame(inner, fg_color=T.surface, corner_radius=12,
                              border_width=1, border_color=T.card_border)
            rc.pack(fill="x", pady=(0, 10))
            ri = ctk.CTkFrame(rc, fg_color="transparent")
            ri.pack(fill="x", padx=14, pady=12)
            hr = ctk.CTkFrame(ri, fg_color="transparent")
            hr.pack(fill="x", pady=(0, 4))
            ctk.CTkLabel(hr, text=icon, font=("Segoe UI", 16)).pack(side="left", padx=(0, 10))
            ctk.CTkLabel(hr, text=title, font=("Segoe UI", 12, "bold"),
                         text_color=T.text).pack(side="left", fill="x", expand=True)
            ctk.CTkLabel(ri, text=desc, font=("Segoe UI", 10),
                         text_color=T.muted, wraplength=520, justify="left").pack(anchor="w")

    def _panel_explanation(self, parent):
        T    = self.T
        plan = self.current_plan
        rules= plan.get("rules_applied", [])

        ctk.CTkLabel(parent, text=f"💡  Expert System Reasoning  ({len(rules)} rules)",
                     font=("Segoe UI", 15, "bold"), text_color=T.text).pack(anchor="w", pady=(18, 14))

        # subject load allocation
        content_card = ctk.CTkFrame(parent, fg_color=T.card, corner_radius=16,
                                    border_width=1, border_color=T.card_border)
        content_card.pack(fill="both", expand=True, pady=(0, 18))
        ci = ctk.CTkScrollableFrame(content_card, fg_color="transparent")
        ci.pack(fill="both", expand=True, padx=24, pady=18)

        ctk.CTkLabel(ci, text="SUBJECT LOAD ALLOCATION", font=("Segoe UI", 11, "bold"),
                     text_color=T.primary).pack(anchor="w", pady=(0, 10))
        sl    = plan.get("subject_load", {})
        subjs = plan.get("subjects", [])
        if sl and subjs:
            total = sum(sl.values())
            for s in subjs:
                h   = sl.get(s, 0)
                pct = h / total * 100 if total > 0 else 0
                ctk.CTkLabel(ci, text=f"• {s}: {h:.1f}h ({pct:.0f}%)",
                             font=("Segoe UI", 11), text_color=T.text).pack(anchor="w", pady=2)

        ctk.CTkLabel(ci, text="APPLIED RULES", font=("Segoe UI", 11, "bold"),
                     text_color=T.primary).pack(anchor="w", pady=(18, 10))
        for r in rules:
            ctk.CTkLabel(ci, text=f"• {r.get('description', r.get('rule_id',''))}",
                         font=("Segoe UI", 11), text_color=T.text,
                         wraplength=800, justify="left").pack(anchor="w", pady=2)

    # ═════════════════════════════════════════════════════════════════════════
    # PLAN INPUT VIEW
    # ═════════════════════════════════════════════════════════════════════════

    def show_plan_input_view(self):
        T = self.T
        con = ctk.CTkScrollableFrame(self.content_frame, fg_color="transparent")
        con.pack(fill="both", expand=True, padx=40, pady=40)
        ctk.CTkLabel(con, text="Generate Study Plan", font=("Segoe UI", 32, "bold"),
                     text_color=T.text).pack(anchor="w", pady=(0, 8))
        ctk.CTkLabel(con, text="Enter your study requirements for an optimised plan",
                     font=("Segoe UI", 14), text_color=T.muted).pack(anchor="w", pady=(0, 28))

        form = ctk.CTkFrame(con, fg_color=T.card, corner_radius=20,
                            border_width=1, border_color=T.card_border)
        form.pack(fill="x", pady=18)
        fi = ctk.CTkFrame(form, fg_color="transparent")
        fi.pack(fill="x", padx=40, pady=36)

        self.days_entry  = self._field(fi, "Days Until Exam",    "e.g. 14")
        session_len = self.settings.get("session_length_minutes", 50)
        self.hours_entry = self._field(fi, "Study Hours Per Day",
                                       f"e.g. 4  (default session: {session_len} min)")
        self._subjects_section(fi)
        self._learning_style_section(fi)

        ctk.CTkButton(fi, text="✦  Generate Study Plan", height=52, corner_radius=14,
                      fg_color=T.primary, hover_color=T.secondary,
                      font=("Segoe UI", 14, "bold"),
                      command=self.generate_plan).pack(fill="x", pady=(28, 0))

    def _field(self, parent, label, placeholder):
        T = self.T
        ctk.CTkLabel(parent, text=label, font=("Segoe UI", 13),
                     text_color=T.text, anchor="w").pack(fill="x", pady=(0, 6))
        entry = ctk.CTkEntry(parent, placeholder_text=placeholder, height=46,
                             corner_radius=12, fg_color=T.surface,
                             border_color=T.card_border, text_color=T.text,
                             placeholder_text_color=T.muted, font=("Segoe UI", 13))
        entry.pack(fill="x", pady=(0, 22))
        return entry

    def _subjects_section(self, parent):
        T = self.T
        ctk.CTkLabel(parent, text="Subjects & Difficulty", font=("Segoe UI", 13),
                     text_color=T.text, anchor="w").pack(fill="x", pady=(0, 8))
        self.subject_rows = []
        self.subjects_container = ctk.CTkFrame(parent, fg_color="transparent")
        self.subjects_container.pack(fill="x", pady=(0, 8))
        for s, d in [("Mathematics","Medium"),("Physics","Medium"),
                     ("Chemistry","Medium"),("Biology","Easy")]:
            self._add_subject_row(s, d)
        ctk.CTkButton(parent, text="+ Add Subject", height=34, corner_radius=8,
                      fg_color=T.surface, hover_color=T.card_hover,
                      font=("Segoe UI", 11), text_color=T.text,
                      border_width=1, border_color=T.card_border, width=140,
                      command=self._add_subject_row).pack(anchor="w", pady=(0, 22))

    def _add_subject_row(self, name="", diff="Medium"):
        T  = self.T
        rf = ctk.CTkFrame(self.subjects_container, fg_color="transparent")
        rf.pack(fill="x", pady=(0, 8))
        entry = ctk.CTkEntry(rf, placeholder_text="Subject name", height=40,
                             corner_radius=8, fg_color=T.surface,
                             border_color=T.card_border, text_color=T.text,
                             placeholder_text_color=T.muted, font=("Segoe UI", 11))
        entry.pack(side="left", fill="both", expand=True, padx=(0, 10))
        if name:
            entry.insert(0, name)
        dv = ctk.StringVar(value=diff)
        ctk.CTkOptionMenu(rf, values=["Easy", "Medium", "Hard"], variable=dv,
                          width=110, height=40, corner_radius=8,
                          fg_color=T.surface, button_color=T.primary,
                          button_hover_color=T.secondary,
                          dropdown_fg_color=T.card, dropdown_text_color=T.text,
                          text_color=T.text, font=("Segoe UI", 11)
                          ).pack(side="left", padx=(0, 10))
        ctk.CTkButton(rf, text="✕", width=40, height=40, corner_radius=8,
                      fg_color=T.red, hover_color="#c53030",
                      font=("Segoe UI", 11),
                      command=lambda: (rf.destroy(),
                                       self.subject_rows.__delitem__(
                                           next(i for i,r in enumerate(self.subject_rows)
                                                if r["frame"] == rf), ))
                      ).pack(side="left")
        self.subject_rows.append({"frame": rf, "entry": entry, "difficulty": dv})

    def _learning_style_section(self, parent):
        T = self.T
        ctk.CTkLabel(parent, text="Learning Style", font=("Segoe UI", 13),
                     text_color=T.text, anchor="w").pack(fill="x", pady=(0, 6))
        self.learning_style_var = ctk.StringVar(value="Visual")
        ctk.CTkOptionMenu(parent, values=["Visual", "Reading", "Practice", "Mixed"],
                          variable=self.learning_style_var, height=46, corner_radius=12,
                          fg_color=T.surface, button_color=T.primary,
                          button_hover_color=T.secondary,
                          dropdown_fg_color=T.card, dropdown_text_color=T.text,
                          text_color=T.text, font=("Segoe UI", 13)
                          ).pack(fill="x", pady=(0, 22))

    def generate_plan(self):
        try:
            days  = int(self.days_entry.get())
            hours = float(self.hours_entry.get())
        except ValueError:
            messagebox.showerror("Invalid Input", "Please enter numeric values for days and hours.")
            return

        subjects, diffs = [], {}
        for row in self.subject_rows:
            s = row["entry"].get().strip()
            if s:
                subjects.append(s)
                diffs[s] = row["difficulty"].get().lower()

        if days <= 0 or hours <= 0 or not subjects:
            messagebox.showwarning("Missing Data", "Please enter valid days, hours and at least one subject.")
            return

        user_input = {
            "days_until_exam": days, "hours_per_day": hours,
            "subjects": subjects, "subject_difficulties": diffs,
            "learning_style": self.learning_style_var.get(),
            "education_level": "University",
        }
        try:
            self.current_plan = self.engine.generate_study_plan(user_input)
            self.db.save_study_plan(self.user_data["id"], self.current_plan)
            rules_fired = len(self.current_plan.get("rules_applied", []))
            urgency     = self.current_plan.get("conclusions", {}).get("urgency", 0)
            messagebox.showinfo("Plan Generated! ✦",
                                f"Your study plan is ready.\n"
                                f"Rules applied: {rules_fired}\n"
                                f"Urgency level: {urgency}/5")
            self.switch_view("dashboard")
        except ValueError as e:
            messagebox.showerror("Input Error", str(e))

    # ═════════════════════════════════════════════════════════════════════════
    # HISTORY VIEW
    # ═════════════════════════════════════════════════════════════════════════

    def show_history_view(self):
        T  = self.T
        con = ctk.CTkScrollableFrame(self.content_frame, fg_color="transparent")
        con.pack(fill="both", expand=True, padx=40, pady=40)
        ctk.CTkLabel(con, text="Study Plan History", font=("Segoe UI", 32, "bold"),
                     text_color=T.text).pack(anchor="w", pady=(0, 28))

        plans = self.db.get_user_plans(self.user_data["id"])
        if not plans:
            ctk.CTkLabel(con, text="No previous plans found.",
                         font=("Segoe UI", 14), text_color=T.muted).pack(pady=40)
            return
        for plan in plans:
            pc = ctk.CTkFrame(con, fg_color=T.card, corner_radius=14,
                              border_width=1, border_color=T.card_border)
            pc.pack(fill="x", pady=8)
            pi = ctk.CTkFrame(pc, fg_color="transparent")
            pi.pack(fill="x", padx=24, pady=18)
            ctk.CTkLabel(
                pi,
                text=(f"Plan — {plan['plan_date']}  ·  "
                      f"{plan['total_hours']:.0f}h total  ·  "
                      f"{plan['subjects_count']} subjects  ·  "
                      f"urgency {plan['urgency']}/5"),
                font=("Segoe UI", 12), text_color=T.text, anchor="w",
            ).pack(side="left", fill="x", expand=True)
            ctk.CTkButton(pi, text="Load", width=80, height=34, corner_radius=8,
                          fg_color=T.primary, hover_color=T.secondary,
                          font=("Segoe UI", 11, "bold"),
                          command=lambda pid=plan["id"]: self._load_and_show(pid)
                          ).pack(side="right")

    def _load_and_show(self, plan_id):
        details = self.db.get_plan_details(plan_id)
        if details:
            self.current_plan = details
            self.switch_view("dashboard")

    # ─────────────────────────────────────────────────────────────────────────
    # LOGOUT
    # ─────────────────────────────────────────────────────────────────────────

    def logout(self):
        if messagebox.askyesno("Sign Out", "Are you sure you want to sign out?"):
            try:
                if Path(".device_token").exists():
                    Path(".device_token").unlink()
            except Exception:
                pass
            self.destroy()
