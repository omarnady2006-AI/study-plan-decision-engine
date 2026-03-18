#!/usr/bin/env python3
"""
Study Plan Assistant
====================
Aurora Purple Edition — powered by a formally-correct Rule-Based Expert System.

Run:
    python main.py
Install:
    pip install -r requirements.txt
"""

import sys
from pathlib import Path

# Ensure project root is importable before any UI import
sys.path.insert(0, str(Path(__file__).parent))


def run_app() -> None:
    try:
        import customtkinter as ctk
    except ImportError:
        print("ERROR: customtkinter not found. Run: pip install -r requirements.txt")
        sys.exit(1)

    # Set global defaults before any window is created
    ctk.set_default_color_theme("blue")   # base; aurora colors override per-widget

    from ui.login import LoginWindow
    app = LoginWindow()
    app.mainloop()


if __name__ == "__main__":
    run_app()
