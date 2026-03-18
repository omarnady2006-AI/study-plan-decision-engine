"""
core/conflict_resolution.py
----------------------------
Conflict-resolution strategies for the agenda.

When multiple rules are simultaneously eligible to fire, the conflict-
resolution strategy determines the order in which they are selected.

Refactored from: ES_original/knowledge_base.py
  - Original sorted rules once by a single `priority` integer at import
    time, with no runtime strategy selection and no other strategies.
  - New design: pluggable, composable strategies following the Strategy
    pattern.

Available strategies
--------------------
PriorityStrategy   – lower priority number fires first (most common)
SpecificityStrategy – more conditions = more specific = fires first
RecencyStrategy     – rule defined earlier in the knowledge base fires first
                     (can be inverted to prefer recently-defined rules)
CompositeStrategy   – chains multiple strategies; later strategies break
                     ties left by earlier ones

Helper
------
create_default_strategy(rule_ids) → CompositeStrategy
    Priority > Specificity > Recency  (recommended default)
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import List, Optional

from ..models.rule import Rule


# ── Abstract base ─────────────────────────────────────────────────────────────

class ConflictResolutionStrategy(ABC):
    """
    Abstract base for all conflict-resolution strategies.

    `resolve(rules)` returns the same list re-ordered so that the
    *preferred* rule comes first (index 0).  Rules are never discarded.
    """

    @abstractmethod
    def resolve(self, rules: List[Rule]) -> List[Rule]:
        ...

    def __repr__(self) -> str:
        return f"{type(self).__name__}()"


# ── Concrete strategies ───────────────────────────────────────────────────────

class PriorityStrategy(ConflictResolutionStrategy):
    """
    Sort by `rule.priority` ascending.

    Lower numeric priority → fires first.
    This mirrors the original sort in KnowledgeBase.apply_rules().
    """

    def resolve(self, rules: List[Rule]) -> List[Rule]:
        return sorted(rules, key=lambda r: r.priority)


class SpecificityStrategy(ConflictResolutionStrategy):
    """
    Sort by `rule.specificity` descending.

    More conditions → more specific → fires first.
    A rule with 3 conditions is preferred over a rule with 1 condition
    when both match, because it constrains the problem space more tightly.
    """

    def resolve(self, rules: List[Rule]) -> List[Rule]:
        return sorted(rules, key=lambda r: -r.specificity)


class RecencyStrategy(ConflictResolutionStrategy):
    """
    Prefer rules that were defined earlier in the knowledge base
    (by default) or later (if `prefer_recent=True`).

    The ordering is derived from the `rule_ids` list passed at construction,
    which should reflect the order rules appear in rules.yaml.
    """

    def __init__(
        self,
        rule_ids: Optional[List[str]] = None,
        prefer_recent: bool = False,
    ) -> None:
        self._order: dict[str, int] = {
            rid: i for i, rid in enumerate(rule_ids or [])
        }
        self._prefer_recent = prefer_recent

    def resolve(self, rules: List[Rule]) -> List[Rule]:
        def key(r: Rule) -> int:
            rank = self._order.get(r.id, 9_999)
            return -rank if self._prefer_recent else rank

        return sorted(rules, key=key)

    def __repr__(self) -> str:
        return f"RecencyStrategy(prefer_recent={self._prefer_recent})"


class CompositeStrategy(ConflictResolutionStrategy):
    """
    Apply multiple strategies in sequence.

    The first strategy establishes the primary ordering; subsequent
    strategies act as tie-breakers.  This is implemented by building a
    tuple sort key where each element corresponds to one strategy's rank.

    Example::

        CompositeStrategy([PriorityStrategy(), SpecificityStrategy()])

    will fire the lowest-priority rule first; among ties, the most
    specific rule wins.
    """

    def __init__(self, strategies: List[ConflictResolutionStrategy]) -> None:
        if not strategies:
            raise ValueError("CompositeStrategy requires at least one strategy.")
        self._strategies = strategies

    def resolve(self, rules: List[Rule]) -> List[Rule]:
        if not rules:
            return rules

        # Build an index map for each strategy's ordering
        orderings: List[dict[str, int]] = []
        for strategy in self._strategies:
            ordered = strategy.resolve(rules)
            orderings.append({r.id: i for i, r in enumerate(ordered)})

        def sort_key(rule: Rule) -> tuple:
            return tuple(m.get(rule.id, 9_999) for m in orderings)

        return sorted(rules, key=sort_key)

    def __repr__(self) -> str:
        names = ", ".join(type(s).__name__ for s in self._strategies)
        return f"CompositeStrategy([{names}])"


# ── Helper factory ────────────────────────────────────────────────────────────

def create_default_strategy(
    rule_ids: Optional[List[str]] = None,
) -> CompositeStrategy:
    """
    Create the recommended composite strategy:
      Priority  → Specificity  → Recency (definition order).

    Pass `rule_ids` (ordered list of rule IDs from the knowledge base)
    to enable proper recency tie-breaking.
    """
    return CompositeStrategy(
        [
            PriorityStrategy(),
            SpecificityStrategy(),
            RecencyStrategy(rule_ids=rule_ids),
        ]
    )


# ── Additional strategies (Upgrade #5: SMART CONFLICT RESOLUTION) ────────────

class WeightStrategy(ConflictResolutionStrategy):
    """
    Sort by ``rule.weight`` descending.

    Higher weight → fires first.  Weight is a free-floating numeric score
    that domain engineers assign to express relative rule importance beyond
    what priority and specificity capture.

    Default weight for all rules is 1.0 (set in Rule model).
    Rules with weight > 1.0 are preferred; rules with weight < 1.0 are
    deprioritised.

    Typical use: combine with CompositeStrategy as a final tie-breaker::

        CompositeStrategy([
            PriorityStrategy(),
            SpecificityStrategy(),
            WeightStrategy(),
            RecencyStrategy(rule_ids),
        ])
    """

    def resolve(self, rules: List[Rule]) -> List[Rule]:
        # Descending weight (heavier rules first)
        return sorted(rules, key=lambda r: -getattr(r, "weight", 1.0))

    def __repr__(self) -> str:
        return "WeightStrategy()"


class RecencyOfAssertionStrategy(ConflictResolutionStrategy):
    """
    Prefer rules whose matched facts were most recently asserted.

    Requires a ``fact_timestamps`` dict mapping fact name → float (epoch).
    Rules that reference recently-changed facts are considered more
    "current" and fire first.

    This mirrors the recency heuristic in classical production systems
    (OPS5, CLIPS) where freshness of data drives salience.

    Parameters
    ----------
    fact_timestamps : dict[str, float]
        Maps each fact name to its most recent assertion timestamp
        (``time.time()``-style epoch float).
    prefer_recent : bool
        If True (default), rules matching more-recent facts fire first.
        If False, rules matching older facts fire first.
    """

    def __init__(
        self,
        fact_timestamps: Optional[dict] = None,
        prefer_recent: bool = True,
        memory: Optional[object] = None,
    ) -> None:
        # Accept a WorkingMemory instance as a convenience — extracts
        # {fact_name: timestamp_float} automatically.
        if memory is not None and fact_timestamps is None:
            try:
                ts = {}
                for name, fact in memory.get_all_facts().items():
                    ts[name] = fact.timestamp.timestamp()
                fact_timestamps = ts
            except Exception:
                pass
        self._timestamps: dict = fact_timestamps or {}
        self._prefer_recent = prefer_recent

    def resolve(self, rules: List[Rule]) -> List[Rule]:
        def salience(r: Rule) -> float:
            # Max timestamp of any condition fact referenced by the rule
            ts_values = [
                self._timestamps.get(cond.fact, 0.0)
                for cond in r.conditions
            ]
            score = max(ts_values) if ts_values else 0.0
            return -score if self._prefer_recent else score

        return sorted(rules, key=salience)

    def update_timestamps(self, fact_timestamps: dict) -> None:
        """Replace the timestamp map (call after each memory update)."""
        self._timestamps = fact_timestamps

    def __repr__(self) -> str:
        return f"RecencyOfAssertionStrategy(prefer_recent={self._prefer_recent})"


def create_weighted_strategy(
    rule_ids: Optional[List[str]] = None,
) -> CompositeStrategy:
    """
    Create a weight-aware composite strategy:
      Priority → Specificity → Weight → Recency.

    Use when rules carry explicit weight scores.
    """
    return CompositeStrategy(
        [
            PriorityStrategy(),
            SpecificityStrategy(),
            WeightStrategy(),
            RecencyStrategy(rule_ids=rule_ids),
        ]
    )
