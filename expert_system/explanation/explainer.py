"""
explanation/explainer.py
------------------------
Explainer — human-readable explanations of the inference engine's decisions.

Refactored from: ES_original/knowledge_base.py  (generate_explanation)
  - Original: one monolithic method that built a fixed-format string by
    inspecting hardcoded fact attributes on StudentFacts.
    No WHY / WHY NOT support.  Not reusable outside the study-plan domain.
  - New design: domain-independent Explainer that works from the
    ReasoningTrace and WorkingMemory.  Supports:
      • why(fact_name)      – why does this fact have its current value?
      • why_not(fact_name)  – why was this fact NOT derived?
      • full_report()       – structured human-readable summary
      • rule_summary()      – compact list of every rule that fired

All output is plain text (string).  The UI layer is responsible for
rendering / formatting.
"""

from __future__ import annotations

import textwrap
from typing import Any, Dict, List, Optional

from ..models.rule import Rule
from ..core.working_memory import WorkingMemory
from .trace import ReasoningTrace
from ..core.rule_engine import RuleEngine


class Explainer:
    """
    Translates reasoning traces into human-readable explanations.

    Parameters
    ----------
    rules : List[Rule]
        All rules in the knowledge base (needed for WHY NOT analysis).
    rule_engine : RuleEngine
        Used to re-evaluate conditions for WHY NOT analysis.
    """

    def __init__(
        self,
        rules: List[Rule],
        rule_engine: RuleEngine,
    ) -> None:
        self._rules = rules
        self._rule_engine = rule_engine

    # ═══════════════════════════════════════════════════════════════════════════
    # WHY  —  positive explanation
    # ═══════════════════════════════════════════════════════════════════════════

    def why(
        self,
        fact_name: str,
        trace: ReasoningTrace,
        memory: WorkingMemory,
    ) -> str:
        """
        WHY does *fact_name* have its current value?

        Walks the derivation chain from the goal fact back through the
        chain of rules that produced it, until user-supplied root facts
        are reached.

        Returns a multi-line string suitable for display.
        """
        lines: List[str] = []
        lines.append(f"WHY is '{fact_name}' = {memory.get_value(fact_name)!r}?")
        lines.append("─" * 60)

        if not memory.has_fact(fact_name):
            lines.append(f"  ✗ Fact '{fact_name}' is not in working memory.")
            return "\n".join(lines)

        # Check if it's a user-supplied fact
        fact = memory.get_fact(fact_name)
        if fact and fact.source == "user":
            lines.append(f"  ✓ '{fact_name}' was supplied directly by the user.")
            lines.append(f"    Value: {fact.value!r}   Confidence: {fact.confidence:.2f}")
            return "\n".join(lines)

        # Walk the derivation chain
        chain = trace.get_derivation_path(fact_name)

        if not chain:
            producing_rule = trace.get_producing_rule(fact_name)
            if producing_rule:
                lines.append(
                    f"  ✓ '{fact_name}' was derived by rule '{producing_rule}'."
                )
                self._append_rule_entry(lines, producing_rule, fact_name, trace)
            else:
                lines.append(
                    f"  ? '{fact_name}' is in memory but no derivation found "
                    f"(possibly set by a handler)."
                )
            return "\n".join(lines)

        for i, (derived_fact, rule_id) in enumerate(chain):
            indent = "  " + "  " * i
            lines.append(f"{indent}• '{derived_fact}' was derived by rule '{rule_id}':")
            self._append_rule_entry(lines, rule_id, derived_fact, trace, indent + "  ")

        lines.append("")
        lines.append("  Root facts (user-supplied):")
        all_user = memory.get_user_facts()
        for name, fact in list(all_user.items())[:8]:   # limit for readability
            lines.append(f"    {name} = {fact.value!r}")

        return "\n".join(lines)

    # ═══════════════════════════════════════════════════════════════════════════
    # WHY NOT  —  negative explanation
    # ═══════════════════════════════════════════════════════════════════════════

    def why_not(
        self,
        fact_name: str,
        memory: WorkingMemory,
        expected_value: Any = None,
    ) -> str:
        """
        WHY was *fact_name* NOT derived (or not set to *expected_value*)?

        For every rule that *could* derive *fact_name*, shows which
        conditions passed and which failed.

        This is the classic Expert System "why not" query.
        """
        lines: List[str] = []

        if expected_value is not None:
            lines.append(
                f"WHY NOT is '{fact_name}' = {expected_value!r}?"
            )
        else:
            lines.append(f"WHY NOT was '{fact_name}' derived?")
        lines.append("─" * 60)

        # Check current state
        if memory.has_fact(fact_name):
            current = memory.get_value(fact_name)
            if expected_value is None or current == expected_value:
                lines.append(
                    f"  ✓ '{fact_name}' IS in memory with value {current!r}."
                )
                return "\n".join(lines)
            else:
                lines.append(
                    f"  Note: '{fact_name}' is in memory but = {current!r}, "
                    f"not {expected_value!r}."
                )

        # Find candidate rules
        candidates = [
            rule for rule in self._rules
            if any(
                a.type == "set_fact" and a.fact == fact_name
                for a in rule.actions
            )
        ]

        if not candidates:
            lines.append(
                f"  ✗ No rule in the knowledge base produces '{fact_name}'."
            )
            return "\n".join(lines)

        lines.append(
            f"  Found {len(candidates)} rule(s) that could derive '{fact_name}':"
        )

        for rule in candidates:
            lines.append("")
            lines.append(f"  Rule: '{rule.id}' (priority={rule.priority})")
            lines.append(f"  Description: {rule.description}")

            if not rule.enabled:
                lines.append("    ⊘ Rule is DISABLED.")
                continue

            # Evaluate each condition
            all_passed = True
            for cond in rule.conditions:
                passed = self._rule_engine.evaluate_condition(cond, memory)
                fact_val = memory.get_value(cond.fact, "<absent>")
                status = "✓" if passed else "✗"
                lines.append(
                    f"    {status} Condition: {cond.fact!r} {cond.op} {cond.value!r}"
                    f"  (actual: {fact_val!r})"
                )
                if not passed:
                    all_passed = False

            if all_passed:
                # All conditions pass but fact not set?  Handler issue.
                target_action = next(
                    (a for a in rule.actions
                     if a.type == "set_fact" and a.fact == fact_name),
                    None,
                )
                if target_action and expected_value is not None:
                    lines.append(
                        f"    ⚠ All conditions pass but rule sets "
                        f"{fact_name!r} = {target_action.value!r}, "
                        f"not {expected_value!r}."
                    )
                else:
                    lines.append(
                        f"    ✓ All conditions PASS — rule WOULD fire."
                    )
            else:
                lines.append("    → Rule did NOT fire (conditions not met).")

        return "\n".join(lines)

    # ═══════════════════════════════════════════════════════════════════════════
    # FULL REPORT
    # ═══════════════════════════════════════════════════════════════════════════

    def full_report(
        self,
        trace: ReasoningTrace,
        memory: WorkingMemory,
    ) -> str:
        """
        Generate a comprehensive human-readable inference report.

        Refactored from: KnowledgeBase.generate_explanation()
        Preserves the spirit of the original while being domain-independent.
        """
        lines: List[str] = []

        sep = "=" * 65

        lines += [sep, "  EXPERT SYSTEM — INFERENCE REPORT", sep, ""]

        # ── input facts ────────────────────────────────────────────────────
        lines.append("INPUT FACTS (user-supplied):")
        for fact in sorted(memory.get_user_facts().values(), key=lambda f: f.name):
            lines.append(
                f"  • {fact.name}: {fact.value!r}  "
                f"(conf={fact.confidence:.2f})"
            )
        lines.append("")

        # ── inference summary ─────────────────────────────────────────────
        lines.append("INFERENCE SUMMARY:")
        for summary in trace.get_cycle_summaries():
            lines.append(
                f"  Cycle {summary.cycle}: "
                f"{len(summary.rules_fired)} rule(s) fired — {summary.message}"
            )
        lines.append(
            f"  Total steps: {trace.total_steps()}   "
            f"Total cycles: {trace.total_cycles()}"
        )
        lines.append("")

        # ── derived conclusions ───────────────────────────────────────────
        lines.append("DERIVED CONCLUSIONS:")
        inferred = memory.get_inferred_facts()
        for fact in sorted(inferred.values(), key=lambda f: f.name):
            producing_rule = trace.get_producing_rule(fact.name) or "handler"
            lines.append(
                f"  • {fact.name}: {fact.value!r}  "
                f"← rule '{producing_rule}'"
            )
        lines.append("")

        # ── applied rules ─────────────────────────────────────────────────
        fired_ids = trace.get_fired_rule_ids()
        lines.append(f"RULES APPLIED ({len(fired_ids)}):")
        for rule_id in fired_ids:
            rule = self._find_rule(rule_id)
            desc = rule.description if rule else "—"
            lines.append(f"  [{rule_id}] {desc}")
        lines.append("")

        # ── recommendations ───────────────────────────────────────────────
        lines.append("RECOMMENDATIONS:")
        rec = memory.get_value("recommendation_text")
        if rec:
            for line in textwrap.wrap(rec, width=60):
                lines.append(f"  • {line}")
        else:
            lines.append("  • Follow your generated study plan consistently.")

        learning_style = memory.get_value("learning_style")
        if learning_style:
            lines.append(f"  • Focus on {learning_style.lower()} learning methods.")

        urgency = memory.get_value("urgency", 0)
        if urgency and urgency >= 4:
            lines.append("  • Use intensive daily study sessions with milestones.")
        elif urgency:
            lines.append("  • Maintain a consistent, balanced daily schedule.")

        lines += ["", sep]
        return "\n".join(lines)

    # ═══════════════════════════════════════════════════════════════════════════
    # RULE SUMMARY
    # ═══════════════════════════════════════════════════════════════════════════

    def rule_summary(self, trace: ReasoningTrace) -> str:
        """Return a compact, numbered list of all rules that fired."""
        lines = ["RULE FIRING SEQUENCE:"]
        for i, entry in enumerate(trace.get_entries(), 1):
            derived = ", ".join(
                f"{k}={v!r}" for k, v in entry.derived_facts.items()
            ) or "(no facts derived)"
            lines.append(
                f"  {i:3d}. [{entry.rule_id}]  cycle={entry.cycle}  "
                f"→ {derived}"
            )
        if not trace.get_entries():
            lines.append("  (no rules fired)")
        return "\n".join(lines)

    # ── helpers ───────────────────────────────────────────────────────────────

    def _append_rule_entry(
        self,
        lines: List[str],
        rule_id: str,
        fact_name: str,
        trace: ReasoningTrace,
        indent: str = "    ",
    ) -> None:
        entries = trace.get_entries_for_rule(rule_id)
        if not entries:
            return
        entry = next(
            (e for e in reversed(entries) if fact_name in e.derived_facts),
            entries[-1],
        )
        if entry.matched_facts:
            conditions_str = ", ".join(
                f"{k}={v!r}" for k, v in entry.matched_facts.items()
            )
            lines.append(f"{indent}Conditions: {conditions_str}")
        lines.append(f"{indent}Derived:    {fact_name} = {entry.derived_facts.get(fact_name)!r}")

    def _find_rule(self, rule_id: str) -> Optional[Rule]:
        return next((r for r in self._rules if r.id == rule_id), None)
