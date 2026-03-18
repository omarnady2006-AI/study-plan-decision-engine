"""
explanation/graph_explainer.py
--------------------------------
GraphExplainer — graph-level, structured explanation engine.

Upgrade: ADVANCED EXPLANATION ENGINE (#4) + DEPENDENCY GRAPH (#3)
-------------------------------------------------------------------
The existing ``Explainer`` produces text-only, trace-linear output.
``GraphExplainer`` consumes the ``DependencyGraph`` built by the engine
during forward chaining and produces:

  1. ``how(fact_name)``
     Full proof-tree as a nested dict: how was this fact derived, step
     by step, from root user inputs to conclusion.  Structured for JSON /
     UI rendering.

  2. ``why(fact_name)``
     Flat, readable WHY-chain formatted as a list of reasoning steps,
     each annotated with rule ID, conditions checked, and derived value.

  3. ``why_not(fact_name, expected_value)``
     Structured failure analysis: which rules COULD have produced
     fact_name, which conditions passed, which failed, and what the
     actual values were.  Returns a dict with per-rule breakdowns.

  4. ``impact(fact_name)``
     Forward impact analysis: if fact_name changes, which downstream
     facts and rules would be affected?  Uses the DependencyGraph's
     descendant traversal.

  5. ``full_summary(graph, memory)``
     High-level structured summary of the entire inference run:
     input facts, derived facts, rules fired, cycles, graph stats.

All methods return **structured dicts** (not just strings), making output
suitable for:
  - JSON API responses
  - UI rendering / visualisation
  - Automated testing of reasoning correctness
  - Audit trails

Text formatters (``format_why``, ``format_how``) convert structured output
to human-readable strings for CLI / log use.
"""

from __future__ import annotations

import textwrap
from typing import Any, Dict, List, Optional

from ..core.dependency_graph import DependencyGraph
from ..core.working_memory import WorkingMemory
from ..core.rule_engine import RuleEngine
from ..models.rule import Rule


