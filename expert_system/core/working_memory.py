"""
core/working_memory.py
----------------------
WorkingMemory — the central, shared fact store for the inference engine.

Refactored from: ES_original/facts.py  (StudentFacts class)
  - Original was a monolithic, domain-specific dataclass.
    Every field was hardcoded as a Python attribute, forcing domain logic
    into the model layer and making it impossible to reuse across domains.
  - New design: a generic key-value store indexed by fact name, supporting
    any domain without code changes.

Responsibilities:
  1. Assert facts (user-input or inferred).
  2. Retract facts.
  3. Expose the full fact history (audit trail).
  4. Snapshot current state (used by the inference engine for fixpoint
     detection).
  5. Distinguish user-supplied facts from inferred facts.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterator, List, Optional

from ..models.fact import Fact


class WorkingMemory:
    """
    Central working memory.

    All facts are stored in a single namespace keyed by fact name.
    Inferred facts are tracked separately so they can be cleared
    between inference runs (e.g. for backward chaining reset).

    History records every assert / retract with old/new values so the
    explanation system can reconstruct derivation chains.
    """

    def __init__(self) -> None:
        self._facts: Dict[str, Fact] = {}
        self._inferred: Dict[str, Fact] = {}
        self._history: List[Dict[str, Any]] = []
        self._created_at: datetime = datetime.now()

    # ── assertion / retraction ───────────────────────────────────────────────

    def assert_fact(
        self,
        name: str,
        value: Any,
        confidence: float = 1.0,
        source: str = "user",
    ) -> Fact:
        """
        Insert or overwrite a fact in working memory.

        Raises ValueError if name is empty or confidence is out of range.
        """
        fact = Fact(name=name, value=value, confidence=confidence, source=source)
        old = self._facts.get(name)

        self._facts[name] = fact

        if source == "inferred":
            self._inferred[name] = fact

        self._history.append(
            {
                "operation": "assert",
                "fact": name,
                "old_value": old.value if old else None,
                "new_value": value,
                "source": source,
                "confidence": confidence,
                "timestamp": datetime.now().isoformat(),
            }
        )
        return fact

    def retract_fact(self, name: str) -> bool:
        """
        Remove a fact from working memory.

        Returns True if the fact existed and was removed, False otherwise.
        """
        if name not in self._facts:
            return False

        old_fact = self._facts.pop(name)
        self._inferred.pop(name, None)

        self._history.append(
            {
                "operation": "retract",
                "fact": name,
                "old_value": old_fact.value,
                "timestamp": datetime.now().isoformat(),
            }
        )
        return True

    # ── query ────────────────────────────────────────────────────────────────

    def get_fact(self, name: str) -> Optional[Fact]:
        """Return the Fact object, or None if absent."""
        return self._facts.get(name)

    def get_value(self, name: str, default: Any = None) -> Any:
        """Return the raw value of a fact, or *default* if absent."""
        fact = self._facts.get(name)
        return fact.value if fact is not None else default

    def has_fact(self, name: str) -> bool:
        """Return True if a fact with the given name exists."""
        return name in self._facts

    def get_all_facts(self) -> Dict[str, Fact]:
        """Return a shallow copy of the entire fact store."""
        return dict(self._facts)

    def get_inferred_facts(self) -> Dict[str, Fact]:
        """Return only the facts that were inferred (not user-supplied)."""
        return dict(self._inferred)

    def get_user_facts(self) -> Dict[str, Fact]:
        """Return only the facts that were supplied by the user."""
        return {
            name: fact
            for name, fact in self._facts.items()
            if fact.source == "user"
        }

    def get_history(self) -> List[Dict[str, Any]]:
        """Return the full assertion / retraction history."""
        return list(self._history)

    # ── snapshots / fixpoint detection ───────────────────────────────────────

    def snapshot(self) -> Dict[str, Any]:
        """
        Return a lightweight dict mapping fact names to raw values.

        Used by the inference engine to detect fixpoint (no state change
        between cycles).
        """
        return {name: fact.value for name, fact in self._facts.items()}

    def snapshot_inferred(self) -> Dict[str, Any]:
        """Snapshot of inferred facts only."""
        return {name: fact.value for name, fact in self._inferred.items()}

    # ── reset helpers ────────────────────────────────────────────────────────

    def clear_inferred(self) -> None:
        """
        Remove all inferred facts from working memory.

        Used to reset the inference state between runs while preserving
        user-supplied facts.
        """
        for name in list(self._inferred.keys()):
            self._facts.pop(name, None)
        self._inferred.clear()

    def clear_all(self) -> None:
        """Remove every fact and reset history."""
        self._facts.clear()
        self._inferred.clear()
        self._history.clear()

    # ── bulk load ────────────────────────────────────────────────────────────

    def load_facts(
        self,
        facts: Dict[str, Any],
        source: str = "user",
        confidence: float = 1.0,
    ) -> None:
        """Bulk-assert a dictionary of {name: value} pairs."""
        for name, value in facts.items():
            self.assert_fact(name, value, confidence=confidence, source=source)

    # ── iteration ────────────────────────────────────────────────────────────

    def __iter__(self) -> Iterator[Fact]:
        return iter(self._facts.values())

    def __len__(self) -> int:
        return len(self._facts)

    def __contains__(self, name: str) -> bool:
        return name in self._facts

    # ── dunder ───────────────────────────────────────────────────────────────

    def __repr__(self) -> str:
        return (
            f"WorkingMemory("
            f"facts={len(self._facts)}, "
            f"inferred={len(self._inferred)}, "
            f"history_entries={len(self._history)})"
        )
