"""
core/rete.py
------------
Rete-Like Matching Network — alpha and beta node caching.

Upgrade: RETE-LIKE MATCHING LAYER (#3)
----------------------------------------
Classic Rete (Forgy, 1982) compiles rules into a discrimination network
that avoids re-evaluating conditions whose input facts have not changed.

This implementation is a SIMPLIFIED Rete ("Rete-lite") capturing the key
performance properties:

  Alpha nodes   — one per unique condition predicate.  Cache the truth
                  value of a single condition.  Re-evaluated only when
                  the fact they reference is modified.

  Beta nodes    — one per rule.  Maintain the join of all alpha nodes for
                  that rule (AND of all conditions).  Track whether the rule
                  is currently "fully activated" (all conditions pass).

  Invalidation  — when fact X changes, only alpha nodes for conditions on
                  X are invalidated.  Beta nodes that contain an invalidated
                  alpha are also marked stale.

Compared to naive re-evaluation
--------------------------------
  Naive:   evaluate all conditions for all rules every cycle → O(R × C)
  Rete:    invalidate changed alphas + re-evaluate stale betas → O(|ΔF| × C_avg)

  Where R = rules, C = conditions/rule, ΔF = changed facts this cycle,
  C_avg = avg conditions referencing a single fact.

Integration
-----------
The ReteNetwork is built once in the InferenceEngine constructor.  Each
forward_chain() cycle calls ``rete.notify_changes(changed_facts, memory)``
to update the network, then ``rete.get_activated_rules()`` to retrieve
currently matching rules without full re-evaluation.

The existing RuleEngine.match() is still the authoritative evaluator.
Rete is an optimization layer, NOT a replacement — it provides an
efficiently-updated candidate list that the RuleEngine then verifies.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Set, Tuple

from ..models.rule import Rule, RuleCondition

log = logging.getLogger(__name__)

# Sentinel for "never evaluated"
_UNSET = object()


# ── AlphaNode ─────────────────────────────────────────────────────────────────

class AlphaNode:
    """
    Caches the truth value of a single condition predicate.

    An alpha node wraps one RuleCondition and stores:
    - the last seen fact value  (to detect if re-evaluation is needed)
    - the cached boolean result

    The node is STALE when the fact value has changed and the cache is
    out of date.  The engine marks nodes stale via ``invalidate()``.
    """

    __slots__ = ("_condition", "_cached_result", "_last_value", "_stale")

    def __init__(self, condition: RuleCondition) -> None:
        self._condition    = condition
        self._cached_result: Optional[bool] = None
        self._last_value:    Any             = _UNSET
        self._stale:         bool            = True

    # ── public ───────────────────────────────────────────────────────────────

    @property
    def condition(self) -> RuleCondition:
        return self._condition

    @property
    def fact_name(self) -> str:
        return self._condition.fact

    def is_stale(self) -> bool:
        return self._stale

    def invalidate(self) -> None:
        """Mark this node stale so it is re-evaluated on next access."""
        self._stale = True
        self._cached_result = None

    def evaluate(self, memory_value: Any, evaluator: Callable) -> bool:
        """
        Evaluate this condition.  Uses cached result if not stale.

        Parameters
        ----------
        memory_value : Current raw value of the condition fact.
        evaluator    : Callable(condition, memory_proxy) → bool
        """
        if not self._stale and memory_value == self._last_value:
            return self._cached_result  # type: ignore[return-value]

        # Need re-evaluation
        self._last_value    = memory_value
        self._cached_result = bool(evaluator(self._condition))
        self._stale         = False
        return self._cached_result

    def get_cached(self) -> Optional[bool]:
        """Return cached result without re-evaluation; None if stale."""
        return None if self._stale else self._cached_result

    def __repr__(self) -> str:
        state = "STALE" if self._stale else f"{self._cached_result}"
        return f"AlphaNode({self._condition.fact!r} {self._condition.op} → {state})"


# ── BetaNode ──────────────────────────────────────────────────────────────────

class BetaNode:
    """
    Join node for a single rule (AND of all its alpha nodes).

    Maintains whether the rule is currently fully activated.
    The ``_stale`` flag is set when any constituent alpha node is invalidated.
    """

    __slots__ = ("_rule", "_alpha_nodes", "_activated", "_stale")

    def __init__(self, rule: Rule, alpha_nodes: List[AlphaNode]) -> None:
        self._rule        = rule
        self._alpha_nodes = alpha_nodes
        self._activated   = False
        self._stale       = True

    @property
    def rule(self) -> Rule:
        return self._rule

    def is_stale(self) -> bool:
        return self._stale or any(a.is_stale() for a in self._alpha_nodes)

    def mark_stale(self) -> None:
        self._stale = True

    def evaluate(self, memory_values: Dict[str, Any], evaluator: Callable) -> bool:
        """
        Evaluate this rule's activation state.

        Short-circuits on first failing alpha node (AND semantics).
        """
        if not self._rule.enabled:
            self._activated = False
            self._stale     = False
            return False

        for alpha in self._alpha_nodes:
            fact_val = memory_values.get(alpha.fact_name)
            result   = alpha.evaluate(fact_val, lambda c: evaluator(c))
            if not result:
                self._activated = False
                self._stale     = False
                return False

        self._activated = True
        self._stale     = False
        return True

    def get_cached_activation(self) -> Optional[bool]:
        """Return cached activation without re-evaluation; None if stale."""
        if self.is_stale():
            return None
        return self._activated

    def __repr__(self) -> str:
        state = "STALE" if self.is_stale() else f"activated={self._activated}"
        return f"BetaNode(rule={self._rule.id!r}, {state})"


# ── ReteNetwork ───────────────────────────────────────────────────────────────

class ReteNetwork:
    """
    Rete-like matching network over a rule set.

    Responsibilities
    ----------------
    1. Build alpha nodes (shared across rules with identical conditions).
    2. Build beta nodes (one per rule, joins all its alpha nodes).
    3. Accept fact-change notifications and invalidate affected nodes.
    4. Provide ``get_activated_rules()`` — rules whose all conditions pass.

    Sharing alpha nodes
    -------------------
    Two conditions with the same (fact, op, value) share ONE alpha node.
    This is the key optimisation: if both ``urgency_high`` and
    ``stress_level_high`` require ``urgency is_not_none``, that predicate
    is evaluated exactly once per cycle regardless of how many rules use it.
    """

    def __init__(self) -> None:
        # (fact, op, str(value)) → AlphaNode  (shared across rules)
        self._alpha_nodes: Dict[Tuple[str, str, str], AlphaNode] = {}
        # rule_id → BetaNode
        self._beta_nodes: Dict[str, BetaNode] = {}
        # fact_name → set of alpha-node keys that depend on it
        self._fact_alpha_map: Dict[str, Set[Tuple[str, str, str]]] = {}

    # ── construction ─────────────────────────────────────────────────────────

    def build(self, rules: List[Rule]) -> None:
        """Build or rebuild the network from a list of rules."""
        self._alpha_nodes.clear()
        self._beta_nodes.clear()
        self._fact_alpha_map.clear()

        for rule in rules:
            self._add_rule_nodes(rule)

        log.debug(
            "ReteNetwork built: %d alpha nodes, %d beta nodes.",
            len(self._alpha_nodes), len(self._beta_nodes),
        )

    def add_rule(self, rule: Rule) -> None:
        """Add a single rule to the network."""
        self._add_rule_nodes(rule)

    def remove_rule(self, rule_id: str) -> bool:
        """Remove a rule's beta node.  Alpha nodes are not removed (may be shared)."""
        removed = rule_id in self._beta_nodes
        self._beta_nodes.pop(rule_id, None)
        return removed

    def _add_rule_nodes(self, rule: Rule) -> None:
        alphas: List[AlphaNode] = []
        for cond in rule.conditions:
            key = (cond.fact, cond.op, str(cond.value))
            if key not in self._alpha_nodes:
                self._alpha_nodes[key] = AlphaNode(cond)
                self._fact_alpha_map.setdefault(cond.fact, set()).add(key)
            alphas.append(self._alpha_nodes[key])
        self._beta_nodes[rule.id] = BetaNode(rule, alphas)

    # ── change notification ───────────────────────────────────────────────────

    def notify_changes(self, changed_facts: FrozenSet[str]) -> None:
        """
        Invalidate all alpha nodes for conditions on the changed facts.

        Call this at the start of each forward-chain cycle with the set of
        facts that were modified in the previous cycle.
        """
        affected_betas: Set[str] = set()
        for fact_name in changed_facts:
            for key in self._fact_alpha_map.get(fact_name, set()):
                alpha = self._alpha_nodes.get(key)
                if alpha:
                    alpha.invalidate()
                    # Mark any beta that uses this alpha as stale
                    for rule_id, beta in self._beta_nodes.items():
                        if alpha in beta._alpha_nodes:
                            beta.mark_stale()
                            affected_betas.add(rule_id)

        log.debug(
            "ReteNetwork: %d facts changed → %d beta nodes stale.",
            len(changed_facts), len(affected_betas),
        )

    def invalidate_all(self) -> None:
        """Mark all nodes stale — use on cycle 1 (full re-evaluation needed)."""
        for alpha in self._alpha_nodes.values():
            alpha.invalidate()
        for beta in self._beta_nodes.values():
            beta.mark_stale()

    # ── activation query ──────────────────────────────────────────────────────

    def get_activated_rules(
        self,
        memory,          # WorkingMemory
        rule_engine,     # RuleEngine (for condition evaluator)
        only_stale: bool = True,
    ) -> List[Rule]:
        """
        Return rules that are currently fully activated (all conditions pass).

        Parameters
        ----------
        memory      : Current WorkingMemory.
        rule_engine : Used to call evaluate_condition().
        only_stale  : If True, only re-evaluate stale betas (optimised).
                      If False, re-evaluate all (authoritative but slower).

        Returns
        -------
        List[Rule]
            Rules whose conditions all pass.  Disabled rules are excluded.
        """
        # Build a lightweight fact-value lookup for alpha evaluation
        def make_evaluator(memory_):
            def _eval(cond: RuleCondition) -> bool:
                return rule_engine.evaluate_condition(cond, memory_)
            return _eval

        evaluator = make_evaluator(memory)

        # Pre-fetch memory values for all fact names in the network
        fact_names = set(self._fact_alpha_map.keys())
        memory_values = {
            fn: memory.get_value(fn) for fn in fact_names
        }

        activated: List[Rule] = []
        for rule_id, beta in self._beta_nodes.items():
            if not beta.rule.enabled:
                continue

            if only_stale and not beta.is_stale():
                # Use cached result
                if beta.get_cached_activation():
                    activated.append(beta.rule)
                continue

            # Full evaluation with shared alpha cache
            if beta.evaluate(memory_values, evaluator):
                activated.append(beta.rule)

        return activated

    def get_candidate_rules(self, changed_facts: FrozenSet[str]) -> List[Rule]:
        """
        Return rules that MIGHT have changed their activation status due
        to *changed_facts* — a conservative super-set of truly-changed rules.

        Does NOT re-evaluate conditions; use for change-driven candidate
        selection before calling get_activated_rules().
        """
        candidates: Set[str] = set()
        for fact_name in changed_facts:
            for key in self._fact_alpha_map.get(fact_name, set()):
                for rule_id, beta in self._beta_nodes.items():
                    if self._alpha_nodes.get(key) in beta._alpha_nodes:
                        if beta.rule.enabled:
                            candidates.add(rule_id)

        # Always include rules with handler actions (conservative)
        for rule_id, beta in self._beta_nodes.items():
            if any(a.type == "call" for a in beta.rule.actions):
                candidates.add(rule_id)

        return [
            self._beta_nodes[rid].rule
            for rid in candidates
            if rid in self._beta_nodes
        ]

    # ── diagnostics ──────────────────────────────────────────────────────────

    def cache_stats(self) -> dict:
        """Return cache utilisation statistics."""
        total_alpha  = len(self._alpha_nodes)
        stale_alpha  = sum(1 for a in self._alpha_nodes.values() if a.is_stale())
        total_beta   = len(self._beta_nodes)
        stale_beta   = sum(1 for b in self._beta_nodes.values() if b.is_stale())
        activated    = sum(
            1 for b in self._beta_nodes.values()
            if b.get_cached_activation() is True
        )

        return {
            "alpha_nodes":        total_alpha,
            "alpha_stale":        stale_alpha,
            "alpha_cached_pct":   round(
                (total_alpha - stale_alpha) / max(1, total_alpha) * 100, 1
            ),
            "beta_nodes":         total_beta,
            "beta_stale":         stale_beta,
            "activated_rules":    activated,
        }

    def __repr__(self) -> str:
        stats = self.cache_stats()
        return (
            f"ReteNetwork("
            f"alpha={stats['alpha_nodes']}, "
            f"beta={stats['beta_nodes']}, "
            f"stale={stats['beta_stale']})"
        )
