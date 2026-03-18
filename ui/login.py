"""
ui/login.py
-----------
Aurora Purple Login + Account Creation Window.
Loads the user's saved appearance mode on startup.
"""

import customtkinter as ctk
from tkinter import messagebox
import re, json, os, uuid
from pathlib import Path

import sys
_PROJ = Path(__file__).parent.parent
if str(_PROJ) not in sys.path:
    sys.path.insert(0, str(_PROJ))

from db import Database
from ui.theme import Theme
from app.settings_store import SettingsStore, _SETTINGS_FILE


def _global_appearance() -> str:
    """Read the global appearance mode from settings without a user context."""
    try:
        if _SETTINGS_FILE.exists():
            data = json.loads(_SETTINGS_FILE.read_text())
            return data.get("global", {}).get("appearance_mode", "dark")
    except Exception:
        pass
    return "dark"


class LoginWindow(ctk.CTk):
    _shared_db  = Database()
    TOKEN_FILE  = ".device_token"

    def __init__(self):
        # Apply saved appearance BEFORE constructing any widgets
        _mode = _global_appearance()
        ctk.set_appearance_mode(_mode)

        super().__init__()
        self.db    = LoginWindow._shared_db
        self.theme = Theme(mode=_mode)

        self.title("Study Plan Assistant — Login")
        self.geometry("500x640")
        self.resizable(False, False)
        self.configure(fg_color=self.theme.bg)

        self.remember_var = ctk.BooleanVar(value=False)
        self.check_auto_login()
        self.build_ui()

    # ── UI ────────────────────────────────────────────────────────────────────

    def build_ui(self):
        T = self.theme

        outer = ctk.CTkFrame(self, fg_color=T.card, corner_radius=24,
                             border_width=1, border_color=T.card_border)
        outer.pack(padx=36, pady=36, fill="both", expand=True)

        # ── aurora badge ──────────────────────────────────────────────────────
        badge = ctk.CTkFrame(outer, fg_color=T.primary, corner_radius=20,
                             width=64, height=64)
        badge.pack(pady=(36, 0))
        badge.pack_propagate(False)
        ctk.CTkLabel(badge, text="✦", font=("Segoe UI", 28, "bold"),
                     text_color="#FFFFFF").pack(expand=True)

        ctk.CTkLabel(outer, text="Welcome Back",
                     font=("Segoe UI", 28, "bold"), text_color=T.text).pack(pady=(16, 4))
        ctk.CTkLabel(outer, text="Sign in to your study dashboard",
                     font=("Segoe UI", 13), text_color=T.muted).pack(pady=(0, 28))

        # ── fields ────────────────────────────────────────────────────────────
        PAD = 40
        self.email_entry = ctk.CTkEntry(
            outer, placeholder_text="Email address", height=48, corner_radius=12,
            fg_color=T.surface, border_color=T.card_border, text_color=T.text,
            placeholder_text_color=T.muted, font=("Segoe UI", 13))
        self.email_entry.pack(fill="x", padx=PAD, pady=(0, 12))

        self.password_entry = ctk.CTkEntry(
            outer, placeholder_text="Password", show="●", height=48, corner_radius=12,
            fg_color=T.surface, border_color=T.card_border, text_color=T.text,
            placeholder_text_color=T.muted, font=("Segoe UI", 13))
        self.password_entry.pack(fill="x", padx=PAD, pady=(0, 16))

        # ── remember device ───────────────────────────────────────────────────
        chk_frame = ctk.CTkFrame(outer, fg_color="transparent")
        chk_frame.pack(fill="x", padx=PAD, pady=(0, 20))
        self.remember_check = ctk.CTkCheckBox(
            chk_frame, text="Remember this device",
            variable=self.remember_var, onvalue=True, offvalue=False,
            font=("Segoe UI", 12), text_color=T.muted,
            checkbox_width=20, checkbox_height=20,
            fg_color=T.primary, hover_color=T.secondary,
            checkmark_color="#FFFFFF")
        self.remember_check.pack(anchor="w")

        # ── buttons ───────────────────────────────────────────────────────────
        ctk.CTkButton(
            outer, text="Sign In", height=50, corner_radius=12,
            fg_color=T.primary, hover_color=T.secondary,
            font=("Segoe UI", 14, "bold"), text_color="#FFFFFF",
            command=self.login
        ).pack(fill="x", padx=PAD, pady=(0, 12))

        ctk.CTkButton(
            outer, text="Create New Account", height=44, corner_radius=12,
            fg_color=T.surface, hover_color=T.card_hover,
            font=("Segoe UI", 13), text_color=T.text,
            border_width=1, border_color=T.card_border,
            command=self.open_create_account
        ).pack(fill="x", padx=PAD, pady=(0, 28))

        # ── theme toggle ──────────────────────────────────────────────────────
        toggle_frame = ctk.CTkFrame(outer, fg_color="transparent")
        toggle_frame.pack(pady=(0, 12))
        icon = "☀" if self.theme.is_dark() else "☾"
        label = "Light Mode" if self.theme.is_dark() else "Dark Mode"
        ctk.CTkButton(
            toggle_frame, text=f"{icon}  {label}", height=32, width=140,
            corner_radius=10, fg_color="transparent", hover_color=T.card_hover,
            font=("Segoe UI", 11), text_color=T.muted,
            border_width=1, border_color=T.card_border,
            command=self._toggle_theme
        ).pack()

        self.password_entry.bind("<Return>", lambda _: self.login())

    def _toggle_theme(self):
        self.theme.toggle()
        # Save to global settings
        try:
            data = {}
            if _SETTINGS_FILE.exists():
                data = json.loads(_SETTINGS_FILE.read_text())
            data.setdefault("global", {})["appearance_mode"] = self.theme.mode
            _SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
            _SETTINGS_FILE.write_text(json.dumps(data, indent=2))
        except Exception:
            pass
        # Rebuild the window
        for w in self.winfo_children():
            w.destroy()
        self.configure(fg_color=self.theme.bg)
        self.build_ui()

    # ── auth ──────────────────────────────────────────────────────────────────

    def login(self):
        email    = self.email_entry.get().strip()
        password = self.password_entry.get()
        if not email or not password:
            messagebox.showwarning("Missing Fields", "Please enter your email and password.")
            return
        user = self.db.login_user(email, password)
        if user:
            if self.remember_var.get():
                self._save_token(user["id"])
            self.destroy()
            from ui.dashboard import DashboardWindow
            DashboardWindow(user, initial_mode=self.theme.mode).mainloop()
        else:
            messagebox.showerror("Login Failed", "Incorrect email or password.")

    def _save_token(self, user_id):
        try:
            token_data = {"token": str(uuid.uuid4()), "user_id": user_id}
            Path(self.TOKEN_FILE).write_text(json.dumps(token_data))
        except Exception:
            pass

    def _load_token(self):
        try:
            if Path(self.TOKEN_FILE).exists():
                data = json.loads(Path(self.TOKEN_FILE).read_text())
                return data.get("user_id")
        except Exception:
            pass
        return None

    def check_auto_login(self):
        uid = self._load_token()
        if uid:
            user = self.db.get_user_by_id(uid)
            if user:
                self.destroy()
                from ui.dashboard import DashboardWindow
                DashboardWindow(user, initial_mode=self.theme.mode).mainloop()

    def open_create_account(self):
        CreateAccountWindow(self.theme)


