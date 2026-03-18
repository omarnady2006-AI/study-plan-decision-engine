"""
core/normalizer.py
------------------
RuleNormalizer — transforms rules into canonical form before execution.

Upgrade: RULE NORMALIZATION (#11)
-----------------------------------
Normalization ensures that rules are in a consistent, canonical form
before they enter the inference engine.  This:

  1. Removes logically duplicate rules (same conditions + same actions)
  2. Orders conditions within each rule for fastest-fail evaluation
  3. Ensures confluence: rules are processed the same way regardless of
     how they were defined

Condition ordering strategy (fastest-fail heuristic)
-----------------------------------------------------
Conditions are sorted so that the condition most likely to FAIL comes
first.  This maximises short-circuit benefit:

  Priority of evaluation (LOW index = evaluated first = likely to fail):
    1. not_exists / is_none     — absence checks (fast, often selective)
    2. eq / ne                  — exact value checks (fast)
    3. bool_true / bool_false   — boolean checks (fast)
    4. gt / gte / lt / lte      — range checks (fast, scalar)
    5. in / not_in              — membership checks (O(k) with small sets)
    6. within_last / older_than — temporal checks (need timestamp access)
    7. contains / len_*         — string/collection (slightly slower)
    8. any_value_* / all_value_*— aggregate dict ops (potentially slow)
    9. *_fact                   — cross-fact comparisons (two lookups)
   10. (call) handlers          — always last (side-effects)

Idempotency
-----------
Normalizing an already-normalized rule set produces the same result.
``normalize(normalize(rules)) == normalize(rules)`` for all inputs.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

from ..models.rule import Rule, RuleCondition, RuleAction

log = logging.getLogger(__name__)

# Condition operator evaluation-order weights (lower = evaluate first)
_OP_ORDER: Dict[str, int] = {
    "not_exists":    1,
    "is_none":       1,
    "is_not_none":   2,
    "eq":            3,
    "ne":            3,
    "bool_true":     4,
    "bool_false":    4,
    "gt":            5,
    "gte":           5,
    "lt":            5,
    "lte":           5,
    "within_last":   6,
    "older_than":    6,
    "before_time":   6,
    "after_time":    6,
    "in":            7,
    "not_in":        7,
    "contains":      8,
    "len_eq":        8,
    "len_gt":        8,
    "len_gte":       8,
    "len_lt":        8,
    "len_lte":       8,
    "any_value_eq":  9,
    "any_value_ne":  9,
    "any_value_gt":  9,
    "any_value_gte": 9,
    "all_value_eq":  9,
    "lt_fact":      10,
    "lte_fact":     10,
    "gt_fact":      10,
    "gte_fact":     10,
    "eq_fact":      10,
}
_DEFAULT_OP_ORDER = 11


class RuleNormalizer:
    """
    Normalizes a list of rules to canonical form.

    All operations are non-destructive — new Rule objects are returned.
    Original rules are never mutated.

    Usage::

        normalizer = RuleNormalizer()
        normalized = normalizer.normalize(engine.rules)
        # normalized is a new list of Rule objects in canonical form
    """

    def __init__(
        self,
        sort_conditions:    bool = True,
        remove_duplicates:  bool = True,
        normalize_values:   bool = True,
    ) -> None:
        self._sort_conditions   = sort_conditions
        self._remove_duplicates = remove_duplicates
        self._normalize_values  = normalize_values
        self._stats: Dict[str, int] = {
            "duplicates_removed": 0,
            "conditions_reordered": 0,
            "values_normalized": 0,
        }

    # ── main entry ────────────────────────────────────────────────────────────

    def normalize(self, rules: List[Rule]) -> List[Rule]:
        """
        Apply all enabled normalizations to *rules*.

        Returns
        -------
        List[Rule]
            New list of Rule objects in canonical form.  Length ≤ input
            (duplicates may be removed).
        """
        self._stats = {"duplicates_removed": 0, "conditions_reordered": 0, "values_normalized": 0}
        result = list(rules)

        if self._normalize_values:
            result = [self._normalize_rule_values(r) for r in result]

        if self._sort_conditions:
            result = [self._sort_rule_conditions(r) for r in result]

        if self._remove_duplicates:
            result = self._deduplicate(result)

        log.debug(
            "RuleNormalizer: %d→%d rules, removed=%d, reordered=%d",
            len(rules), len(result),
            self._stats["duplicates_removed"],
            self._stats["conditions_reordered"],
        )
        return result

    # ── condition sorting ─────────────────────────────────────────────────────

    def _sort_rule_conditions(self, rule: Rule) -> Rule:
        """Return a copy of *rule* with conditions sorted for fastest-fail."""
        if not rule.conditions:
            return rule

        original_order = [c.fact + c.op for c in rule.conditions]
        sorted_conds = sorted(
            rule.conditions,
            key=lambda c: (_OP_ORDER.get(c.op, _DEFAULT_OP_ORDER), c.fact),
        )
        new_order = [c.fact + c.op for c in sorted_conds]

        if original_order != new_order:
            self._stats["conditions_reordered"] += 1
            return self._copy_rule_with(rule, conditions=sorted_conds)
        return rule

    # ── value normalization ───────────────────────────────────────────────────

    def _normalize_rule_values(self, rule: Rule) -> Rule:
        """Normalize condition values (strip whitespace, lowercase booleans, etc.)."""
        new_conds = [self._normalize_condition(c) for c in rule.conditions]
        changed = any(
            (nc.fact, nc.op, nc.value) != (oc.fact, oc.op, oc.value)
            for nc, oc in zip(new_conds, rule.conditions)
        )
        if changed:
            self._stats["values_normalized"] += 1
            return self._copy_rule_with(rule, conditions=new_conds)
        return rule

    def _normalize_condition(self, cond: RuleCondition) -> RuleCondition:
        """Normalize a single condition's value."""
        value = cond.value
        # Strip leading/trailing whitespace from string values
        if isinstance(value, str):
            stripped = value.strip()
            if stripped != value:
                return RuleCondition(fact=cond.fact, op=cond.op, value=stripped)
        return cond

    # ── duplicate removal ─────────────────────────────────────────────────────

    def _deduplicate(self, rules: List[Rule]) -> List[Rule]:
        """Remove rules with identical logical content (conditions + actions)."""
        seen: Set[str] = set()
        result: List[Rule] = []
        for rule in rules:
            sig = self._rule_signature(rule)
            if sig not in seen:
                seen.add(sig)
                result.append(rule)
            else:
                self._stats["duplicates_removed"] += 1
                log.debug("RuleNormalizer: removed duplicate rule %r", rule.id)
        return result

    def _rule_signature(self, rule: Rule) -> str:
        """
        Compute a stable hash of a rule's logical content.

        Two rules with the same signature are logically equivalent
        (same conditions and same actions, order-independent).
        """
        cond_sigs = sorted(
            f"{c.fact}:{c.op}:{c.value}"
            for c in rule.conditions
        )
        act_sigs = sorted(
            f"{a.type}:{a.fact}:{a.value}:{a.handler}"
            for a in rule.actions
        )
        content = json.dumps({"conds": cond_sigs, "acts": act_sigs}, sort_keys=True)
        return hashlib.sha256(content.encode()).hexdigest()[:16]

    # ── helpers ───────────────────────────────────────────────────────────────

    @staticmethod
    def _copy_rule_with(rule: Rule, **kwargs) -> Rule:
        """Return a shallow copy of *rule* with fields replaced by kwargs."""
        return Rule(
            id=rule.id,
            description=rule.description,
            priority=rule.priority,
            conditions=kwargs.get("conditions", list(rule.conditions)),
            actions=kwargs.get("actions", list(rule.actions)),
            tags=list(rule.tags),
            enabled=rule.enabled,
            weight=rule.weight,
        )

    @property
    def stats(self) -> dict:
        return dict(self._stats)
