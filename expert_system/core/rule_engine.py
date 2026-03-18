"""
core/rule_engine.py
-------------------
RuleEngine — evaluates conditions and executes actions.

Refactored from: ES_original/rules.py  (Rule.fires / Rule.execute)
  - Original used Python lambda closures embedded in rule objects,
    making conditions and actions opaque to introspection and impossible
    to load from external sources.
  - New design: a stateless evaluator that interprets declarative
    RuleCondition / RuleAction objects against a WorkingMemory instance.
    Domain-specific complex computations are injected via a handler
    registry.

Handler Registry
----------------
Handlers are plain callables with signature:

    def handler(memory: WorkingMemory) -> Dict[str, Any]:
        ...
        return {"derived_fact_name": derived_value, ...}

They are registered by name and invoked via ``call`` actions in rules.
This keeps complex computation out of the rule definition while still
allowing it to be triggered declaratively.

Thread-safety: RuleEngine is stateless — share freely.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional, Tuple

from datetime import datetime as _dt
from ..models.rule import Rule, RuleCondition, RuleAction, VALID_OPS
from .working_memory import WorkingMemory
from .extensions import ExtensionRegistry
from .uncertainty import UncertaintyPropagator, ConfidenceStrategy

log = logging.getLogger(__name__)

# Handler type alias
Handler = Callable[["WorkingMemory"], Dict[str, Any]]

# Per-call condition cache type: (fact_name, op, condition_value, fact_value) → bool
_ConditionKey = Tuple[str, str, Any, Any]


class RuleEngine:
    """
    Stateless engine that matches rules against working memory and executes
    their actions.

    A single RuleEngine instance should be shared across all inference
    sessions within a process.  It holds no per-session state.
    """

    def __init__(self, handlers: Optional[Dict[str, Handler]] = None) -> None:
        self._handlers: Dict[str, Handler] = dict(handlers or {})
        # Per-match-call condition result cache (reset by caller between runs)
        # Maps (fact_name, op, cmp_value, current_fact_value) → bool
        self._condition_cache: Dict[_ConditionKey, bool] = {}

    # ── public API ────────────────────────────────────────────────────────────

    def register_handler(self, name: str, fn: Handler) -> None:
        """Register (or replace) a named computation handler."""
        if not callable(fn):
            raise TypeError(f"Handler for {name!r} must be callable.")
        self._handlers[name] = fn
        log.debug("Handler registered: %r", name)

    def match(
        self,
        rule: Rule,
        memory: WorkingMemory,
        metrics_collector: Optional[Any] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Evaluate all of a rule's conditions against working memory.

        Upgrade: PARTIAL MATCHING & LAZY EVALUATION (#6)
        -------------------------------------------------
        Conditions are evaluated in order with early termination on first
        failure (short-circuit AND).  A per-call cache avoids re-evaluating
        identical predicates for multiple rules in the same match phase.

        Parameters
        ----------
        rule             : Rule to match.
        memory           : Current working memory.
        metrics_collector: Optional MetricsCollector for tracking stats.

        Returns
        -------
        Dict[fact_name, fact_value] if all conditions hold, else None.
        """
        if not rule.enabled:
            return None

        matched: Dict[str, Any] = {}
        remaining_conditions = len(rule.conditions)

        for condition in rule.conditions:
            # Build cache key from the condition descriptor + current fact value
            fact_val = memory.get_value(condition.fact)
            cache_key: _ConditionKey = (
                condition.fact, condition.op,
                # Make condition.value hashable for dict-type values
                str(condition.value) if isinstance(condition.value, (dict, list)) else condition.value,
                str(fact_val) if isinstance(fact_val, (dict, list)) else fact_val,
            )

            cached = self._condition_cache.get(cache_key)
            if cached is not None:
                result = cached
            else:
                result = self._evaluate_condition(condition, memory)
                self._condition_cache[cache_key] = result
                if metrics_collector is not None:
                    metrics_collector.inc_conditions_evaluated()

            if not result:
                # Short-circuit: skip remaining conditions
                remaining = remaining_conditions - list(rule.conditions).index(condition) - 1
                if metrics_collector is not None and remaining > 0:
                    metrics_collector.inc_conditions_skipped(remaining)
                return None

            matched[condition.fact] = fact_val
            remaining_conditions -= 1

        return matched

    def clear_condition_cache(self) -> None:
        """Reset the per-call condition cache.  Call between forward-chain cycles."""
        self._condition_cache.clear()

    def execute(
        self,
        rule: Rule,
        memory: WorkingMemory,
        matched_facts: Optional[Dict[str, Any]] = None,
        propagator: Optional["UncertaintyPropagator"] = None,
    ) -> Dict[str, Any]:
        """
        Execute all of a rule's actions against working memory.

        Upgrade: CLEAN EXTENSIBILITY LAYER (#9)
        ----------------------------------------
        Invokes registered pre-fire and post-fire hooks around execution.

        Returns a dict of all facts that were asserted or modified.
        """
        # Pre-fire hooks
        for hook in ExtensionRegistry.get_pre_fire_hooks():
            try:
                hook(rule, memory)
            except Exception as exc:  # noqa: BLE001
                log.warning("Pre-fire hook raised: %s", exc)

        all_derived: Dict[str, Any] = {}

        # Upgrade #4: UNCERTAINTY PROPAGATION
        # Compute output confidence from matched input fact confidences.
        output_confidence: Optional[float] = None
        if propagator is not None and matched_facts:
            output_confidence = propagator.compute(
                antecedent_names=list(matched_facts.keys()),
                memory=memory,
                rule_weight=rule.weight,
            )

        for action in rule.actions:
            try:
                derived = self._execute_action(action, memory, output_confidence=output_confidence)
                all_derived.update(derived)
            except Exception as exc:  # noqa: BLE001
                log.error(
                    "Error executing action %r in rule %r: %s",
                    action,
                    rule.id,
                    exc,
                )
                raise

        # Post-fire hooks
        for hook in ExtensionRegistry.get_post_fire_hooks():
            try:
                hook(rule, memory, all_derived)
            except Exception as exc:  # noqa: BLE001
                log.warning("Post-fire hook raised: %s", exc)

        return all_derived

    # ── condition evaluation ──────────────────────────────────────────────────

    def evaluate_condition(
        self, condition: RuleCondition, memory: WorkingMemory
    ) -> bool:
        """Public wrapper — lets the InferenceEngine call this directly."""
        return self._evaluate_condition(condition, memory)

    def _evaluate_condition(
        self, cond: RuleCondition, memory: WorkingMemory
    ) -> bool:
        """
        Evaluate a single condition against working memory.

        Returns True iff the condition holds.  TypeError / comparison
        errors (e.g. comparing None to an int) return False gracefully.
        """
        val = memory.get_value(cond.fact)
        op = cond.op
        cmp = cond.value

        try:
            # ── scalar comparisons ─────────────────────────────────────────
            if op == "eq":
                return val == cmp
            if op == "ne":
                return val != cmp
            if op == "gt":
                return val is not None and val > cmp
            if op == "gte":
                return val is not None and val >= cmp
            if op == "lt":
                return val is not None and val < cmp
            if op == "lte":
                return val is not None and val <= cmp

            # ── membership ────────────────────────────────────────────────
            if op == "in":
                return val in (cmp or [])
            if op == "not_in":
                return val not in (cmp or [])

            # ── null / bool ───────────────────────────────────────────────
            if op == "is_none":
                return val is None
            if op == "is_not_none":
                return val is not None
            if op == "bool_true":
                return bool(val)
            if op == "bool_false":
                return not bool(val)

            # ── string contains ───────────────────────────────────────────
            if op == "contains":
                return val is not None and cmp in val

            # ── collection length ─────────────────────────────────────────
            if op == "len_eq":
                return val is not None and len(val) == cmp
            if op == "len_gt":
                return val is not None and len(val) > cmp
            if op == "len_gte":
                return val is not None and len(val) >= cmp
            if op == "len_lt":
                return val is not None and len(val) < cmp
            if op == "len_lte":
                return val is not None and len(val) <= cmp

            # ── dict-value aggregates ─────────────────────────────────────
            if op == "any_value_eq":
                return (
                    isinstance(val, dict)
                    and bool(val)
                    and any(v == cmp for v in val.values())
                )
            if op == "any_value_ne":
                return (
                    isinstance(val, dict)
                    and bool(val)
                    and any(v != cmp for v in val.values())
                )
            if op == "any_value_gt":
                return (
                    isinstance(val, dict)
                    and bool(val)
                    and any(v > cmp for v in val.values())
                )
            if op == "any_value_gte":
                return (
                    isinstance(val, dict)
                    and bool(val)
                    and any(v >= cmp for v in val.values())
                )
            if op == "all_value_eq":
                return (
                    isinstance(val, dict)
                    and bool(val)
                    and all(v == cmp for v in val.values())
                )

            # ── fact-to-fact comparisons ──────────────────────────────────
            # cmp is a *fact name*, not a literal value
            if op in ("lt_fact", "lte_fact", "gt_fact", "gte_fact", "eq_fact"):
                other = memory.get_value(str(cmp))
                if val is None or other is None:
                    return False
                if op == "lt_fact":
                    return val < other
                if op == "lte_fact":
                    return val <= other
                if op == "gt_fact":
                    return val > other
                if op == "gte_fact":
                    return val >= other
                if op == "eq_fact":
                    return val == other

        except TypeError:
            log.debug(
                "TypeError evaluating condition %r op=%r val=%r cmp=%r",
                cond.fact,
                op,
                val,
                cmp,
            )
            return False

        # Upgrade #6: TEMPORAL OPERATORS
        if op == "not_exists":
            # Negation-as-failure: true when fact is ABSENT from memory
            return not memory.has_fact(cond.fact)

        if op in ("within_last", "older_than", "before_time", "after_time"):
            fact = memory.get_fact(cond.fact)
            now  = _dt.now()
            if op == "within_last":
                if fact is None: return False
                return (now - fact.timestamp).total_seconds() <= float(cmp)
            if op == "older_than":
                if fact is None: return False
                return (now - fact.timestamp).total_seconds() > float(cmp)
            if op == "before_time":
                if fact is None: return False
                dt_cmp = _dt.fromisoformat(cmp) if isinstance(cmp, str) else cmp
                return fact.timestamp < dt_cmp
            if op == "after_time":
                if fact is None: return False
                dt_cmp = _dt.fromisoformat(cmp) if isinstance(cmp, str) else cmp
                return fact.timestamp > dt_cmp

        # Upgrade: CLEAN EXTENSIBILITY LAYER (#9)
        # Check custom operators registered via ExtensionRegistry
        custom_op = ExtensionRegistry.get_operator(op)
        if custom_op is not None:
            try:
                return bool(custom_op(val, cmp))
            except Exception as exc:  # noqa: BLE001
                log.debug(
                    "Custom operator %r raised for fact %r val=%r cmp=%r: %s",
                    op, cond.fact, val, cmp, exc,
                )
                return False

        raise ValueError(f"Unknown operator: {op!r}")

    # ── action execution ──────────────────────────────────────────────────────

    def _execute_action(
        self, action: RuleAction, memory: WorkingMemory,
        output_confidence: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Execute a single action, modifying working memory as needed.

        Returns a dict of {fact_name: new_value} for every fact changed.
        """
        atype = action.type

        if atype == "set_fact":
            _conf = output_confidence if output_confidence is not None else 1.0
            memory.assert_fact(action.fact, action.value, confidence=_conf, source="inferred")
            return {action.fact: action.value}

        if atype == "set_fact_if_unset":
            if (
                not memory.has_fact(action.fact)
                or memory.get_value(action.fact) is None
            ):
                memory.assert_fact(action.fact, action.value, source="inferred")
                return {action.fact: action.value}
            return {}

        if atype == "retract_fact":
            memory.retract_fact(action.fact)
            return {}

        if atype == "call":
            handler = self._handlers.get(action.handler)
            if handler is None:
                raise ValueError(
                    f"No handler registered for {action.handler!r}.  "
                    f"Available handlers: {list(self._handlers)}"
                )
            result = handler(memory)
            return result if isinstance(result, dict) else {}

        raise ValueError(f"Unknown action type: {atype!r}")

    # ── introspection ─────────────────────────────────────────────────────────

    def list_handlers(self) -> List[str]:
        """Return the names of all registered handlers."""
        return list(self._handlers.keys())

    def has_handler(self, name: str) -> bool:
        return name in self._handlers

    def __repr__(self) -> str:
        return f"RuleEngine(handlers={list(self._handlers)})"
