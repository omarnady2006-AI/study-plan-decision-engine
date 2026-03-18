"""
core/partial_eval.py
--------------------
PartialEvaluator — pre-computes rule conditions for constant facts.

Upgrade: PARTIAL EVALUATION (#13)
-----------------------------------
When a fact is declared CONSTANT (will not change during inference), any
condition on that fact can be pre-evaluated.  If the pre-evaluated result
is True, the condition can be removed from the rule (it always passes).
If it is False, the entire rule can be disabled (it can never fire).

This is a form of specialization / supercompilation applied to rule sets.

Example
-------
If 'education_level' is always 'University' and never changes:

  Before:
    Rule: urgency_high
    Conditions: [days_until_exam < 14, education_level eq 'University']

  After partial evaluation (education_level = 'University'):
    Rule: urgency_high
    Conditions: [days_until_exam < 14]   ← reduced!

  If the rule were: days < 14 AND education_level eq 'High School'
  The rule would be disabled entirely (education_level eq 'HS' → False).

Benefits
--------
- Fewer conditions to evaluate per cycle
- Some rules may be disabled → smaller candidate set
- Pre-computed caches are not re-evaluated during inference

Integration
-----------
Call before building the engine:

    evaluator = PartialEvaluator(
        rules, constant_facts={"education_level": "University"}
    )
    specialized_rules = evaluator.specialize()
    engine = InferenceEngine(specialized_rules, memory, rule_engine)
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from ..models.rule import Rule, RuleCondition, RuleAction

log = logging.getLogger(__name__)


class PartialEvaluator:
    """
    Pre-evaluates rule conditions against a fixed set of constant facts.

    Usage::

        pe = PartialEvaluator(
            rules=engine.rules,
            constant_facts={"education_level": "University", "language": "en"},
        )
        specialized = pe.specialize()
        # specialized contains simplified Rule objects
        print(pe.stats)  # {"rules_simplified": 3, "rules_disabled": 1, ...}
    """

    def __init__(
        self,
        rules:           List[Rule],
        constant_facts:  Dict[str, Any],
    ) -> None:
        self._rules           = rules
        self._constant_facts  = dict(constant_facts)
        self._stats: Dict[str, int] = {
            "rules_inspected":   0,
            "rules_simplified":  0,
            "rules_disabled":    0,
            "conditions_removed": 0,
        }

    # ── main API ──────────────────────────────────────────────────────────────

    def specialize(self) -> List[Rule]:
        """
        Return a new list of rules with constant-fact conditions pre-evaluated.

        Rules that can never fire (a constant condition is False) are
        disabled (``enabled=False``).  Their logic is preserved for
        inspection but they will not be matched.

        Returns
        -------
        List[Rule]
            New Rule objects (originals are never mutated).
        """
        self._stats = {"rules_inspected": 0, "rules_simplified": 0,
                       "rules_disabled": 0, "conditions_removed": 0}
        result = []
        for rule in self._rules:
            self._stats["rules_inspected"] += 1
            specialized = self._specialize_rule(rule)
            result.append(specialized)
        log.debug(
            "PartialEvaluator: %d rules inspected, %d simplified, %d disabled",
            self._stats["rules_inspected"],
            self._stats["rules_simplified"],
            self._stats["rules_disabled"],
        )
        return result

    # ── internals ─────────────────────────────────────────────────────────────

    def _specialize_rule(self, rule: Rule) -> Rule:
        """Specialize a single rule against the constant facts."""
        if not rule.enabled:
            return rule

        keep:     List[RuleCondition] = []
        disabled: bool = False

        for cond in rule.conditions:
            # Only pre-evaluate if the condition fact is in our constant set
            if cond.fact not in self._constant_facts:
                keep.append(cond)
                continue

            # Pre-evaluate the condition
            result = self._eval_condition(cond)

            if result is True:
                # Condition always passes — remove it
                self._stats["conditions_removed"] += 1
                log.debug(
                    "PartialEval: removed always-true condition %r from rule %r",
                    cond, rule.id,
                )
            elif result is False:
                # Condition always fails — rule can never fire
                disabled = True
                log.debug(
                    "PartialEval: disabled rule %r (condition %r always False)",
                    rule.id, cond,
                )
                break
            else:
                # Cannot determine statically (e.g. custom op)
                keep.append(cond)

        if disabled:
            self._stats["rules_disabled"] += 1
            return self._copy_rule(rule, enabled=False)

        if len(keep) != len(rule.conditions):
            self._stats["rules_simplified"] += 1
            return self._copy_rule(rule, conditions=keep)

        return rule

    def _eval_condition(self, cond: RuleCondition) -> Optional[bool]:
        """
        Evaluate a condition against the constant fact dictionary.

        Returns True, False, or None (cannot determine statically).
        """
        fact_value = self._constant_facts.get(cond.fact)
        op         = cond.op
        cmp        = cond.value

        try:
            if op == "eq":
                return fact_value == cmp
            if op == "ne":
                return fact_value != cmp
            if op == "gt":
                return fact_value is not None and fact_value > cmp
            if op == "gte":
                return fact_value is not None and fact_value >= cmp
            if op == "lt":
                return fact_value is not None and fact_value < cmp
            if op == "lte":
                return fact_value is not None and fact_value <= cmp
            if op == "in":
                return fact_value in (cmp or [])
            if op == "not_in":
                return fact_value not in (cmp or [])
            if op == "is_none":
                return fact_value is None
            if op == "is_not_none":
                return fact_value is not None
            if op == "not_exists":
                # not_exists means fact is absent from memory entirely.
                # If it's in constant_facts, it IS present → False
                return False
            if op == "bool_true":
                return bool(fact_value)
            if op == "bool_false":
                return not bool(fact_value)
            if op == "contains":
                return fact_value is not None and cmp in fact_value
        except (TypeError, KeyError):
            pass

        return None  # cannot determine statically

    @staticmethod
    def _copy_rule(
        rule:       Rule,
        conditions: Optional[List[RuleCondition]] = None,
        enabled:    Optional[bool] = None,
    ) -> Rule:
        return Rule(
            id=rule.id,
            description=rule.description,
            priority=rule.priority,
            conditions=conditions if conditions is not None else list(rule.conditions),
            actions=list(rule.actions),
            tags=list(rule.tags),
            enabled=enabled if enabled is not None else rule.enabled,
            weight=rule.weight,
        )

    # ── diagnostics ───────────────────────────────────────────────────────────

    @property
    def stats(self) -> dict:
        return dict(self._stats)

    def explain(self, rules: Optional[List[Rule]] = None) -> str:
        """Return a human-readable explanation of what was pre-evaluated."""
        lines = ["Partial Evaluation Report", "─" * 40]
        lines.append(f"Constant facts: {list(self._constant_facts.keys())}")
        lines.append(f"Rules inspected:    {self._stats.get('rules_inspected', 0)}")
        lines.append(f"Rules simplified:   {self._stats.get('rules_simplified', 0)}")
        lines.append(f"Rules disabled:     {self._stats.get('rules_disabled', 0)}")
        lines.append(f"Conditions removed: {self._stats.get('conditions_removed', 0)}")
        return "\n".join(lines)
