"""
core/agenda.py
--------------
Agenda — the ordered queue of rule activations awaiting execution.

Refactored from: ES_original/knowledge_base.py
  - Original had no agenda concept; it simply iterated over all rules
    in a sorted list on every cycle.
  - New design: proper agenda that decouples match-time from fire-time,
    supports dynamic re-ordering via pluggable conflict resolution, and
    tracks which rules fired in each cycle.

Terminology
-----------
RuleActivation  – a (rule, matched_facts) pair: the rule matched and
                  is ready to fire against the snapshot of facts that
                  satisfied its conditions.
Agenda          – the queue of pending activations, sorted by the
                  active ConflictResolutionStrategy.

Lifecycle per inference cycle
------------------------------
1. InferenceEngine calls `agenda.clear()`.
2. RuleEngine calls `agenda.add(rule, matched_facts)` for every
   rule that matched.
3. InferenceEngine calls `agenda.next()` repeatedly until empty,
   executing each activation in strategy-order.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Set

from ..models.rule import Rule
from .conflict_resolution import (
    ConflictResolutionStrategy,
    PriorityStrategy,
)


# ── RuleActivation ────────────────────────────────────────────────────────────

@dataclass
class RuleActivation:
    """
    An activation of a rule against a specific snapshot of working memory.

    `matched_facts` captures the values of the facts that satisfied the
    rule's conditions at match-time — important for the explanation trace.
    """

    rule: Rule
    matched_facts: Dict[str, Any]
    activation_time: datetime = field(default_factory=datetime.now, compare=False)

    def __repr__(self) -> str:
        keys = list(self.matched_facts.keys())
        return (
            f"RuleActivation(rule={self.rule.id!r}, "
            f"facts={keys})"
        )


# ── Agenda ────────────────────────────────────────────────────────────────────

class Agenda:
    """
    Priority-ordered queue of pending rule activations.

    Thread-safety: not thread-safe by design.  Use a separate Agenda
    instance per inference session if concurrency is required.
    """

    def __init__(
        self,
        strategy: Optional[ConflictResolutionStrategy] = None,
    ) -> None:
        self._activations: List[RuleActivation] = []
        self._strategy: ConflictResolutionStrategy = strategy or PriorityStrategy()
        self._fired_rule_ids: Set[str] = set()   # within current cycle
        self._total_fired: int = 0

    # ── mutation ─────────────────────────────────────────────────────────────

    def add(self, rule: Rule, matched_facts: Dict[str, Any]) -> bool:
        """
        Enqueue an activation.

        Returns False (and skips) if a pending activation for the same rule
        already exists — prevents duplicate firing within the same cycle.
        Returns True if the activation was added.
        """
        existing_ids = {a.rule.id for a in self._activations}
        if rule.id in existing_ids:
            return False

        self._activations.append(
            RuleActivation(rule=rule, matched_facts=dict(matched_facts))
        )
        self._sort()
        return True

    def next(self) -> Optional[RuleActivation]:
        """
        Pop and return the highest-priority activation.

        Returns None if the agenda is empty.
        """
        if not self._activations:
            return None

        activation = self._activations.pop(0)
        self._fired_rule_ids.add(activation.rule.id)
        self._total_fired += 1
        return activation

    def clear(self) -> None:
        """Remove all pending activations and reset cycle tracking."""
        self._activations.clear()
        self._fired_rule_ids.clear()

    def new_cycle(self) -> None:
        """
        Signal the start of a new inference cycle.

        Clears the within-cycle fired-set without discarding pending
        activations (useful when the agenda is rebuilt each cycle).
        """
        self._fired_rule_ids.clear()

    # ── query ─────────────────────────────────────────────────────────────────

    def is_empty(self) -> bool:
        return len(self._activations) == 0

    def size(self) -> int:
        return len(self._activations)

    def peek(self) -> Optional[RuleActivation]:
        """Return the next activation without removing it."""
        return self._activations[0] if self._activations else None

    def fired_this_cycle(self) -> Set[str]:
        """Return the set of rule IDs fired so far in this cycle."""
        return frozenset(self._fired_rule_ids)

    @property
    def total_fired(self) -> int:
        """Cumulative count of activations fired across all cycles."""
        return self._total_fired

    # ── strategy ──────────────────────────────────────────────────────────────

    def set_strategy(self, strategy: ConflictResolutionStrategy) -> None:
        """Replace the conflict-resolution strategy and re-sort."""
        self._strategy = strategy
        self._sort()

    def get_strategy(self) -> ConflictResolutionStrategy:
        return self._strategy

    # ── internals ─────────────────────────────────────────────────────────────

    def _sort(self) -> None:
        if len(self._activations) < 2:
            return
        rules = [a.rule for a in self._activations]
        ordered_rules = self._strategy.resolve(rules)
        order_map = {r.id: i for i, r in enumerate(ordered_rules)}
        self._activations.sort(key=lambda a: order_map.get(a.rule.id, 9_999))

    # ── dunder ────────────────────────────────────────────────────────────────

    def __repr__(self) -> str:
        return (
            f"Agenda("
            f"pending={len(self._activations)}, "
            f"total_fired={self._total_fired}, "
            f"strategy={type(self._strategy).__name__})"
        )