# ── Account creation ──────────────────────────────────────────────────────────

class CreateAccountWindow(ctk.CTkToplevel):
    def __init__(self, theme: Theme):
        super().__init__()
        self.db    = LoginWindow._shared_db
        self.theme = theme
        self.title("Create Account")
        self.geometry("500x560")
        self.resizable(False, False)
        self.configure(fg_color=self.theme.bg)
        self.build_ui()

    def build_ui(self):
        T = self.theme
        outer = ctk.CTkFrame(self, fg_color=T.card, corner_radius=24,
                             border_width=1, border_color=T.card_border)
        outer.pack(padx=30, pady=30, fill="both", expand=True)

        badge = ctk.CTkFrame(outer, fg_color=T.tertiary, corner_radius=20,
                             width=64, height=64)
        badge.pack(pady=(36, 0))
        badge.pack_propagate(False)
        ctk.CTkLabel(badge, text="✦", font=("Segoe UI", 28, "bold"),
                     text_color="#FFFFFF").pack(expand=True)

        ctk.CTkLabel(outer, text="Create Account",
                     font=("Segoe UI", 26, "bold"), text_color=T.text).pack(pady=(16, 4))
        ctk.CTkLabel(outer, text="Start your aurora study journey",
                     font=("Segoe UI", 13), text_color=T.muted).pack(pady=(0, 28))

        PAD = 40
        for placeholder, attr in [
            ("Username", "username_entry"),
            ("Email address", "email_entry"),
        ]:
            e = ctk.CTkEntry(outer, placeholder_text=placeholder, height=48,
                             corner_radius=12, fg_color=T.surface,
                             border_color=T.card_border, text_color=T.text,
                             placeholder_text_color=T.muted, font=("Segoe UI", 13))
            e.pack(fill="x", padx=PAD, pady=(0, 12))
            setattr(self, attr, e)

        self.password_entry = ctk.CTkEntry(
            outer, placeholder_text="Password", show="●", height=48,
            corner_radius=12, fg_color=T.surface, border_color=T.card_border,
            text_color=T.text, placeholder_text_color=T.muted, font=("Segoe UI", 13))
        self.password_entry.pack(fill="x", padx=PAD, pady=(0, 24))

        ctk.CTkButton(
            outer, text="Create Account", height=50, corner_radius=12,
            fg_color=T.primary, hover_color=T.secondary,
            font=("Segoe UI", 14, "bold"), text_color="#FFFFFF",
            command=self.create_account
        ).pack(fill="x", padx=PAD, pady=(0, 28))

    def create_account(self):
        username = self.username_entry.get().strip()
        email    = self.email_entry.get().strip()
        password = self.password_entry.get()
        if not all([username, email, password]):
            messagebox.showwarning("Missing Fields", "Please fill in all fields.")
            return
        if not re.match(r"[^@]+@[^@]+\.[^@]+", email):
            messagebox.showwarning("Invalid Email", "Please enter a valid email address.")
            return
        user = self.db.create_user(username, email, password)
        if user:
            messagebox.showinfo("Account Created", f"Welcome, {username}! You can now log in.")
            self.destroy()
        else:
            messagebox.showerror("Error", "That email is already registered.")
