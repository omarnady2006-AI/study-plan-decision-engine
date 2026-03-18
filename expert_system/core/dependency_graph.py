"""
core/dependency_graph.py
------------------------
DependencyGraph — structural causal map of an inference run.

Upgrade: DEPENDENCY GRAPH / REASONING GRAPH (#3)
--------------------------------------------------
The existing ReasoningTrace records WHAT happened (a flat, ordered log of
rule firings).  The DependencyGraph records WHY and HOW — the causal
structure connecting inputs to conclusions.

Graph model
-----------
  Nodes   = FactNode     (one per distinct fact; facts are vertices)
  Edges   = RuleEdge     (one per rule firing; rules are hyperedges)

  Direction: input_facts ──[rule]──► output_facts

  This is a directed hypergraph.  In terms of adjacency:
    _upstream[fact]   : rule_id that PRODUCED this fact (or None for user input)
    _downstream[fact] : set of rule_ids that CONSUME this fact

Capabilities
------------
  get_ancestors(fact)          → all facts that (transitively) caused *fact*
  get_descendants(fact)        → all facts that *fact* (transitively) enables
  get_proof_subgraph(fact)     → sub-graph that contributed to *fact*
  explain_why_structured(fact) → nested dict proof tree (structured WHY)
  find_cycles()                → cycle detection (DAG validation)
  to_dict()                    → full serialisable representation

Integration
-----------
The InferenceEngine builds a DependencyGraph during forward_chain() and
stores it as ``engine.dependency_graph``.  The GraphExplainer uses it
to produce structured, graph-level explanations.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set


# ── FactNode ──────────────────────────────────────────────────────────────────

@dataclass
class FactNode:
    """A fact vertex in the dependency graph."""

    name:           str
    value:          Any
    source:         str               # 'user', 'inferred', 'default', 'system'
    producing_rule: Optional[str]     # rule_id that last derived this fact
    confidence:     float = 1.0

    def to_dict(self) -> dict:
        return {
            "name":           self.name,
            "value":          self.value,
            "source":         self.source,
            "producing_rule": self.producing_rule,
            "confidence":     self.confidence,
        }

    def __repr__(self) -> str:
        tag = f"←{self.producing_rule}" if self.producing_rule else f"[{self.source}]"
        return f"FactNode({self.name}={self.value!r} {tag})"


# ── RuleEdge ──────────────────────────────────────────────────────────────────

@dataclass
class RuleEdge:
    """
    A rule-application hyperedge.

    Connects N input fact nodes through one rule to M output fact nodes.
    Records cycle and step for temporal ordering.
    """

    rule_id:          str
    rule_description: str
    input_facts:      List[str]    # condition facts (LHS)
    output_facts:     List[str]    # derived facts   (RHS)
    cycle:            int
    step:             int

    def to_dict(self) -> dict:
        return {
            "rule_id":          self.rule_id,
            "rule_description": self.rule_description,
            "input_facts":      self.input_facts,
            "output_facts":     self.output_facts,
            "cycle":            self.cycle,
            "step":             self.step,
        }

    def __repr__(self) -> str:
        return (
            f"RuleEdge({self.input_facts!r} "
            f"──[{self.rule_id}]──► {self.output_facts!r})"
        )


# ── DependencyGraph ───────────────────────────────────────────────────────────

class DependencyGraph:
    """
    Directed hypergraph of fact causality for one inference session.

    Nodes  = FactNode   (one per distinct fact name in working memory)
    Edges  = RuleEdge   (one per rule firing; a rule is a hyperedge
                         connecting multiple inputs to multiple outputs)

    Adjacency
    ---------
    _upstream[fact]    : rule_id of the rule that LAST produced this fact
                         (None ⇒ user-supplied input)
    _downstream[fact]  : set of rule_ids that USE this fact as a condition
    _rule_edge_map[id] : RuleEdge for the most recent firing of rule `id`
    """

    def __init__(self) -> None:
        self._nodes:         Dict[str, FactNode]  = {}
        self._edges:         List[RuleEdge]        = []
        self._downstream:    Dict[str, Set[str]]   = {}   # fact → {rule_id…}
        self._upstream:      Dict[str, Optional[str]] = {} # fact → rule_id | None
        self._rule_edge_map: Dict[str, RuleEdge]   = {}   # rule_id → latest edge

    # ── population ────────────────────────────────────────────────────────────

    def add_fact_node(
        self,
        name:           str,
        value:          Any,
        source:         str,
        producing_rule: Optional[str] = None,
        confidence:     float = 1.0,
    ) -> FactNode:
        """Insert or update a fact node."""
        node = FactNode(
            name=name,
            value=value,
            source=source,
            producing_rule=producing_rule,
            confidence=confidence,
        )
        self._nodes[name] = node

        if producing_rule:
            self._upstream[name] = producing_rule
        elif name not in self._upstream:
            self._upstream[name] = None   # user input — no upstream rule

        return node

    def record_rule_firing(
        self,
        rule_id:          str,
        rule_description: str,
        input_facts:      List[str],
        output_facts:     List[str],
        cycle:            int,
        step:             int,
    ) -> RuleEdge:
        """
        Record a rule firing as a hyperedge.

        Updates both the edge list and the adjacency structures.
        If the same rule fires multiple times (different cycles), a new
        edge is appended and the ``_rule_edge_map`` entry is replaced
        (preserving the latest).
        """
        edge = RuleEdge(
            rule_id=rule_id,
            rule_description=rule_description,
            input_facts=list(input_facts),
            output_facts=list(output_facts),
            cycle=cycle,
            step=step,
        )
        self._edges.append(edge)
        self._rule_edge_map[rule_id] = edge  # latest firing wins

        # Update adjacency maps
        for fact in input_facts:
            self._downstream.setdefault(fact, set()).add(rule_id)

        for fact in output_facts:
            self._upstream[fact] = rule_id   # this rule produced it

        return edge

    # ── graph traversal ───────────────────────────────────────────────────────

    def get_ancestors(
        self,
        fact_name: str,
        _visited:  Optional[Set[str]] = None,
    ) -> List[str]:
        """
        Return all fact names that (transitively) contributed to *fact_name*.

        Performs DFS upward through the _upstream chain.
        Cycle-safe via _visited guard.
        """
        if _visited is None:
            _visited = set()
        if fact_name in _visited:
            return []
        _visited.add(fact_name)

        producer_rule = self._upstream.get(fact_name)
        if not producer_rule:
            return []  # user-supplied: no further ancestors

        edge = self._rule_edge_map.get(producer_rule)
        if not edge:
            return []

        ancestors: List[str] = []
        for input_fact in edge.input_facts:
            if input_fact not in _visited:
                ancestors.append(input_fact)
                ancestors.extend(self.get_ancestors(input_fact, _visited))
        return ancestors

    def get_descendants(
        self,
        fact_name: str,
        _visited:  Optional[Set[str]] = None,
    ) -> List[str]:
        """
        Return all fact names that depend (transitively) on *fact_name*.

        Performs DFS downward through the _downstream chain.
        Cycle-safe via _visited guard.
        """
        if _visited is None:
            _visited = set()
        if fact_name in _visited:
            return []
        _visited.add(fact_name)

        descendants: List[str] = []
        for rule_id in self._downstream.get(fact_name, set()):
            edge = self._rule_edge_map.get(rule_id)
            if edge:
                for out_fact in edge.output_facts:
                    if out_fact not in _visited:
                        descendants.append(out_fact)
                        descendants.extend(self.get_descendants(out_fact, _visited))
        return descendants

    def get_proof_subgraph(self, fact_name: str) -> "DependencyGraph":
        """
        Extract the sub-graph that contributed to deriving *fact_name*.

        Returns a new DependencyGraph containing only the relevant
        nodes and edges — the minimal causal explanation for this fact.
        Useful as the structured "HOW" answer.
        """
        subgraph = DependencyGraph()
        self._collect_subgraph(fact_name, subgraph, set())
        return subgraph

    def _collect_subgraph(
        self,
        fact_name: str,
        subgraph:  "DependencyGraph",
        visited:   Set[str],
    ) -> None:
        if fact_name in visited:
            return
        visited.add(fact_name)

        node = self._nodes.get(fact_name)
        if node:
            subgraph.add_fact_node(
                node.name, node.value, node.source,
                node.producing_rule, node.confidence,
            )

        producer_rule = self._upstream.get(fact_name)
        if not producer_rule:
            return  # user input: leaf node

        edge = self._rule_edge_map.get(producer_rule)
        if not edge:
            return

        subgraph.record_rule_firing(
            edge.rule_id, edge.rule_description,
            edge.input_facts, edge.output_facts,
            edge.cycle, edge.step,
        )

        for input_fact in edge.input_facts:
            self._collect_subgraph(input_fact, subgraph, visited)

    # ── cycle detection ───────────────────────────────────────────────────────

    def find_cycles(self) -> List[List[str]]:
        """
        Detect cycles in the fact dependency graph using DFS colouring.

        A well-formed rule set should produce a DAG (no cycles).
        Non-trivial cycles (length ≥ 2) indicate mutually-dependent rules
        that can loop.

        Self-loops (a rule that reads and writes the SAME fact, e.g. a
        transformation/scaling rule) are intentionally excluded — they are
        a valid and common pattern resolved naturally by fixpoint detection.

        Returns
        -------
        List[List[str]]
            Each element is a list of fact names forming one cycle (length ≥ 2).
            An empty list means the graph is acyclic.
        """
        WHITE, GRAY, BLACK = 0, 1, 2
        color: Dict[str, int] = {n: WHITE for n in self._nodes}
        path:  List[str] = []
        cycles: List[List[str]] = []

        def dfs(node: str) -> None:
            color[node] = GRAY
            path.append(node)

            for rule_id in self._downstream.get(node, set()):
                edge = self._rule_edge_map.get(rule_id)
                if not edge:
                    continue
                for out_fact in edge.output_facts:
                    # Skip self-loops: same rule reads and writes the same fact.
                    # These are transformation patterns, not reasoning cycles.
                    if out_fact == node and out_fact in edge.input_facts:
                        continue
                    if out_fact not in color:
                        color[out_fact] = WHITE
                    if color[out_fact] == GRAY:
                        cycle_start = path.index(out_fact)
                        candidate = path[cycle_start:] + [out_fact]
                        # Only report non-trivial cycles (2+ distinct facts)
                        if len(set(candidate)) >= 2:
                            cycles.append(candidate)
                    elif color[out_fact] == WHITE:
                        dfs(out_fact)

            path.pop()
            color[node] = BLACK

        for node in list(self._nodes):
            if color.get(node, WHITE) == WHITE:
                dfs(node)

        return cycles

    # ── structured explanation ─────────────────────────────────────────────────

    def explain_why_structured(self, fact_name: str) -> dict:
        """
        Build a structured (nested dict) explanation of how *fact_name*
        was derived.

        Returns a proof-tree dict suitable for JSON serialisation.

        Format::

            {
              "fact": "stress_level",
              "value": "high",
              "source": "inferred",
              "produced_by": {
                "rule_id": "stress_level_high",
                "rule_description": "...",
                "cycle": 2,
                "inputs": [
                  {
                    "fact": "urgency",
                    "value": 4,
                    "source": "inferred",
                    "produced_by": {
                      "rule_id": "urgency_high",
                      "inputs": [
                        {"fact": "days_until_exam", "value": 8, "source": "user"}
                      ]
                    }
                  }
                ]
              }
            }
        """
        return self._build_why_dict(fact_name, set())

    def _build_why_dict(self, fact_name: str, visited: Set[str]) -> dict:
        """Recursive helper for explain_why_structured."""
        if fact_name in visited:
            return {
                "fact":            fact_name,
                "cycle_reference": True,  # cycle detected — stop recursion
            }
        visited = visited | {fact_name}

        node = self._nodes.get(fact_name)
        result: dict = {
            "fact":   fact_name,
            "value":  node.value if node else None,
            "source": node.source if node else "unknown",
        }

        producer_rule = self._upstream.get(fact_name)
        if not producer_rule:
            return result  # user-supplied leaf

        edge = self._rule_edge_map.get(producer_rule)
        if not edge:
            result["produced_by"] = {"rule_id": producer_rule, "inputs": []}
            return result

        inputs = [self._build_why_dict(f, visited) for f in edge.input_facts]
        result["produced_by"] = {
            "rule_id":          edge.rule_id,
            "rule_description": edge.rule_description,
            "cycle":            edge.cycle,
            "inputs":           inputs,
        }
        return result

    # ── queries ───────────────────────────────────────────────────────────────

    def get_node(self, fact_name: str) -> Optional[FactNode]:
        return self._nodes.get(fact_name)

    def get_all_nodes(self) -> Dict[str, FactNode]:
        return dict(self._nodes)

    def get_all_edges(self) -> List[RuleEdge]:
        return list(self._edges)

    def get_user_input_facts(self) -> List[str]:
        """Return names of facts with no upstream rule (user inputs)."""
        return [
            name
            for name, rule_id in self._upstream.items()
            if rule_id is None
        ]

    def get_derived_facts(self) -> List[str]:
        """Return names of facts that were derived by rules."""
        return [
            name
            for name, rule_id in self._upstream.items()
            if rule_id is not None
        ]

    # ── serialisation ─────────────────────────────────────────────────────────

    def to_dict(self) -> dict:
        return {
            "node_count": len(self._nodes),
            "edge_count": len(self._edges),
            "nodes": {name: node.to_dict() for name, node in self._nodes.items()},
            "edges": [edge.to_dict() for edge in self._edges],
            "upstream":   {k: v for k, v in self._upstream.items()},
        }

    def node_count(self) -> int:
        return len(self._nodes)

    def edge_count(self) -> int:
        return len(self._edges)

    def __repr__(self) -> str:
        return (
            f"DependencyGraph("
            f"nodes={len(self._nodes)}, "
            f"edges={len(self._edges)})"
        )
