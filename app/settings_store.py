"""
app/settings_store.py
---------------------
Persistent settings backend — only settings that genuinely do something.

5 real settings
---------------
  dark_mode              Toggle aurora dark / light theme
  show_analytics         Show or hide the charts panel in the dashboard
  compact_view           Tighten padding throughout the dashboard
  weekly_goal_hours      Target study hours per week (shown in Home stats)
  session_length_minutes Default session length (shown as hint in Plan form)

Storage: data/settings.json  (JSON, per-user + global section)
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, Tuple

_DATA_DIR      = Path(__file__).parent.parent / "data"
_SETTINGS_FILE = _DATA_DIR / "settings.json"

# ── defaults ──────────────────────────────────────────────────────────────────
_GLOBAL_DEFAULTS: Dict[str, Any] = {
    "appearance_mode": "dark",
}

_USER_DEFAULTS: Dict[str, Any] = {
    "dark_mode":              True,
    "show_analytics":         True,
    "compact_view":           False,
    "weekly_goal_hours":      20,
    "session_length_minutes": 50,
}

# Metadata drives the settings UI and search
SETTINGS_META: Dict[str, Dict[str, str]] = {
    "dark_mode": {
        "label":   "Dark Mode",
        "desc":    "Switch between Aurora dark and light theme",
        "section": "Appearance",
        "type":    "toggle",
    },
    "show_analytics": {
        "label":   "Show Analytics Charts",
        "desc":    "Display the study timeline and subject heatmap on the dashboard",
        "section": "Dashboard",
        "type":    "toggle",
    },
    "compact_view": {
        "label":   "Compact View",
        "desc":    "Reduce padding to fit more content on screen",
        "section": "Dashboard",
        "type":    "toggle",
    },
    "weekly_goal_hours": {
        "label":   "Weekly Study Goal (hours)",
        "desc":    "Target hours per week shown in your Home overview",
        "section": "Study Goals",
        "type":    "value",
    },
    "session_length_minutes": {
        "label":   "Default Session Length (minutes)",
        "desc":    "Shown as a hint when generating a new study plan",
        "section": "Study Goals",
        "type":    "value",
    },
}


class SettingsStore:
    def __init__(self, user_id: int) -> None:
        self._uid = str(user_id)
        _DATA_DIR.mkdir(parents=True, exist_ok=True)
        self._ensure_defaults()

    def get(self, key: str, default: Any = None) -> Any:
        data = self._load()
        val  = data.get("users", {}).get(self._uid, {}).get(key)
        if val is not None:
            return val
        return default if default is not None else _USER_DEFAULTS.get(key)

    def get_all(self) -> Dict[str, Any]:
        stored = self._load().get("users", {}).get(self._uid, {})
        merged = dict(_USER_DEFAULTS)
        merged.update(stored)
        return merged

    def get_global(self, key: str, default: Any = None) -> Any:
        return self._load().get("global", {}).get(key, default)

    def set(self, key: str, value: Any) -> None:
        if key not in _USER_DEFAULTS:
            return
        data = self._load()
        data.setdefault("users", {}).setdefault(self._uid, {})[key] = value
        self._save(data)

    def set_global(self, key: str, value: Any) -> None:
        data = self._load()
        data.setdefault("global", {})[key] = value
        self._save(data)

    def reset_to_defaults(self) -> None:
        data = self._load()
        data.setdefault("users", {})[self._uid] = deepcopy(_USER_DEFAULTS)
        self._save(data)

    def search(self, query: str) -> List[Tuple[str, dict, Any]]:
        q = query.lower().strip()
        if not q:
            return []
        results = []
        for key, meta in SETTINGS_META.items():
            score = 0
            if   q in meta.get("label",   "").lower(): score = 3
            elif q in meta.get("section", "").lower(): score = 2
            elif q in meta.get("desc",    "").lower(): score = 1
            if score:
                results.append((score, key, meta, self.get(key)))
        results.sort(key=lambda x: -x[0])
        return [(k, m, v) for _, k, m, v in results]

    def _ensure_defaults(self) -> None:
        data    = self._load()
        changed = False
        if "global" not in data:
            data["global"] = deepcopy(_GLOBAL_DEFAULTS)
            changed = True
        user = data.setdefault("users", {}).setdefault(self._uid, {})
        for k, v in _USER_DEFAULTS.items():
            if k not in user:
                user[k] = v
                changed = True
        if changed:
            self._save(data)

    def _load(self) -> dict:
        if not _SETTINGS_FILE.exists():
            return {"global": deepcopy(_GLOBAL_DEFAULTS), "users": {}}
        try:
            return json.loads(_SETTINGS_FILE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {"global": deepcopy(_GLOBAL_DEFAULTS), "users": {}}

    def _save(self, data: dict) -> None:
        _DATA_DIR.mkdir(parents=True, exist_ok=True)
        _SETTINGS_FILE.write_text(
            json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
        )
