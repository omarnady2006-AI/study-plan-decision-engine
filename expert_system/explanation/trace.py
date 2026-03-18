"""
explanation/trace.py
--------------------
ReasoningTrace — a structured record of every inference step.

Refactored from: ES_original/facts.py  (inference_trace list)
                 ES_original/knowledge_base.py  (generate_explanation)
  - Original stored raw dicts in a flat list with no structure.
  - New design: typed entries with full derivation graph so the
    Explainer can answer WHY and WHY NOT queries.

Data model
----------
TraceEntry      – one rule firing: which rule, which facts matched,
                  which facts were derived, which cycle it happened in.
CycleSummary    – summary of one forward-chaining cycle.
ReasoningTrace  – container for all entries + derivation index.

Derivation graph
----------------
_fact_derivation : Dict[str, str]
    Maps each derived fact name to the ID of the rule that last produced it.
    Allows get_derivation_path() to walk backwards from a goal fact through
    its producing rules to the root user-supplied facts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple


# ── TraceEntry ────────────────────────────────────────────────────────────────

@dataclass
class TraceEntry:
    """A record of a single rule activation."""

    step: int                             # global step counter
    cycle: int                            # inference cycle number
    rule_id: str
    rule_description: str
    matched_facts: Dict[str, Any]         # conditions that held
    derived_facts: Dict[str, Any]         # facts asserted by actions
    timestamp: datetime = field(default_factory=datetime.now)

    def to_dict(self) -> dict:
        return {
            "step": self.step,
            "cycle": self.cycle,
            "rule_id": self.rule_id,
            "rule_description": self.rule_description,
            "matched_facts": self.matched_facts,
            "derived_facts": self.derived_facts,
            "timestamp": self.timestamp.isoformat(),
        }

    def __repr__(self) -> str:
        return (
            f"TraceEntry(step={self.step}, cycle={self.cycle}, "
            f"rule={self.rule_id!r}, "
            f"derived={list(self.derived_facts)})"
        )


# ── CycleSummary ──────────────────────────────────────────────────────────────

@dataclass
class CycleSummary:
    """Summary of one complete forward-chaining cycle."""

    cycle: int
    rules_fired: List[str]
    message: str
    timestamp: datetime = field(default_factory=datetime.now)

    def to_dict(self) -> dict:
        return {
            "cycle": self.cycle,
            "rules_fired": self.rules_fired,
            "message": self.message,
            "timestamp": self.timestamp.isoformat(),
        }


# ── ReasoningTrace ────────────────────────────────────────────────────────────

class ReasoningTrace:
    """
    Container for the complete reasoning history of one inference run.

    Provides:
    - Ordered entry list (by step)
    - Derivation index (fact → rule that last derived it)
    - Cycle summaries
    - Navigation helpers (get_derivation_path, etc.)
    """

    def __init__(self) -> None:
        self._entries: List[TraceEntry] = []
        self._cycle_summaries: List[CycleSummary] = []
        self._fact_derivation: Dict[str, str] = {}    # fact_name → rule_id
        self._step_counter: int = 0
        self._created_at: datetime = datetime.now()

    # ── recording ─────────────────────────────────────────────────────────────

    def record_firing(
        self,
        rule_id: str,
        rule_description: str,
        cycle: int,
        matched_facts: Dict[str, Any],
        derived_facts: Dict[str, Any],
    ) -> TraceEntry:
        """Record a rule firing and update the derivation index."""
        self._step_counter += 1

        entry = TraceEntry(
            step=self._step_counter,
            cycle=cycle,
            rule_id=rule_id,
            rule_description=rule_description,
            matched_facts=dict(matched_facts),
            derived_facts=dict(derived_facts),
        )
        self._entries.append(entry)

        # Update derivation index for every newly derived fact
        for fact_name in derived_facts:
            self._fact_derivation[fact_name] = rule_id

        return entry

    def add_cycle_summary(
        self, cycle: int, rules_fired: List[str], message: str
    ) -> None:
        self._cycle_summaries.append(
            CycleSummary(cycle=cycle, rules_fired=list(rules_fired), message=message)
        )

    # ── derivation graph queries ──────────────────────────────────────────────

    def get_producing_rule(self, fact_name: str) -> Optional[str]:
        """Return the ID of the rule that last derived *fact_name*, or None."""
        return self._fact_derivation.get(fact_name)

    def get_derivation_path(self, fact_name: str) -> List[Tuple[str, str]]:
        """
        Walk the derivation chain from *fact_name* back to its root.

        Returns a list of (fact_name, rule_id) tuples ordered from the
        goal fact down to the first derivation step.

        Example for stress_level:
            [("stress_level", "stress_level_high"),
             ("urgency",       "urgency_critical"),
             ("days_until_exam", "<user input>")]
        """
        path: List[Tuple[str, str]] = []
        visited: set = set()
        current_fact = fact_name

        while current_fact and current_fact not in visited:
            visited.add(current_fact)
            rule_id = self._fact_derivation.get(current_fact)

            if rule_id is None:
                break  # root: user-supplied or not yet derived

            path.append((current_fact, rule_id))

            # Find the matching facts used by that rule's firing
            entry = self._find_entry_by_rule_and_fact(rule_id, current_fact)
            if entry is None:
                break

            # Move to the first condition fact of that rule (simple heuristic)
            if entry.matched_facts:
                current_fact = next(iter(entry.matched_facts))
            else:
                break

        return path

    def _find_entry_by_rule_and_fact(
        self, rule_id: str, derived_fact: str
    ) -> Optional[TraceEntry]:
        """Find the most recent TraceEntry for (rule_id, derived_fact)."""
        for entry in reversed(self._entries):
            if entry.rule_id == rule_id and derived_fact in entry.derived_facts:
                return entry
        return None

    # ── aggregation queries ───────────────────────────────────────────────────

    def get_entries(self) -> List[TraceEntry]:
        return list(self._entries)

    def get_entries_for_rule(self, rule_id: str) -> List[TraceEntry]:
        return [e for e in self._entries if e.rule_id == rule_id]

    def get_fired_rule_ids(self) -> List[str]:
        """Ordered list of rule IDs, deduplicated."""
        seen: set = set()
        result: List[str] = []
        for e in self._entries:
            if e.rule_id not in seen:
                seen.add(e.rule_id)
                result.append(e.rule_id)
        return result

    def get_cycle_summaries(self) -> List[CycleSummary]:
        return list(self._cycle_summaries)

    def total_steps(self) -> int:
        return self._step_counter

    def total_cycles(self) -> int:
        return len(self._cycle_summaries)

    def all_derived_facts(self) -> Dict[str, str]:
        """Return {fact_name: rule_id} for every inferred fact."""
        return dict(self._fact_derivation)

    # ── serialisation ─────────────────────────────────────────────────────────

    def to_dict(self) -> dict:
        return {
            "total_steps": self._step_counter,
            "total_cycles": len(self._cycle_summaries),
            "created_at": self._created_at.isoformat(),
            "fact_derivation": self._fact_derivation,
            "entries": [e.to_dict() for e in self._entries],
            "cycle_summaries": [s.to_dict() for s in self._cycle_summaries],
        }

    # ── dunder ────────────────────────────────────────────────────────────────

    def __repr__(self) -> str:
        return (
            f"ReasoningTrace("
            f"steps={self._step_counter}, "
            f"cycles={len(self._cycle_summaries)}, "
            f"derived_facts={len(self._fact_derivation)})"
        )
