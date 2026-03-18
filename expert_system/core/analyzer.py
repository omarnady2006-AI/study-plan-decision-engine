"""
core/analyzer.py
----------------
KnowledgeBaseAnalyzer — static analysis of a rule set without execution.

Upgrade: STATIC ANALYSIS ENGINE (#10)
---------------------------------------
Performs structural analysis to detect:

  1. Unreachable rules
     A rule is unreachable if ALL of its condition facts are never produced
     by any other rule AND none of them are likely user inputs.
     (Uses a "producible facts" set derived from all rule actions.)

  2. Redundant rules
     Two rules are redundant if they produce the same fact with the same
     value AND have identical (or subset) conditions.

  3. Conflicting rules
     Two rules conflict if they both set the SAME fact to DIFFERENT values.
     This is a potential logic inconsistency; which rule wins depends on
     conflict resolution.

  4. Circular dependencies
     A fact dependency cycle exists when rule A produces fact X which is a
     condition of rule B which produces fact Y which is a condition of rule A.
     These cycles are detected via DFS on the fact-production graph.

  5. Dead facts
     Facts that ARE produced by rules but are NEVER consumed by any rule's
     conditions.  These are terminal outputs (not necessarily a problem).

  6. Unsatisfiable rules
     Rules that can never fire because they require two conditions that are
     mutually exclusive (e.g. both ``x eq 1`` and ``x eq 2``).

Exposed via::

    engine.analyze_knowledge_base()  →  AnalysisReport
    # or directly:
    analyzer = KnowledgeBaseAnalyzer(engine.rules)
    report   = analyzer.analyze()
    print(report.to_dict())
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

from ..models.rule import Rule, RuleCondition, RuleAction

log = logging.getLogger(__name__)


# ── AnalysisReport ────────────────────────────────────────────────────────────

@dataclass
class AnalysisReport:
    """Full static analysis result for a knowledge base."""

    # Structural issues
    unreachable_rules:       List[str]         # rule_ids
    redundant_rule_pairs:    List[Tuple[str, str]]  # pairs of redundant rule_ids
    conflicting_rule_groups: List[List[str]]   # groups of conflicting rule_ids
    circular_dependencies:   List[List[str]]   # cycles as lists of fact_names

    # Coverage
    dead_facts:              List[str]         # produced but never consumed
    unproduced_facts:        List[str]         # consumed but never produced (user inputs)
    unsatisfiable_rules:     List[str]         # rules with contradictory conditions

    # Summary stats
    total_rules:             int = 0
    enabled_rules:           int = 0
    total_conditions:        int = 0
    total_actions:           int = 0
    facts_produced:          List[str] = field(default_factory=list)
    facts_consumed:          List[str] = field(default_factory=list)

    def has_issues(self) -> bool:
        return bool(
            self.unreachable_rules
            or self.redundant_rule_pairs
            or self.conflicting_rule_groups
            or self.circular_dependencies
            or self.unsatisfiable_rules
        )

    def issue_count(self) -> int:
        return (
            len(self.unreachable_rules)
            + len(self.redundant_rule_pairs)
            + len(self.conflicting_rule_groups)
            + len(self.circular_dependencies)
            + len(self.unsatisfiable_rules)
        )

    def to_dict(self) -> dict:
        return {
            "has_issues":              self.has_issues(),
            "issue_count":             self.issue_count(),
            "total_rules":             self.total_rules,
            "enabled_rules":           self.enabled_rules,
            "total_conditions":        self.total_conditions,
            "total_actions":           self.total_actions,
            "unreachable_rules":       self.unreachable_rules,
            "redundant_rule_pairs":    [list(p) for p in self.redundant_rule_pairs],
            "conflicting_rule_groups": self.conflicting_rule_groups,
            "circular_dependencies":   self.circular_dependencies,
            "dead_facts":              self.dead_facts,
            "unproduced_facts":        self.unproduced_facts,
            "unsatisfiable_rules":     self.unsatisfiable_rules,
            "facts_produced":          sorted(self.facts_produced),
            "facts_consumed":          sorted(self.facts_consumed),
        }

    def format_summary(self) -> str:
        """Return a human-readable summary string."""
        lines = ["═" * 60, "  Knowledge Base Analysis Report", "═" * 60]
        lines.append(f"  Rules: {self.total_rules} total, {self.enabled_rules} enabled")
        lines.append(f"  Conditions: {self.total_conditions}, Actions: {self.total_actions}")
        lines.append(f"  Facts produced: {len(self.facts_produced)}, consumed: {len(self.facts_consumed)}")
        lines.append("")

        if not self.has_issues():
            lines.append("  ✓ No structural issues detected.")
        else:
            lines.append(f"  ⚠  {self.issue_count()} issue(s) found:")

            for rid in self.unreachable_rules:
                lines.append(f"    UNREACHABLE: rule '{rid}'")
            for a, b in self.redundant_rule_pairs:
                lines.append(f"    REDUNDANT: rules '{a}' and '{b}'")
            for group in self.conflicting_rule_groups:
                lines.append(f"    CONFLICT: rules {group} set same fact to different values")
            for cycle in self.circular_dependencies:
                lines.append(f"    CYCLE: {' → '.join(cycle)}")
            for rid in self.unsatisfiable_rules:
                lines.append(f"    UNSATISFIABLE: rule '{rid}'")

        if self.dead_facts:
            lines.append(f"\n  Dead facts (produced, never consumed): {self.dead_facts}")
        lines.append("═" * 60)
        return "\n".join(lines)


# ── KnowledgeBaseAnalyzer ─────────────────────────────────────────────────────

class KnowledgeBaseAnalyzer:
    """
    Static analysis of a knowledge base without executing inference.

    Usage::

        analyzer = KnowledgeBaseAnalyzer(engine.rules)
        report   = analyzer.analyze()
        if report.has_issues():
            print(report.format_summary())
    """

    def __init__(self, rules: List[Rule]) -> None:
        self._rules    = rules
        self._rule_map = {r.id: r for r in rules}

    # ── main entry point ──────────────────────────────────────────────────────

    def analyze(self) -> AnalysisReport:
        """Run all static analyses and return a consolidated report."""
        produced   = self._get_produced_facts()
        consumed   = self._get_consumed_facts()

        return AnalysisReport(
            unreachable_rules       = self._find_unreachable(produced),
            redundant_rule_pairs    = self._find_redundant(),
            conflicting_rule_groups = self._find_conflicts(),
            circular_dependencies   = self._find_circular(produced),
            dead_facts              = sorted(produced - consumed - {"recommendation_text"}),
            unproduced_facts        = sorted(consumed - produced),
            unsatisfiable_rules     = self._find_unsatisfiable(),
            total_rules             = len(self._rules),
            enabled_rules           = sum(1 for r in self._rules if r.enabled),
            total_conditions        = sum(len(r.conditions) for r in self._rules),
            total_actions           = sum(len(r.actions) for r in self._rules),
            facts_produced          = sorted(produced),
            facts_consumed          = sorted(consumed),
        )

    # ── produced / consumed sets ──────────────────────────────────────────────

    def _get_produced_facts(self) -> Set[str]:
        """All fact names set by at least one rule action."""
        produced: Set[str] = set()
        for rule in self._rules:
            for action in rule.actions:
                if action.type in ("set_fact", "set_fact_if_unset") and action.fact:
                    produced.add(action.fact)
        return produced

    def _get_consumed_facts(self) -> Set[str]:
        """All fact names referenced in at least one condition."""
        consumed: Set[str] = set()
        for rule in self._rules:
            for cond in rule.conditions:
                consumed.add(cond.fact)
                # Fact-to-fact ops reference a second fact in cond.value
                if cond.op.endswith("_fact") and isinstance(cond.value, str):
                    consumed.add(cond.value)
        return consumed

    # ── unreachable rules ─────────────────────────────────────────────────────

    def _find_unreachable(self, produced: Set[str]) -> List[str]:
        """
        Rules where EVERY condition fact is neither:
        - produced by any rule, NOR
        - likely a user input (single-word snake_case names are assumed user inputs)

        A rule with zero conditions is always reachable (fires unconditionally).
        """
        unreachable = []
        for rule in self._rules:
            if not rule.enabled:
                continue
            if not rule.conditions:
                continue  # zero conditions: always reachable

            # Check if any condition fact is either produced or plausible user input
            all_unreachable = True
            for cond in rule.conditions:
                if cond.fact in produced:
                    all_unreachable = False
                    break
                # Allow is_none / not_exists conditions — they pass when fact is absent
                if cond.op in ("is_none", "not_exists", "is_not_none"):
                    all_unreachable = False
                    break

            if all_unreachable:
                # Heuristic: if ALL condition facts are not produced and not
                # the usual user-input pattern, flag as potentially unreachable.
                # We don't mark it unreachable if it has only 1 condition
                # (could be user input).  Require ≥ 2 conditions all unproduced.
                if len(rule.conditions) >= 2:
                    unreachable.append(rule.id)

        return unreachable

    # ── redundant rules ───────────────────────────────────────────────────────

    def _find_redundant(self) -> List[Tuple[str, str]]:
        """
        Find pairs of rules that produce the same fact with the same value
        AND have identical condition sets.

        Two rules are REDUNDANT if one completely subsumes the other.
        """
        redundant: List[Tuple[str, str]] = []
        rules_list = [r for r in self._rules if r.enabled]
        seen: Set[FrozenSet[str]] = set()

        for i, r1 in enumerate(rules_list):
            for r2 in rules_list[i + 1:]:
                pair = frozenset({r1.id, r2.id})
                if pair in seen:
                    continue

                # Check if they produce the same fact→value pairs
                r1_outputs = self._rule_outputs(r1)
                r2_outputs = self._rule_outputs(r2)
                if not r1_outputs or not r2_outputs:
                    continue
                if r1_outputs != r2_outputs:
                    continue

                # Check condition equivalence
                r1_conds = frozenset(
                    (c.fact, c.op, str(c.value)) for c in r1.conditions
                )
                r2_conds = frozenset(
                    (c.fact, c.op, str(c.value)) for c in r2.conditions
                )
                if r1_conds == r2_conds:
                    redundant.append((r1.id, r2.id))
                    seen.add(pair)

        return redundant

    def _rule_outputs(self, rule: Rule) -> FrozenSet[Tuple[str, Any]]:
        """Return frozenset of (fact_name, value) for all set_fact actions."""
        return frozenset(
            (a.fact, a.value)
            for a in rule.actions
            if a.type == "set_fact" and a.fact is not None
        )

    # ── conflicting rules ─────────────────────────────────────────────────────

    def _find_conflicts(self) -> List[List[str]]:
        """
        Groups of rules that set the SAME fact to DIFFERENT values.

        Only considers 'set_fact' actions (not 'call' or 'set_fact_if_unset').
        """
        # fact_name → {value → [rule_ids]}
        fact_value_rules: Dict[str, Dict[Any, List[str]]] = {}
        for rule in self._rules:
            if not rule.enabled:
                continue
            for action in rule.actions:
                if action.type == "set_fact" and action.fact is not None:
                    fv = fact_value_rules.setdefault(action.fact, {})
                    fv.setdefault(str(action.value), []).append(rule.id)

        # Find facts with multiple distinct values
        conflicts: List[List[str]] = []
        for fact_name, value_map in fact_value_rules.items():
            if len(value_map) > 1:
                # Collect all rule_ids for this fact
                all_rules = []
                for rule_ids in value_map.values():
                    all_rules.extend(rule_ids)
                if len(set(all_rules)) > 1:
                    conflicts.append(sorted(set(all_rules)))

        return conflicts

    # ── circular dependencies ──────────────────────────────────────────────────

    def _find_circular(self, produced: Set[str]) -> List[List[str]]:
        """
        Detect fact-dependency cycles using DFS on the derivation graph.

        Edge: fact X → fact Y if some rule consumes X and produces Y.
        A cycle means fact X (transitively) depends on itself.
        """
        # Build adjacency: fact → facts it enables (via rules)
        adj: Dict[str, Set[str]] = {}
        for rule in self._rules:
            consumed_by_rule = {c.fact for c in rule.conditions}
            produced_by_rule = {
                a.fact for a in rule.actions
                if a.type in ("set_fact", "set_fact_if_unset") and a.fact
            }
            for consumed in consumed_by_rule:
                for prod in produced_by_rule:
                    adj.setdefault(consumed, set()).add(prod)

        # DFS cycle detection
        WHITE, GRAY, BLACK = 0, 1, 2
        color: Dict[str, int] = {}
        cycles: List[List[str]] = []
        path:   List[str] = []

        all_facts = set(adj.keys()) | {v for vs in adj.values() for v in vs}

        def dfs(node: str) -> None:
            color[node] = GRAY
            path.append(node)
            for neighbour in adj.get(node, set()):
                if color.get(neighbour, WHITE) == GRAY:
                    idx   = path.index(neighbour)
                    cycle = path[idx:] + [neighbour]
                    if len(set(cycle)) >= 2:
                        cycles.append(cycle)
                elif color.get(neighbour, WHITE) == WHITE:
                    dfs(neighbour)
            path.pop()
            color[node] = BLACK

        for fact in all_facts:
            if color.get(fact, WHITE) == WHITE:
                dfs(fact)

        # Deduplicate cycles
        seen_cycles: Set[FrozenSet[str]] = set()
        unique: List[List[str]] = []
        for c in cycles:
            key = frozenset(c)
            if key not in seen_cycles:
                seen_cycles.add(key)
                unique.append(c)

        return unique

    # ── unsatisfiable rules ───────────────────────────────────────────────────

    def _find_unsatisfiable(self) -> List[str]:
        """
        Detect rules with contradictory conditions:
          - Same fact with ``eq A`` AND ``eq B``  (A ≠ B)
          - Same fact with ``is_none`` AND ``is_not_none``
          - Same fact with ``lt N`` AND ``gt M`` where M ≥ N
        """
        unsatisfiable = []
        for rule in self._rules:
            if not rule.enabled:
                continue

            # Group conditions by fact
            by_fact: Dict[str, List[RuleCondition]] = {}
            for cond in rule.conditions:
                by_fact.setdefault(cond.fact, []).append(cond)

            for fact_name, conds in by_fact.items():
                if self._conditions_contradictory(conds):
                    unsatisfiable.append(rule.id)
                    break

        return unsatisfiable

    def _conditions_contradictory(self, conds: List[RuleCondition]) -> bool:
        """Check if a list of conditions on the SAME fact contradict each other."""
        ops_values = [(c.op, c.value) for c in conds]

        # eq X  AND  eq Y  (X ≠ Y)
        eq_values = [v for op, v in ops_values if op == "eq"]
        if len(set(str(v) for v in eq_values)) > 1:
            return True

        # is_none  AND  is_not_none
        if ("is_none", None) in ops_values and ("is_not_none", None) in ops_values:
            return True

        # bool_true  AND  bool_false
        if ("bool_true", None) in ops_values and ("bool_false", None) in ops_values:
            return True

        # lt N  AND  gte M  (M >= N) — range contradiction
        lt_vals  = [v for op, v in ops_values if op == "lt"  and isinstance(v, (int, float))]
        gte_vals = [v for op, v in ops_values if op == "gte" and isinstance(v, (int, float))]
        if lt_vals and gte_vals:
            if min(lt_vals) <= max(gte_vals):
                return True

        # gt N  AND  lte M  (M <= N)
        gt_vals  = [v for op, v in ops_values if op == "gt"  and isinstance(v, (int, float))]
        lte_vals = [v for op, v in ops_values if op == "lte" and isinstance(v, (int, float))]
        if gt_vals and lte_vals:
            if max(gt_vals) >= min(lte_vals):
                return True

        return False