class GraphExplainer:
    """
    Graph-based explanation engine.

    Parameters
    ----------
    rules       : All rules in the knowledge base (for WHY-NOT analysis).
    rule_engine : Used to re-evaluate conditions for WHY-NOT.
    """

    def __init__(
        self,
        rules:       List[Rule],
        rule_engine: RuleEngine,
    ) -> None:
        self._rules:       List[Rule]  = rules
        self._rule_engine: RuleEngine  = rule_engine
        self._rule_map:    Dict[str, Rule] = {r.id: r for r in rules}

    # ═══════════════════════════════════════════════════════════════════════════
    # HOW — full proof tree (structured)
    # ═══════════════════════════════════════════════════════════════════════════

    def how(
        self,
        fact_name: str,
        graph:     DependencyGraph,
    ) -> dict:
        """
        Return the full causal proof-tree for *fact_name* as a nested dict.

        The tree is rooted at *fact_name* and expands upward to user inputs.

        Returns
        -------
        dict with schema::

            {
              "fact":   "stress_level",
              "value":  "high",
              "source": "inferred",
              "produced_by": {
                "rule_id":          "stress_level_high",
                "rule_description": "...",
                "cycle":            2,
                "inputs": [
                  {
                    "fact":      "urgency",
                    "value":     4,
                    "source":    "inferred",
                    "produced_by": { ... }   # recursive
                  }
                ]
              }
            }

        If the fact is a user input, ``produced_by`` is absent.
        If the fact is not in the graph, ``found: false`` is set.
        """
        node = graph.get_node(fact_name)
        if node is None:
            return {
                "fact":  fact_name,
                "found": False,
                "note":  f"Fact '{fact_name}' not found in the dependency graph.",
            }

        result = graph.explain_why_structured(fact_name)
        result["found"] = True
        return result

    # ═══════════════════════════════════════════════════════════════════════════
    # WHY — reasoning chain as ordered steps (structured)
    # ═══════════════════════════════════════════════════════════════════════════

    def why(
        self,
        fact_name: str,
        graph:     DependencyGraph,
        memory:    WorkingMemory,
    ) -> dict:
        """
        Return a structured WHY explanation: ordered list of reasoning steps
        from the goal fact back to user inputs.

        Returns
        -------
        dict::

            {
              "fact":   "stress_level",
              "value":  "high",
              "found":  true,
              "source": "inferred",
              "steps": [
                {
                  "step":             1,
                  "fact_name":        "stress_level",
                  "fact_value":       "high",
                  "derived_by_rule":  "stress_level_high",
                  "rule_description": "...",
                  "conditions":       [{"fact": "urgency", "op": "gte", "value": 4,
                                        "actual": 4, "passed": true}]
                },
                {
                  "step":             2,
                  "fact_name":        "urgency",
                  "fact_value":       4,
                  "derived_by_rule":  "urgency_high",
                  ...
                }
              ],
              "root_inputs": [
                {"fact": "days_until_exam", "value": 8}
              ]
            }
        """
        fact_obj = memory.get_fact(fact_name)

        result: dict = {
            "fact":   fact_name,
            "value":  memory.get_value(fact_name),
            "found":  fact_obj is not None,
            "source": fact_obj.source if fact_obj else "unknown",
            "steps":  [],
            "root_inputs": [],
        }

        if not fact_obj:
            result["note"] = f"Fact '{fact_name}' is not in working memory."
            return result

        if fact_obj.source == "user":
            result["note"] = "User-supplied fact — no inference chain."
            result["root_inputs"].append({"fact": fact_name, "value": fact_obj.value})
            return result

        # Walk the dependency graph upward, collecting steps
        steps:  List[dict] = []
        inputs: List[str]  = []
        self._collect_why_steps(fact_name, graph, memory, steps, set(), inputs)

        result["steps"]       = steps
        result["root_inputs"] = [
            {"fact": f, "value": memory.get_value(f)}
            for f in inputs
            if memory.has_fact(f)
        ]
        return result

    def _collect_why_steps(
        self,
        fact_name: str,
        graph:     DependencyGraph,
        memory:    WorkingMemory,
        steps:     List[dict],
        visited:   set,
        root_inputs: List[str],
    ) -> None:
        """DFS: collect reasoning steps from fact_name upward to roots."""
        if fact_name in visited:
            return
        visited.add(fact_name)

        node = graph.get_node(fact_name)
        if not node or node.source == "user":
            if fact_name not in root_inputs:
                root_inputs.append(fact_name)
            return

        # Find the edge (rule) that produced this fact
        upstream_rule_id = graph._upstream.get(fact_name)
        if not upstream_rule_id:
            if fact_name not in root_inputs:
                root_inputs.append(fact_name)
            return

        edge = graph._rule_edge_map.get(upstream_rule_id)
        rule = self._rule_map.get(upstream_rule_id)

        # Build condition details
        conditions: List[dict] = []
        if rule:
            for cond in rule.conditions:
                actual = memory.get_value(cond.fact, "<absent>")
                passed = self._rule_engine.evaluate_condition(cond, memory)
                conditions.append({
                    "fact":   cond.fact,
                    "op":     cond.op,
                    "value":  cond.value,
                    "actual": actual,
                    "passed": passed,
                })

        step = {
            "step":             len(steps) + 1,
            "fact_name":        fact_name,
            "fact_value":       memory.get_value(fact_name),
            "derived_by_rule":  upstream_rule_id,
            "rule_description": (rule.description if rule
                                 else (edge.rule_description if edge else "")),
            "cycle":            edge.cycle if edge else None,
            "conditions":       conditions,
        }
        steps.append(step)

        # Recurse into inputs
        if edge:
            for input_fact in edge.input_facts:
                self._collect_why_steps(
                    input_fact, graph, memory, steps, visited, root_inputs
                )

    # ═══════════════════════════════════════════════════════════════════════════
    # WHY NOT — structured failure analysis
    # ═══════════════════════════════════════════════════════════════════════════

    def why_not(
        self,
        fact_name:      str,
        memory:         WorkingMemory,
        expected_value: Any = None,
    ) -> dict:
        """
        Structured analysis of why *fact_name* was not derived (or not set
        to *expected_value*).

        For each candidate rule, reports:
          - which conditions passed / failed
          - the actual fact values that were checked
          - whether the rule would have set the correct value

        Returns
        -------
        dict::

            {
              "fact":           "plan_type",
              "expected_value": "Intensive",
              "current_value":  "Regular",
              "in_memory":      true,
              "value_matches":  false,
              "candidates": [
                {
                  "rule_id":     "plan_type_intensive",
                  "description": "...",
                  "enabled":     true,
                  "fired":       false,
                  "would_set_to": "Intensive",
                  "all_passed":  false,
                  "conditions": [
                    {"fact": "hours_per_day", "op": "gte", "value": 5,
                     "actual": 4, "passed": false}
                  ],
                  "failure_reason": "1 condition(s) failed."
                }
              ]
            }
        """
        current_value = memory.get_value(fact_name)
        in_memory     = memory.has_fact(fact_name)
        value_matches = (
            in_memory and (
                expected_value is None or current_value == expected_value
            )
        )

        # Find candidate rules
        candidates = [
            r for r in self._rules
            if any(
                a.type in ("set_fact", "set_fact_if_unset") and a.fact == fact_name
                for a in r.actions
            )
        ]

        candidate_details: List[dict] = []
        for rule in candidates:
            # What value would this rule set?
            target_action = next(
                (a for a in rule.actions
                 if a.type in ("set_fact", "set_fact_if_unset")
                 and a.fact == fact_name),
                None,
            )
            would_set_to = target_action.value if target_action else None

            if not rule.enabled:
                candidate_details.append({
                    "rule_id":     rule.id,
                    "description": rule.description,
                    "enabled":     False,
                    "fired":       False,
                    "would_set_to": would_set_to,
                    "all_passed":  False,
                    "conditions":  [],
                    "failure_reason": "Rule is DISABLED.",
                })
                continue

            # Evaluate each condition
            condition_results: List[dict] = []
            failed_count = 0
            for cond in rule.conditions:
                actual = memory.get_value(cond.fact, "<absent>")
                passed = self._rule_engine.evaluate_condition(cond, memory)
                if not passed:
                    failed_count += 1
                condition_results.append({
                    "fact":   cond.fact,
                    "op":     cond.op,
                    "value":  cond.value,
                    "actual": actual,
                    "passed": passed,
                })

            all_passed = failed_count == 0

            # Determine failure reason
            if all_passed:
                if expected_value is not None and would_set_to != expected_value:
                    failure_reason = (
                        f"All conditions pass, but rule sets "
                        f"'{fact_name}' = {would_set_to!r}, "
                        f"not {expected_value!r}."
                    )
                else:
                    failure_reason = "All conditions pass — rule WOULD fire."
            else:
                failure_reason = f"{failed_count} condition(s) failed."

            candidate_details.append({
                "rule_id":        rule.id,
                "description":    rule.description,
                "priority":       rule.priority,
                "enabled":        True,
                "fired":          all_passed and (
                    expected_value is None or would_set_to == expected_value
                ),
                "would_set_to":   would_set_to,
                "all_passed":     all_passed,
                "conditions":     condition_results,
                "failure_reason": failure_reason,
            })

        return {
            "fact":           fact_name,
            "expected_value": expected_value,
            "current_value":  current_value,
            "in_memory":      in_memory,
            "value_matches":  value_matches,
            "candidate_count": len(candidates),
            "candidates":     candidate_details,
        }

    # ═══════════════════════════════════════════════════════════════════════════
    # IMPACT — forward impact analysis
    # ═══════════════════════════════════════════════════════════════════════════

    def impact(
        self,
        fact_name: str,
        graph:     DependencyGraph,
        memory:    WorkingMemory,
    ) -> dict:
        """
        Forward impact analysis: if *fact_name* changes, which downstream
        facts and rules would be affected?

        Returns
        -------
        dict::

            {
              "fact":               "urgency",
              "value":              4,
              "downstream_facts":   ["stress_level", "confidence_score", ...],
              "downstream_rules":   ["stress_level_high", "confidence_medium", ...],
              "impact_depth":       2,    # longest downstream chain
              "high_impact":        true  # more than 3 downstream facts
            }
        """
        descendants  = graph.get_descendants(fact_name)
        unique_facts = list(dict.fromkeys(descendants))  # dedup, preserve order

        # Collect rules that used this fact or a descendant
        downstream_rules: List[str] = []
        seen_rules: set = set()
        for rule_id, edge in graph._rule_edge_map.items():
            if any(f in edge.input_facts for f in [fact_name] + unique_facts):
                if rule_id not in seen_rules:
                    downstream_rules.append(rule_id)
                    seen_rules.add(rule_id)

        # Approximate impact depth via BFS
        depth      = 0
        frontier   = {fact_name}
        visited    = set()
        while frontier:
            next_frontier: set = set()
            for f in frontier:
                if f in visited:
                    continue
                visited.add(f)
                for rule_id in graph._downstream.get(f, set()):
                    edge = graph._rule_edge_map.get(rule_id)
                    if edge:
                        next_frontier.update(edge.output_facts)
            if next_frontier - visited:
                depth += 1
            frontier = next_frontier - visited

        return {
            "fact":              fact_name,
            "value":             memory.get_value(fact_name),
            "downstream_facts":  unique_facts,
            "downstream_rules":  downstream_rules,
            "impact_depth":      depth,
            "high_impact":       len(unique_facts) > 3,
        }

    # ═══════════════════════════════════════════════════════════════════════════
    # FULL SUMMARY — structured inference run summary
    # ═══════════════════════════════════════════════════════════════════════════

    def full_summary(
        self,
        graph:  DependencyGraph,
        memory: WorkingMemory,
    ) -> dict:
        """
        Return a structured, high-level summary of the entire inference run.

        Combines graph statistics, fact inventory, and rule execution summary
        into a single dict suitable for JSON serialisation or API response.

        Returns
        -------
        dict::

            {
              "graph": {
                "node_count": 19, "edge_count": 12,
                "user_input_facts": [...], "derived_facts": [...],
                "cycles_detected": []
              },
              "inputs":  [{"fact": ..., "value": ..., "confidence": ...}],
              "derived": [{"fact": ..., "value": ..., "produced_by": ...}],
              "rules_fired": ["compute_total_hours", "urgency_high", ...],
              "key_conclusions": {
                "urgency": 4,
                "stress_level": "high",
                "plan_type": "Regular",
                ...
              }
            }
        """
        # Graph-level stats
        cycles_detected = graph.find_cycles()

        graph_stats = {
            "node_count":       graph.node_count(),
            "edge_count":       graph.edge_count(),
            "user_input_facts": graph.get_user_input_facts(),
            "derived_facts":    graph.get_derived_facts(),
            "cycles_detected":  cycles_detected,
            "is_acyclic":       len(cycles_detected) == 0,
        }

        # Input facts
        inputs = [
            {
                "fact":       f.name,
                "value":      f.value,
                "confidence": f.confidence,
            }
            for f in sorted(memory.get_user_facts().values(), key=lambda x: x.name)
        ]

        # Derived facts
        derived = []
        for f in sorted(memory.get_inferred_facts().values(), key=lambda x: x.name):
            node = graph.get_node(f.name)
            derived.append({
                "fact":        f.name,
                "value":       f.value,
                "confidence":  f.confidence,
                "produced_by": node.producing_rule if node else None,
            })

        # Rules fired in order (from graph edges)
        rules_fired = [
            e.rule_id for e in graph.get_all_edges()
        ]

        # Key conclusions (commonly interesting output facts)
        _interesting = {
            "urgency", "stress_level", "plan_type",
            "fatigue_risk", "confidence_score", "scaling_required",
            "recommendation_text",
        }
        key_conclusions = {
            name: memory.get_value(name)
            for name in sorted(_interesting)
            if memory.has_fact(name)
        }

        return {
            "graph":             graph_stats,
            "inputs":            inputs,
            "derived":           derived,
            "rules_fired":       rules_fired,
            "key_conclusions":   key_conclusions,
        }

    # ═══════════════════════════════════════════════════════════════════════════
    # TEXT FORMATTERS — convert structured output to human-readable strings
    # ═══════════════════════════════════════════════════════════════════════════

    @staticmethod
    def format_how(how_dict: dict, indent: int = 0) -> str:
        """Recursively format a ``how()`` result dict as a readable string."""
        pad = "  " * indent
        lines: List[str] = []

        fact    = how_dict.get("fact", "?")
        value   = how_dict.get("value")
        source  = how_dict.get("source", "?")
        prod    = how_dict.get("produced_by")

        if not how_dict.get("found", True):
            return f"{pad}⚠  Fact '{fact}' not found in dependency graph."

        lines.append(f"{pad}• {fact} = {value!r}  [{source}]")

        if prod:
            rule_id = prod.get("rule_id", "?")
            rule_desc = prod.get("rule_description", "")
            cycle = prod.get("cycle", "?")
            lines.append(f"{pad}  ← Rule '{rule_id}' (cycle {cycle})")
            if rule_desc:
                wrapped = textwrap.fill(rule_desc, width=60,
                                        initial_indent=f"{pad}    ",
                                        subsequent_indent=f"{pad}    ")
                lines.append(wrapped)
            for inp in prod.get("inputs", []):
                lines.append(GraphExplainer.format_how(inp, indent + 2))

        return "\n".join(lines)

    @staticmethod
    def format_why(why_dict: dict) -> str:
        """Format a ``why()`` result dict as a readable reasoning chain."""
        lines: List[str] = []
        fact  = why_dict.get("fact", "?")
        value = why_dict.get("value")

        lines.append(f"WHY is '{fact}' = {value!r}?")
        lines.append("─" * 60)

        if not why_dict.get("found"):
            lines.append(f"  ✗ '{fact}' is not in working memory.")
            return "\n".join(lines)

        note = why_dict.get("note")
        if note:
            lines.append(f"  {note}")

        for step in why_dict.get("steps", []):
            lines.append(
                f"  Step {step['step']}: '{step['fact_name']}' = {step['fact_value']!r}"
                f"  ← rule '{step['derived_by_rule']}'"
            )
            for cond in step.get("conditions", []):
                icon = "✓" if cond["passed"] else "✗"
                lines.append(
                    f"    {icon} {cond['fact']!r} {cond['op']} {cond['value']!r}"
                    f"  (actual: {cond['actual']!r})"
                )

        roots = why_dict.get("root_inputs", [])
        if roots:
            lines.append("")
            lines.append("  Root user inputs:")
            for r in roots:
                lines.append(f"    {r['fact']} = {r['value']!r}")

        return "\n".join(lines)

    @staticmethod
    def format_why_not(why_not_dict: dict) -> str:
        """Format a ``why_not()`` result dict as a readable failure analysis."""
        lines: List[str] = []
        fact     = why_not_dict.get("fact", "?")
        expected = why_not_dict.get("expected_value")
        current  = why_not_dict.get("current_value")

        header = (
            f"WHY NOT '{fact}' = {expected!r}?"
            if expected is not None
            else f"WHY NOT was '{fact}' derived?"
        )
        lines.append(header)
        lines.append("─" * 60)

        if why_not_dict.get("value_matches"):
            lines.append(f"  ✓ '{fact}' IS in memory with value {current!r}.")
            return "\n".join(lines)

        if why_not_dict.get("in_memory"):
            lines.append(f"  Note: '{fact}' = {current!r} (expected {expected!r}).")

        n = why_not_dict.get("candidate_count", 0)
        lines.append(f"  {n} candidate rule(s) found:")

        for cand in why_not_dict.get("candidates", []):
            lines.append("")
            lines.append(
                f"  Rule: '{cand['rule_id']}'  "
                f"(priority={cand.get('priority', '?')})"
            )
            lines.append(f"  Description: {cand['description']}")
            if not cand.get("enabled"):
                lines.append("    ⊘ DISABLED")
                continue
            for cond in cand.get("conditions", []):
                icon = "✓" if cond["passed"] else "✗"
                lines.append(
                    f"    {icon} {cond['fact']!r} {cond['op']} {cond['value']!r}"
                    f"  (actual: {cond['actual']!r})"
                )
            lines.append(f"    → {cand['failure_reason']}")

        return "\n".join(lines)
