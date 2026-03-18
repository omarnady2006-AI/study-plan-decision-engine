"""
core/rule_index.py
------------------
RuleIndex — inverted index for efficient change-driven rule lookup.

Upgrade: RULE INDEXING (#2)
-----------------------------
Without indexing the engine evaluates ALL N rules every cycle, regardless
of which facts changed.  For a knowledge base with 100+ rules over 50+
facts, most rules are irrelevant to any given change — but are checked anyway.

With this index, only rules whose condition-facts appear in the current
change-set are considered.  This is the foundational idea behind RETE networks.

Index structures
----------------
_condition_index : Dict[fact_name → List[Rule]]
    Every rule is indexed under each fact it references in conditions.
    When fact X changes, only rules in condition_index[X] are candidates.

_produces_index  : Dict[fact_name → List[Rule]]
    Every rule indexed under each fact it explicitly sets via set_fact.
    Used by backward chaining: "which rules can produce goal fact X?"

_handler_rules   : List[Rule]
    Rules that invoke handlers (call actions).  Handlers may produce ANY
    fact — they cannot be precisely indexed.  These rules are always
    included in the triggered set.

Performance properties
----------------------
Build time : O(rules × avg_conditions)  — once at engine startup
Lookup time: O(changed_facts × avg_rules_per_fact)  — per cycle
            Typical: 5 changed facts × 3 rules/fact = 15 candidates
            vs. evaluating all 30+ rules naively

Correctness guarantee: the index is conservative — it may include rules
that ultimately don't match, but it will never EXCLUDE a rule that would
have matched.  Soundness is preserved.
"""

from __future__ import annotations

import logging
from typing import Dict, FrozenSet, List, Set

from ..models.rule import Rule

log = logging.getLogger(__name__)


