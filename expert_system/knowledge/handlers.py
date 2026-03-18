"""
knowledge/handlers.py
---------------------
Domain-specific computation handlers for the study-plan expert system.

Refactored from: ES_original/rules.py
  (_calculate_subject_load, _adjust_hours_per_subject, and the lambda
   actions embedded in Rule objects)
  ES_original/facts.py
  (StudentFacts._normalize_difficulties, from_user_input derived fields)

Handlers are plain callables with the signature:

    def handler_name(memory: WorkingMemory) -> Dict[str, Any]:
        ...
        return {"derived_fact": value, ...}

They are called by RuleEngine when a rule fires a "call" action.  The
return dict records every fact that was modified (used by the trace).

HANDLER_REGISTRY maps handler names (as referenced in rules.yaml) to
their implementations.  Any new handler must be added to this dict.

Design principles
-----------------
- Handlers are pure functions of WorkingMemory (no global state).
- They MUST use memory.assert_fact(..., source="inferred") for any
  facts they set — never direct attribute assignment.
- They should be short, focused, and easy to unit-test independently.
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from ..core.working_memory import WorkingMemory

log = logging.getLogger(__name__)


# ── Handler implementations ───────────────────────────────────────────────────

def compute_total_hours(memory: WorkingMemory) -> Dict[str, Any]:
    """
    Derive:
      total_hours_available = days_until_exam × hours_per_day
      total_hours_required  = len(subjects) × 20  (20h per subject baseline)

    Refactored from: StudentFacts.from_user_input()
    """
    days = memory.get_value("days_until_exam", 0)
    hours_per_day = memory.get_value("hours_per_day", 0)
    subjects = memory.get_value("subjects", [])

    total_available = round(float(days) * float(hours_per_day), 2)
    total_required = len(subjects) * 20

    memory.assert_fact("total_hours_available", total_available, source="inferred")
    memory.assert_fact("total_hours_required", total_required, source="inferred")

    return {
        "total_hours_available": total_available,
        "total_hours_required": total_required,
    }


def normalize_difficulties(memory: WorkingMemory) -> Dict[str, Any]:
    """
    Convert text difficulty labels to numeric codes:
      "easy"   → 1
      "medium" → 2
      "hard"   → 3
      (default)  → 2

    Refactored from: StudentFacts._normalize_difficulties()
    """
    difficulty_map = {"easy": 1, "medium": 2, "hard": 3}
    raw: Dict[str, Any] = memory.get_value("subject_difficulties", {})

    normalized: Dict[str, int] = {}
    for subject, diff in raw.items():
        if isinstance(diff, str):
            normalized[subject] = difficulty_map.get(diff.lower(), 2)
        elif isinstance(diff, (int, float)):
            normalized[subject] = int(diff)
        else:
            normalized[subject] = 2

    memory.assert_fact(
        "subject_difficulties_normalized", normalized, source="inferred"
    )
    return {"subject_difficulties_normalized": normalized}


def calculate_subject_load(memory: WorkingMemory) -> Dict[str, Any]:
    """
    Allocate daily study hours to each subject using difficulty weighting.

    Allocation rules (preserved from original):
      Hard   (3): base × 1.30
      Medium (2): base × 1.00
      Easy   (1): base × 0.80
      Urgency boost: if days_until_exam < 14 and subject is Hard → × 1.15 extra

    Final hours are normalised so the total per-subject sum equals
    hours_per_day (proportional allocation).

    Refactored from: ES_original/rules.py  _calculate_subject_load()
    """
    subjects: list = memory.get_value("subjects", [])
    difficulties: Dict[str, int] = memory.get_value(
        "subject_difficulties_normalized", {}
    )
    hours_per_day: float = float(memory.get_value("hours_per_day", 0))
    days_until_exam: int = int(memory.get_value("days_until_exam", 0))

    if not subjects or hours_per_day <= 0:
        return {}

    n = len(subjects)
    weights: Dict[str, float] = {}

    for subject in subjects:
        diff = difficulties.get(subject, 2)
        base = hours_per_day / n

        if diff == 3:
            allocated = base * 1.30
        elif diff == 1:
            allocated = base * 0.80
        else:
            allocated = base * 1.00

        # Urgency boost for hard subjects close to exam
        if days_until_exam < 14 and diff == 3:
            allocated *= 1.15

        weights[subject] = allocated

    total_weight = sum(weights.values())

    subject_load: Dict[str, float] = {}
    if total_weight > 0:
        for subject in subjects:
            proportional = (weights[subject] / total_weight) * hours_per_day
            subject_load[subject] = round(proportional, 2)

    memory.assert_fact("subject_load", subject_load, source="inferred")
    log.debug("Subject load calculated: %s", subject_load)
    return {"subject_load": subject_load}


def adjust_hours_for_scaling(memory: WorkingMemory) -> Dict[str, Any]:
    """
    Scale down per-subject hours proportionally when total available
    hours are less than the baseline required hours.

    Refactored from: ES_original/rules.py  _adjust_hours_per_subject()
    """
    total_available: float = memory.get_value("total_hours_available", 0)
    total_required: float = memory.get_value("total_hours_required", 1)
    subject_load: Dict[str, float] = memory.get_value("subject_load", {})

    if not subject_load or total_required <= 0:
        return {}

    scale_factor = min(1.0, total_available / total_required)

    adjusted: Dict[str, float] = {
        subject: round(hours * scale_factor, 2)
        for subject, hours in subject_load.items()
    }

    memory.assert_fact("subject_load", adjusted, source="inferred")
    log.debug(
        "Subject load scaled by %.2f: %s", scale_factor, adjusted
    )
    return {"subject_load": adjusted}


def reduce_confidence_for_fatigue(memory: WorkingMemory) -> Dict[str, Any]:
    """
    Apply a −10 confidence penalty when fatigue risk is present.

    New interaction rule introduced in the refactored system to demonstrate
    cross-domain fact interactions.
    """
    current_confidence: int = int(memory.get_value("confidence_score", 50))
    new_confidence = max(0, current_confidence - 10)
    memory.assert_fact("confidence_score", new_confidence, source="inferred")
    log.debug(
        "Confidence reduced for fatigue: %d → %d", current_confidence, new_confidence
    )
    return {"confidence_score": new_confidence}


# ── Registry ──────────────────────────────────────────────────────────────────

HANDLER_REGISTRY: Dict[str, Any] = {
    "compute_total_hours": compute_total_hours,
    "normalize_difficulties": normalize_difficulties,
    "calculate_subject_load": calculate_subject_load,
    "adjust_hours_for_scaling": adjust_hours_for_scaling,
    "reduce_confidence_for_fatigue": reduce_confidence_for_fatigue,
}
