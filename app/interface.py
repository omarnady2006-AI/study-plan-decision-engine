"""
app/interface.py
----------------
Data contract layer between the UI and the reasoning engine.

Responsibilities
----------------
1. INPUT CONTRACT  — translate raw UI form data into typed engine facts
2. OUTPUT CONTRACT — extract every field the dashboard UI consumes from
                     the engine's working memory and reasoning trace
3. VISUALIZATION   — build timeline and heatmap data from derived facts

This module contains ONLY pure functions (no classes, no UI, no I/O).
All functions are deterministic: identical inputs → identical outputs.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

# ── Type aliases ──────────────────────────────────────────────────────────────
UserInput    = Dict[str, Any]   # raw form data from the UI
FactDict     = Dict[str, Any]   # facts to assert into the engine
PlanDict     = Dict[str, Any]   # structured plan returned to the UI


# ═══════════════════════════════════════════════════════════════════════════════
# INPUT CONTRACT
# ═══════════════════════════════════════════════════════════════════════════════

def build_facts(user_input: UserInput) -> FactDict:
    """
    Convert raw UI form data into a clean fact dictionary for the engine.

    Validates and coerces all values.  Raises ValueError on bad input so
    the UI can display a friendly error rather than a traceback.

    Parameters
    ----------
    user_input : dict with keys:
        days_until_exam    : int  ≥ 1
        hours_per_day      : float  0.5 – 24.0
        subjects           : list[str]  at least 1
        subject_difficulties: dict[str, str]  values in {easy, medium, hard}
        learning_style     : str  in {Visual, Reading, Practice, Mixed}
        education_level    : str  (optional, default 'University')

    Returns
    -------
    dict  — ready to pass to WorkingMemory.load_facts()
    """
    # ── days_until_exam ───────────────────────────────────────────────────────
    days = int(user_input.get("days_until_exam", 0))
    if days <= 0:
        raise ValueError("Days until exam must be a positive integer.")

    # ── hours_per_day ─────────────────────────────────────────────────────────
    hours = float(user_input.get("hours_per_day", 0))
    if hours <= 0 or hours > 24:
        raise ValueError("Hours per day must be between 0.5 and 24.")

    # ── subjects ──────────────────────────────────────────────────────────────
    subjects: List[str] = [
        s.strip() for s in user_input.get("subjects", []) if str(s).strip()
    ]
    if not subjects:
        raise ValueError("At least one subject is required.")

    # ── subject_difficulties ──────────────────────────────────────────────────
    raw_diffs: dict = user_input.get("subject_difficulties", {})
    VALID_DIFFS = {"easy", "medium", "hard"}
    difficulties: Dict[str, str] = {}
    for subject in subjects:
        d = str(raw_diffs.get(subject, "medium")).lower().strip()
        difficulties[subject] = d if d in VALID_DIFFS else "medium"

    # ── learning_style ────────────────────────────────────────────────────────
    VALID_STYLES = {"Visual", "Reading", "Practice", "Mixed"}
    style = str(user_input.get("learning_style", "Mixed")).strip()
    if style not in VALID_STYLES:
        style = "Mixed"

    # ── education_level ───────────────────────────────────────────────────────
    education = str(user_input.get("education_level", "University")).strip() or "University"

    return {
        "days_until_exam":        days,
        "hours_per_day":          hours,
        "subjects":               subjects,
        "subject_difficulties":   difficulties,
        "learning_style":         style,
        "education_level":        education,
    }


# ═══════════════════════════════════════════════════════════════════════════════
# OUTPUT CONTRACT
# ═══════════════════════════════════════════════════════════════════════════════

def extract_plan(
    memory,          # WorkingMemory — post inference
    trace,           # ReasoningTrace — from forward_chain()
    user_input: UserInput,
) -> PlanDict:
    """
    Build the complete plan dict the dashboard UI expects.

    Every key accessed in ui_dashboard.py is guaranteed to be present
    (with a safe default) even if the engine didn't derive it.

    Parameters
    ----------
    memory     : WorkingMemory after forward_chain() completed.
    trace      : ReasoningTrace returned by forward_chain().
    user_input : The original fact dict (so we can echo it back).

    Returns
    -------
    PlanDict — the single structured dict saved to the DB and displayed.
    """
    # ── shorthand helpers ─────────────────────────────────────────────────────
    def get(fact: str, default: Any = None) -> Any:
        return memory.get_value(fact) if memory.has_fact(fact) else default

    # ── user facts (echoed verbatim) ──────────────────────────────────────────
    subjects:         List[str]       = user_input.get("subjects", [])
    days:             int             = int(user_input.get("days_until_exam", 1))
    hours_per_day:    float           = float(user_input.get("hours_per_day", 1.0))
    learning_style:   str             = user_input.get("learning_style", "Mixed")
    education_level:  str             = user_input.get("education_level", "University")
    difficulties:     Dict[str, str]  = user_input.get("subject_difficulties", {})

    # ── engine-derived facts ──────────────────────────────────────────────────
    urgency:          int   = int(get("urgency", 3))
    stress_level:     str   = str(get("stress_level", "medium"))
    plan_type:        str   = str(get("plan_type",   "Regular"))
    fatigue_risk:     bool  = bool(get("fatigue_risk", False))
    confidence_score: int   = int(get("confidence_score", 50))
    scaling_required: bool  = bool(get("scaling_required", False))
    total_available:  float = float(get("total_hours_available", days * hours_per_day))

    # ── subject load ──────────────────────────────────────────────────────────
    raw_load: Dict[str, float] = dict(get("subject_load", {}) or {})
    # Convert from daily → total-hours and ensure every subject is present
    subject_load_total: Dict[str, float] = _compute_total_subject_load(
        raw_load, subjects, days
    )

    # ── applied rules ─────────────────────────────────────────────────────────
    rules_applied = _extract_rules_applied(trace)

    # ── visualization data ────────────────────────────────────────────────────
    timeline_data = _build_timeline(days, hours_per_day, urgency)
    heatmap_data  = _build_heatmap(subjects, subject_load_total, days)

    now = datetime.now()

    return {
        # ── user inputs (mirrored) ────────────────────────────────────────────
        "days_until_exam":      days,
        "hours_per_day":        hours_per_day,
        "subjects":             subjects,
        "subjects_count":       len(subjects),
        "subject_difficulties": difficulties,
        "difficulties":         difficulties,      # alias used by top-subject panel
        "learning_style":       learning_style,
        "education_level":      education_level,
        "total_hours":          round(total_available, 1),

        # ── metadata ─────────────────────────────────────────────────────────
        "plan_date":   now.strftime("%Y-%m-%d"),
        "timestamp":   now.isoformat(),

        # ── engine conclusions ────────────────────────────────────────────────
        "urgency_level":   urgency,       # used by workload panel
        "stress_level":    stress_level,  # used by workload panel
        "subject_load":    subject_load_total,

        # ── visualization ─────────────────────────────────────────────────────
        "timeline_data":  timeline_data,
        "heatmap_data":   heatmap_data,

        # ── audit trail ───────────────────────────────────────────────────────
        "rules_applied":    rules_applied,
        "explanation_text": _build_explanation_text(
            rules_applied, urgency, stress_level, plan_type,
            confidence_score, scaling_required,
        ),

        # ── structured conclusions (also stored in DB) ────────────────────────
        "conclusions": {
            "urgency":          urgency,
            "plan_type":        plan_type,
            "fatigue_risk":     fatigue_risk,
            "scaling_required": scaling_required,
            "confidence_score": confidence_score,
        },

        # ── raw fact snapshot (used by smart-recommendations panel) ───────────
        "facts": {
            "days_until_exam": days,
            "hours_per_day":   hours_per_day,
            "subjects":        subjects,
            "learning_style":  learning_style,
        },
    }


# ═══════════════════════════════════════════════════════════════════════════════
# PRIVATE HELPERS
# ═══════════════════════════════════════════════════════════════════════════════

def _compute_total_subject_load(
    daily_load: Dict[str, float],
    subjects:   List[str],
    days:       int,
) -> Dict[str, float]:
    """
    Convert per-day subject hours to total hours over the exam period.

    If the engine produced a `subject_load` that already looks like totals
    (values >> hours/day), we keep them as-is.  Otherwise we multiply by days.
    """
    if not daily_load:
        # Fallback: distribute total hours evenly
        equal_daily = 1.0 / max(1, len(subjects))
        return {s: round(equal_daily * days, 1) for s in subjects}

    # Heuristic: if max value ≤ 24 it's a per-day figure, multiply by days
    max_val = max(daily_load.values(), default=0)
    multiplier = days if max_val <= 24 else 1

    result: Dict[str, float] = {}
    for subject in subjects:
        result[subject] = round(daily_load.get(subject, 0.5) * multiplier, 1)
    return result


def _extract_rules_applied(trace) -> List[Dict[str, str]]:
    """
    Extract a deduped, ordered list of rules that fired from the trace.

    Returns [{rule_id, description}, ...].
    """
    seen = set()
    rules = []
    for entry in getattr(trace, "_entries", []):
        rid = getattr(entry, "rule_id", "")
        if rid and rid not in seen:
            seen.add(rid)
            rules.append({
                "rule_id":     rid,
                "description": getattr(entry, "rule_description", rid),
            })
    return rules


def _build_timeline(days: int, hours_per_day: float, urgency: int) -> List[Dict]:
    """
    Build a daily study-hours timeline over the exam period.

    The pattern is shaped by urgency: low urgency = gradual ramp-up,
    high urgency = flat intensive schedule.

    Returns [{day, hours}, ...] for each day 1..days.
    """
    timeline = []
    for d in range(1, days + 1):
        progress = d / max(1, days)

        if urgency >= 4:
            # Flat intensive: slight increase toward exam
            intensity = 0.85 + 0.15 * progress
        elif urgency == 3:
            # Ramp-up: start lighter, finish harder
            intensity = 0.7 + 0.3 * progress
        else:
            # Wave pattern: lower urgency, study at your own pace
            intensity = 0.6 + 0.2 * math.sin(progress * math.pi)

        daily_hours = round(hours_per_day * intensity, 2)
        timeline.append({"day": d, "hours": daily_hours})

    return timeline


def _build_heatmap(
    subjects:      List[str],
    subject_load:  Dict[str, float],
    days:          int,
) -> List[Dict]:
    """
    Build a weekly heatmap: for each subject, distribute its daily hours
    across the 7 days of the week (0=Mon .. 6=Sun).

    Returns [{subject, days: [hours_mon .. hours_sun]}, ...].
    """
    # Weights: Mon-Fri heavier, weekends lighter
    day_weights = [1.2, 1.1, 1.0, 1.1, 1.2, 0.6, 0.6]
    w_sum = sum(day_weights)

    heatmap = []
    for subject in subjects:
        total = subject_load.get(subject, 0)
        # Spread total hours across days proportionally to day_weights
        weekly = [round(total * w / w_sum, 2) for w in day_weights]
        heatmap.append({"subject": subject, "days": weekly})

    return heatmap


def _build_explanation_text(
    rules_applied:    List[Dict],
    urgency:          int,
    stress_level:     str,
    plan_type:        str,
    confidence_score: int,
    scaling_required: bool,
) -> str:
    """Build a human-readable summary of the inference run."""
    lines = [
        f"Expert System Inference Summary",
        f"{'═' * 40}",
        f"Rules applied    : {len(rules_applied)}",
        f"Urgency level    : {urgency}/5",
        f"Stress level     : {stress_level.capitalize()}",
        f"Plan type        : {plan_type}",
        f"Confidence score : {confidence_score}%",
        f"Scaling required : {'Yes' if scaling_required else 'No'}",
        "",
        "Applied rules:",
    ]
    for r in rules_applied:
        lines.append(f"  • {r['description']}")
    return "\n".join(lines)