class RuleIndex:
    """
    Inverted index over a rule set for efficient change-driven lookup.

    Build once from the full rule list; call ``rebuild()`` after bulk
    rule changes, or use ``add_rule()`` / ``remove_rule()`` for
    incremental updates.
    """

    def __init__(self, rules: List[Rule]) -> None:
        self._condition_index: Dict[str, List[Rule]] = {}
        self._produces_index:  Dict[str, List[Rule]] = {}
        self._handler_rules:   List[Rule] = []
        self._rule_map:        Dict[str, Rule] = {}
        self._build(rules)

    # ── construction ──────────────────────────────────────────────────────────

    def _build(self, rules: List[Rule]) -> None:
        """Rebuild all index structures from scratch."""
        self._condition_index.clear()
        self._produces_index.clear()
        self._handler_rules.clear()
        self._rule_map.clear()

        for rule in rules:
            self._index_rule(rule)

        log.debug(
            "RuleIndex built: %d rules, %d condition-fact keys, %d produces-fact keys.",
            len(self._rule_map),
            len(self._condition_index),
            len(self._produces_index),
        )

    def _index_rule(self, rule: Rule) -> None:
        """Add a single rule to all relevant index structures."""
        self._rule_map[rule.id] = rule

        # ── condition index ────────────────────────────────────────────────
        for cond in rule.conditions:
            # Index by the primary condition fact
            self._condition_index.setdefault(cond.fact, []).append(rule)
            # For fact-to-fact ops (lt_fact, gt_fact, …), also index by
            # the right-hand-side fact name so changes to either fact trigger
            # re-evaluation of this rule.
            if cond.op.endswith("_fact") and isinstance(cond.value, str):
                bucket = self._condition_index.setdefault(cond.value, [])
                if rule not in bucket:
                    bucket.append(rule)

        # ── produces index + handler rules ────────────────────────────────
        has_handler = False
        for action in rule.actions:
            if action.type in ("set_fact", "set_fact_if_unset") and action.fact:
                self._produces_index.setdefault(action.fact, []).append(rule)
            elif action.type == "call":
                has_handler = True

        # Handler rules can produce any fact — always include in trigger set
        if has_handler and rule not in self._handler_rules:
            self._handler_rules.append(rule)

    # ── lookup API ────────────────────────────────────────────────────────────

    def get_triggered_by(self, changed_facts: FrozenSet[str]) -> List[Rule]:
        """
        Return all enabled rules potentially triggered by *changed_facts*.

        The result is conservative: it includes every rule whose conditions
        reference any of the changed facts, plus all handler rules.

        Parameters
        ----------
        changed_facts : FrozenSet[str]
            Set of fact names that changed since the last cycle.

        Returns
        -------
        List[Rule]
            Deduplicated list of candidate rules (enabled only).
        """
        triggered: Set[Rule] = set()

        for fact_name in changed_facts:
            for rule in self._condition_index.get(fact_name, []):
                if rule.enabled:
                    triggered.add(rule)

        # Handler rules may consume/produce any fact
        for rule in self._handler_rules:
            if rule.enabled:
                triggered.add(rule)

        return list(triggered)

    def get_rules_producing(self, fact_name: str) -> List[Rule]:
        """
        Return all enabled rules that can produce *fact_name*.

        Used by backward chaining to find candidate rules for a goal.
        Includes explicit set_fact rules AND all handler rules (since
        handlers may produce any fact).

        Parameters
        ----------
        fact_name : str
            The goal fact to look up.

        Returns
        -------
        List[Rule]
            Candidate producer rules (enabled only).
        """
        producers: Set[Rule] = set()

        for rule in self._produces_index.get(fact_name, []):
            if rule.enabled:
                producers.add(rule)

        # Handler rules may produce any fact
        for rule in self._handler_rules:
            if rule.enabled:
                producers.add(rule)

        return list(producers)

    def get_all_triggering_facts(self) -> FrozenSet[str]:
        """Return all fact names that appear in at least one condition."""
        return frozenset(self._condition_index.keys())

    def get_all_produced_facts(self) -> FrozenSet[str]:
        """Return all fact names explicitly set by rules."""
        return frozenset(self._produces_index.keys())

    # ── maintenance ───────────────────────────────────────────────────────────

    def add_rule(self, rule: Rule) -> None:
        """
        Add a new rule to the index.

        No-op if a rule with the same ID is already indexed.
        Call ``update_rule()`` to replace an existing rule.
        """
        if rule.id not in self._rule_map:
            self._index_rule(rule)
            log.debug("RuleIndex: added rule %r", rule.id)

    def remove_rule(self, rule_id: str) -> bool:
        """
        Remove a rule from the index by ID.

        Rebuilds the index from remaining rules (O(n)) for correctness.
        Returns True if the rule was found and removed.
        """
        if rule_id not in self._rule_map:
            return False
        remaining = [r for rid, r in self._rule_map.items() if rid != rule_id]
        self._build(remaining)
        log.debug("RuleIndex: removed rule %r, rebuilt from %d rules.", rule_id, len(remaining))
        return True

    def update_rule(self, rule: Rule) -> None:
        """
        Replace an existing rule's index entry.

        Use after ``engine.enable_rule()`` / ``engine.disable_rule()``
        to keep the index in sync.
        """
        remaining = [r for rid, r in self._rule_map.items() if rid != rule.id]
        remaining.append(rule)
        self._build(remaining)

    def rebuild(self, rules: List[Rule]) -> None:
        """Full index rebuild from a new rule list."""
        self._build(rules)

    # ── diagnostics ───────────────────────────────────────────────────────────

    def stats(self) -> dict:
        """Return index statistics for diagnostics."""
        condition_depths = [len(v) for v in self._condition_index.values()]
        return {
            "total_rules":              len(self._rule_map),
            "condition_fact_keys":      len(self._condition_index),
            "produces_fact_keys":       len(self._produces_index),
            "handler_rules":            len(self._handler_rules),
            "max_rules_per_fact":       max(condition_depths, default=0),
            "avg_rules_per_fact":       (
                sum(condition_depths) / max(1, len(condition_depths))
            ),
        }

    def __repr__(self) -> str:
        return (
            f"RuleIndex("
            f"rules={len(self._rule_map)}, "
            f"condition_keys={len(self._condition_index)}, "
            f"produces_keys={len(self._produces_index)}, "
            f"handler_rules={len(self._handler_rules)})"
        )
