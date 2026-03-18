"""
core/inference_engine.py
------------------------
InferenceEngine — orchestrates forward and backward chaining.

Upgrades applied
----------------
#1  TRUE BACKWARD CHAINING ENGINE
    - Memoization: proved/failed goals cached per BC session to avoid
      re-proving goals already resolved in the current proof tree.
    - RuleIndex integration: candidate rules found via O(1) index lookup
      instead of O(rules) linear scan.
    - Improved subgoal decomposition with explicit proved/failed tracking.

#2  RULE INDEXING
    - RuleIndex built at construction and maintained on add/remove/toggle.
    - Forward chain uses index to derive candidate rules from changed facts
      rather than scanning all rules every cycle.

#3  DEPENDENCY GRAPH
    - DependencyGraph built during forward_chain(); accessible via
      ``engine.dependency_graph``.

#7  LOOP DETECTION & STABILITY
    - Activation fingerprinting: each (rule_id, frozenset(matched_facts))
      pair is tracked across cycles.  Duplicate activations increment the
      loop counter and are skipped.

#8  PERFORMANCE METRICS
    - MetricsCollector wired throughout; ``engine.get_metrics()`` returns
      the last run's InferenceMetrics snapshot.

All original public API is preserved:
  forward_chain()             → ReasoningTrace
  backward_chain(goal, commit) → (bool, ReasoningTrace)
  add_rule / remove_rule / enable_rule / disable_rule
  rules (property), memory (property)
"""

from __future__ import annotations

import copy
import logging
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple, TYPE_CHECKING

from ..models.rule import Rule, RuleCondition
from .working_memory import WorkingMemory
from .rule_engine import RuleEngine
from .agenda import Agenda
from .conflict_resolution import (
    ConflictResolutionStrategy,
    create_default_strategy,
)
from .rule_index import RuleIndex
from .dependency_graph import DependencyGraph
from .metrics import MetricsCollector, InferenceMetrics
from ..explanation.trace import ReasoningTrace
from .tms     import TruthMaintenanceSystem
from .rete    import ReteNetwork
from .audit   import AuditLog
from .scoring import ScoringStrategy
from .analyzer import KnowledgeBaseAnalyzer, AnalysisReport
from .normalizer import RuleNormalizer
from .uncertainty import UncertaintyPropagator, ConfidenceStrategy

log = logging.getLogger(__name__)

_MAX_CYCLES   = 30
_MAX_BC_DEPTH = 20


class InferenceEngine:
    """
    The brain of the expert system.

    Owns references to working memory, rule set, rule engine, agenda, rule
    index, dependency graph builder, and metrics collector.

    Usage::

        engine = InferenceEngine(
            rules=loaded_rules,
            memory=working_memory,
            rule_engine=rule_engine,
        )
        trace        = engine.forward_chain()
        graph        = engine.dependency_graph        # built during FC
        metrics      = engine.get_metrics()           # last run stats
        proved, bc_t = engine.backward_chain("stress_level")
    """

    def __init__(
        self,
        rules: List[Rule],
        memory: WorkingMemory,
        rule_engine: RuleEngine,
        strategy: Optional[ConflictResolutionStrategy] = None,
    ) -> None:
        self._rules = list(rules)
        self._memory = memory
        self._rule_engine = rule_engine

        rule_ids = [r.id for r in self._rules]
        _strategy = strategy or create_default_strategy(rule_ids)
        self._agenda = Agenda(strategy=_strategy)

        # ── new subsystems ────────────────────────────────────────────────
        # Upgrade #2: Rule index for efficient triggered-rule lookup
        self._rule_index: RuleIndex = RuleIndex(self._rules)

        # Upgrade #3: Dependency graph (populated during forward_chain)
        self._dependency_graph: DependencyGraph = DependencyGraph()

        # Upgrade #8: Performance metrics
        self._metrics: MetricsCollector = MetricsCollector()

        # ── Formal upgrades ───────────────────────────────────────────────
        # #1  Truth Maintenance System
        self._tms: TruthMaintenanceSystem = TruthMaintenanceSystem()
        # #3  Rete-like matching network
        self._rete: ReteNetwork = ReteNetwork()
        self._rete.build(self._rules)
        # #4  Uncertainty propagation
        self._propagator: UncertaintyPropagator = UncertaintyPropagator()
        # #12 Audit log
        self._audit: AuditLog = AuditLog()
        # #9  Confluence: deterministic ordering via ScoringStrategy
        self._scoring: ScoringStrategy = ScoringStrategy(
            rule_ids=[r.id for r in self._rules]
        )

    # ═══════════════════════════════════════════════════════════════════════════
    # FORWARD CHAINING
    # ═══════════════════════════════════════════════════════════════════════════

    def forward_chain(self) -> ReasoningTrace:
        """
        Run forward-chaining inference to fixpoint.

        Upgrades applied
        ----------------
        #2 Rule indexing:  only rules triggered by changed facts are matched.
        #3 Dependency graph: built incrementally as rules fire.
        #6 Partial matching: condition cache reset each cycle.
        #7 Loop detection: duplicate activations are detected and skipped.
        #8 Metrics: all counters tracked throughout.

        Returns
        -------
        ReasoningTrace
            Complete record of every rule firing and cycle summary.
        """
        trace  = ReasoningTrace()
        graph  = DependencyGraph()
        self._metrics.start_run()

        # Seed the graph with all current user-supplied facts
        for name, fact in self._memory.get_all_facts().items():
            graph.add_fact_node(
                name, fact.value, fact.source,
                producing_rule=None,
                confidence=fact.confidence,
            )

        # #1 TMS: reset for this run; #12 Audit: record session start
        self._tms.clear()
        self._propagator.reset_stats()
        initial_snapshot = {n: str(f.value) for n, f in self._memory.get_all_facts().items()}
        self._audit = AuditLog()   # fresh log per forward_chain() call
        self._audit.record_session_start(initial_snapshot)
        # #3 Rete: invalidate all on cycle 1
        self._rete.invalidate_all()

        # Upgrade #7: track (rule_id, matched_fact_fingerprint) pairs to
        # detect loops (same rule firing against the same data repeatedly).
        _activation_fingerprints: Set[Tuple[str, FrozenSet]] = set()

        # Cycle 1: always full scan — absent-fact rules (is_none conditions) are
        # not indexed and would be silently skipped if only changed-fact lookup
        # were used.  Cycle 2+: use the RuleIndex for efficiency.
        _first_cycle: bool = True
        changed_facts: FrozenSet[str] = frozenset()

        for cycle in range(1, _MAX_CYCLES + 1):
            self._metrics.inc_cycle()
            snapshot_before = self._memory.snapshot()

            self._agenda.clear()
            self._agenda.new_cycle()

            # ── Upgrade #6: reset condition cache each cycle ───────────────
            self._rule_engine.clear_condition_cache()
            # #3 Rete: notify changed facts, invalidate stale nodes
            if not _first_cycle:
                self._rete.notify_changes(changed_facts)
            # #12 Audit: record cycle
            self._audit.record_cycle(cycle, 0)

            # ── Upgrade #2: indexed candidate selection ───────────────────
            if _first_cycle:
                # Full scan on cycle 1: catches is_none rules on absent facts
                candidate_rules = [r for r in self._rules if r.enabled]
                _first_cycle = False
            else:
                candidate_rules = self._rule_index.get_triggered_by(changed_facts)
                # Safety fallback: handles index drift after runtime rule changes
                if not candidate_rules and self._memory.snapshot():
                    candidate_rules = [r for r in self._rules if r.enabled]

            self._metrics.inc_rules_evaluated(len(candidate_rules))

            # ── match phase ────────────────────────────────────────────────
            for rule in candidate_rules:
                matched_facts = self._rule_engine.match(
                    rule, self._memory,
                    metrics_collector=self._metrics,
                )
                if matched_facts is not None:
                    # Upgrade #7: loop detection via activation fingerprint
                    fingerprint = (
                        rule.id,
                        frozenset(
                            (k, str(v)) for k, v in matched_facts.items()
                        ),
                    )
                    if fingerprint in _activation_fingerprints:
                        self._metrics.inc_loop_detection()
                        log.debug(
                            "Loop guard: skipping duplicate activation %r.", rule.id
                        )
                        continue
                    _activation_fingerprints.add(fingerprint)
                    self._agenda.add(rule, matched_facts)

            if self._agenda.is_empty():
                trace.add_cycle_summary(
                    cycle, [], "No rules matched — fixpoint."
                )
                self._metrics.inc_fixpoint()
                log.debug("Forward chain: fixpoint at cycle %d (no matches).", cycle)
                break

            # ── fire phase ─────────────────────────────────────────────────
            fired_ids: List[str] = []
            newly_derived_facts: Set[str] = set()

            while not self._agenda.is_empty():
                activation = self._agenda.next()
                rule        = activation.rule

                # #4 Uncertainty: pass matched_facts for confidence propagation
                derived = self._rule_engine.execute(
                    rule, self._memory,
                    matched_facts=activation.matched_facts,
                    propagator=self._propagator,
                )

                self._metrics.inc_rules_fired()

                trace.record_firing(
                    rule_id=rule.id,
                    rule_description=rule.description,
                    cycle=cycle,
                    matched_facts=activation.matched_facts,
                    derived_facts=derived,
                )
                fired_ids.append(rule.id)

                # Upgrade #3: update dependency graph
                for out_fact_name, out_val in derived.items():
                    out_fact = self._memory.get_fact(out_fact_name)
                    graph.add_fact_node(
                        out_fact_name,
                        out_val,
                        "inferred",
                        producing_rule=rule.id,
                        confidence=out_fact.confidence if out_fact else 1.0,
                    )
                    newly_derived_facts.add(out_fact_name)

                graph.record_rule_firing(
                    rule_id=rule.id,
                    rule_description=rule.description,
                    input_facts=list(activation.matched_facts.keys()),
                    output_facts=list(derived.keys()),
                    cycle=cycle,
                    step=trace.total_steps(),
                )

                # #1 TMS: record justification for each derived fact
                antecedents = list(activation.matched_facts.keys())
                for out_fact_name in derived:
                    self._tms.add_justification(
                        consequent=out_fact_name,
                        rule_id=rule.id,
                        antecedents=antecedents,
                        derived_value=derived[out_fact_name],
                    )

                # #12 Audit: record rule firing
                self._audit.record_rule_fired(
                    rule_id=rule.id, cycle=cycle,
                    matched_facts=activation.matched_facts,
                    derived_facts=derived,
                )

                log.debug("Fired: %s → derived: %s", rule.id, list(derived))

            # ── fixpoint check ─────────────────────────────────────────────
            snapshot_after = self._memory.snapshot()

            if snapshot_before == snapshot_after:
                trace.add_cycle_summary(
                    cycle, fired_ids, "State unchanged — fixpoint."
                )
                self._metrics.inc_fixpoint()
                log.debug(
                    "Forward chain: fixpoint at cycle %d (state unchanged).", cycle
                )
                break

            trace.add_cycle_summary(
                cycle, fired_ids,
                f"Cycle {cycle}: {len(fired_ids)} rule(s) fired.",
            )

            # ── Upgrade #2: next cycle only re-evaluates affected rules ───
            changed_facts = frozenset(newly_derived_facts)
            # Also include facts retracted this cycle
            retracted = frozenset(snapshot_before) - frozenset(snapshot_after)
            changed_facts = changed_facts | retracted

            if cycle == _MAX_CYCLES:
                trace.add_cycle_summary(
                    cycle, fired_ids, "Max cycles reached — stopping."
                )
                log.warning("Forward chain hit max_cycles=%d.", _MAX_CYCLES)

        self._dependency_graph = graph
        self._metrics.end_run()
        m = self._metrics.current
        self._audit.record_session_end(m.cycles, m.rules_fired)
        return trace

    # ═══════════════════════════════════════════════════════════════════════════
    # BACKWARD CHAINING
    # ═══════════════════════════════════════════════════════════════════════════

    def backward_chain(
        self,
        goal_fact: str,
        commit: bool = False,
    ) -> Tuple[bool, ReasoningTrace]:
        """
        Attempt to prove *goal_fact* using backward (goal-driven) chaining.

        Upgrades applied
        ----------------
        #1 True backward chaining:
           - Memoization via proved_goals / failed_goals sets for the session.
           - RuleIndex: candidate rules found in O(1) via index.
           - Subgoal decomposition: each unproven condition triggers recursive
             prove(), not just a membership check.

        #8 Metrics: bc_calls, bc_cache_hits, bc_rules_tried tracked.

        Parameters
        ----------
        goal_fact : str
            The fact name to prove.
        commit : bool
            If True, derived facts are written back to the engine's memory.

        Returns
        -------
        (success, trace)
        """
        self._metrics.start_run()
        self._metrics.inc_bc_call()

        if commit:
            working_mem = self._memory
        else:
            working_mem = copy.deepcopy(self._memory)

        trace = ReasoningTrace()

        # Upgrade #1: session-scoped memoization
        proved_goals: Set[str] = set()
        failed_goals:  Set[str] = set()
        in_progress:   Set[str] = set()   # cycle guard

        success = self._bc_prove(
            goal_fact=goal_fact,
            memory=working_mem,
            trace=trace,
            proved_goals=proved_goals,
            failed_goals=failed_goals,
            in_progress=in_progress,
            depth=0,
            cycle=1,
        )

        if commit and success:
            for name, fact in working_mem.get_inferred_facts().items():
                self._memory.assert_fact(
                    name, fact.value, fact.confidence, "inferred"
                )

        self._metrics.end_run()
        return success, trace

    def _bc_prove(
        self,
        goal_fact:    str,
        memory:       WorkingMemory,
        trace:        ReasoningTrace,
        proved_goals: Set[str],
        failed_goals:  Set[str],
        in_progress:   Set[str],
        depth:         int,
        cycle:         int,
    ) -> bool:
        """
        Recursive backward-chaining proof procedure.

        Upgrade #1: TRUE BACKWARD CHAINING ENGINE
        -----------------------------------------
        Improvements over the original:
          1. Separate proved_goals / failed_goals / in_progress sets replace
             the single 'visited' set.  proved_goals provides memoization;
             failed_goals provides negative memoization; in_progress catches
             cycles without marking things as permanently failed.
          2. RuleIndex.get_rules_producing() used for candidate lookup —
             includes handler-based rules the original missed entirely.
          3. Metrics instrumentation throughout.
        """
        self._metrics.inc_bc_call()

        if depth > _MAX_BC_DEPTH:
            self._metrics.inc_bc_max_depth()
            log.debug("BC: max depth for goal %r.", goal_fact)
            return False

        # ── memoization: already proved ───────────────────────────────────
        if memory.has_fact(goal_fact):
            proved_goals.add(goal_fact)
            self._metrics.inc_bc_cache_hit()
            log.debug("BC: %r already in memory — proved.", goal_fact)
            return True

        if goal_fact in proved_goals:
            self._metrics.inc_bc_cache_hit()
            return True

        # ── memoization: already failed ───────────────────────────────────
        if goal_fact in failed_goals:
            self._metrics.inc_bc_cache_hit()
            log.debug("BC: %r already failed — skip.", goal_fact)
            return False

        # ── cycle guard ───────────────────────────────────────────────────
        if goal_fact in in_progress:
            self._metrics.inc_loop_detection()
            log.debug("BC: cycle detected for %r — pruning.", goal_fact)
            return False
        in_progress.add(goal_fact)

        # ── Upgrade #2: use RuleIndex to find candidates ──────────────────
        # Original: linear scan + only set_fact rules
        # New:      index lookup + includes handler rules
        candidate_rules = self._rule_index.get_rules_producing(goal_fact)
        self._metrics.inc_bc_rules_tried(len(candidate_rules))

        if not candidate_rules:
            log.debug("BC: no rule produces %r.", goal_fact)
            in_progress.discard(goal_fact)
            failed_goals.add(goal_fact)
            return False

        # ── try each candidate rule (sorted by strategy) ──────────────────
        rule_ids  = [r.id for r in self._rules]
        strategy  = create_default_strategy(rule_ids)
        sorted_candidates = strategy.resolve(candidate_rules)

        for rule in sorted_candidates:
            if not rule.enabled:
                continue

            # Work on a branch copy so failures don't corrupt the main proof
            branch_memory  = copy.deepcopy(memory)
            branch_proved  = set(proved_goals)
            branch_failed  = set(failed_goals)
            branch_progress = set(in_progress)

            conditions_met = True
            matched: Dict[str, Any] = {}

            for condition in rule.conditions:
                # Check if condition is already satisfied
                if self._rule_engine.evaluate_condition(condition, branch_memory):
                    matched[condition.fact] = branch_memory.get_value(condition.fact)
                    branch_proved.add(condition.fact)
                    continue

                # Recursively try to prove the condition fact
                proved = self._bc_prove(
                    goal_fact=condition.fact,
                    memory=branch_memory,
                    trace=trace,
                    proved_goals=branch_proved,
                    failed_goals=branch_failed,
                    in_progress=branch_progress,
                    depth=depth + 1,
                    cycle=cycle,
                )

                if proved and self._rule_engine.evaluate_condition(
                    condition, branch_memory
                ):
                    matched[condition.fact] = branch_memory.get_value(condition.fact)
                else:
                    conditions_met = False
                    log.debug(
                        "BC: rule %r condition %r not provable.", rule.id, condition
                    )
                    break

            if conditions_met:
                # Fire rule on the proof branch
                derived = self._rule_engine.execute(rule, branch_memory)

                trace.record_firing(
                    rule_id=rule.id,
                    rule_description=rule.description,
                    cycle=cycle,
                    matched_facts=matched,
                    derived_facts=derived,
                )
                log.debug("BC: rule %r fired, derived %s.", rule.id, list(derived))

                # Merge the branch back into the working memory
                for name, fact in branch_memory.get_inferred_facts().items():
                    memory.assert_fact(
                        name, fact.value, fact.confidence, "inferred"
                    )
                # Update session-level proved set
                proved_goals.update(branch_proved)
                proved_goals.update(derived.keys())

                if memory.has_fact(goal_fact):
                    in_progress.discard(goal_fact)
                    proved_goals.add(goal_fact)
                    return True

        in_progress.discard(goal_fact)
        failed_goals.add(goal_fact)
        return False

    # ═══════════════════════════════════════════════════════════════════════════
    # ORIGINAL HELPER (kept for compatibility with any internal callers)
    # ═══════════════════════════════════════════════════════════════════════════

    def _rules_producing(self, fact_name: str) -> List[Rule]:
        """
        Return rules that produce *fact_name*.

        Delegates to RuleIndex for O(1) lookup.
        Kept for backward compatibility.
        """
        return self._rule_index.get_rules_producing(fact_name)

    # ═══════════════════════════════════════════════════════════════════════════
    # NEW PUBLIC API  (Upgrades #3, #8)
    # ═══════════════════════════════════════════════════════════════════════════

    def get_metrics(self) -> InferenceMetrics:
        """
        Return performance metrics from the most recent inference run.

        Upgrade #8: PERFORMANCE METRICS
        """
        return self._metrics.current

    def get_metrics_history(self) -> List[InferenceMetrics]:
        """Return metrics from all previous completed runs."""
        return self._metrics.history

    @property
    def dependency_graph(self) -> DependencyGraph:
        """
        The dependency graph built during the last forward_chain() call.

        Upgrade #3: DEPENDENCY GRAPH
        """
        return self._dependency_graph

    @property
    def rule_index(self) -> RuleIndex:
        """The rule index for diagnostics / introspection."""
        return self._rule_index

    # ═══════════════════════════════════════════════════════════════════════════
    # RUNTIME RULE MANAGEMENT (original API, extended to maintain index)
    # ═══════════════════════════════════════════════════════════════════════════

    def add_rule(self, rule: Rule) -> None:
        """Add a rule to the engine at runtime.  Updates the index."""
        if any(r.id == rule.id for r in self._rules):
            raise ValueError(f"Rule {rule.id!r} already registered.")
        self._rules.append(rule)
        self._rule_index.add_rule(rule)

    def remove_rule(self, rule_id: str) -> bool:
        """Remove a rule by ID.  Updates the index.  Returns True if found."""
        before = len(self._rules)
        self._rules = [r for r in self._rules if r.id != rule_id]
        removed = len(self._rules) < before
        if removed:
            self._rule_index.remove_rule(rule_id)
        return removed

    def enable_rule(self, rule_id: str) -> bool:
        for r in self._rules:
            if r.id == rule_id:
                r.enabled = True
                self._rule_index.update_rule(r)
                return True
        return False

    def disable_rule(self, rule_id: str) -> bool:
        for r in self._rules:
            if r.id == rule_id:
                r.enabled = False
                self._rule_index.update_rule(r)
                return True
        return False

    @property
    def rules(self) -> List[Rule]:
        return list(self._rules)

    @property
    def memory(self) -> WorkingMemory:
        return self._memory

    # ═══════════════════════════════════════════════════════════════════════
    # NEW PUBLIC API  (Formal Upgrades)
    # ═══════════════════════════════════════════════════════════════════════

    # ── #1 TMS ───────────────────────────────────────────────────────────

    @property
    def tms(self) -> "TruthMaintenanceSystem":
        """The Truth Maintenance System tracking fact justifications."""
        return self._tms

    def retract_with_cascade(self, fact_name: str) -> List[str]:
        """
        Retract *fact_name* and cascade retractions to all facts that
        depended on it (via the TMS dependency network).

        Returns the list of additionally retracted fact names.
        Does NOT run forward_chain() after retracting — call that
        separately if re-derivation is needed.
        """
        if not self._memory.has_fact(fact_name):
            return []
        self._memory.retract_fact(fact_name)
        cascade = self._tms.cascade_retract(fact_name, self._memory)
        self._audit.record_tms_retraction(fact_name, cascade)
        log.debug("TMS cascade retract %r → also removed: %r", fact_name, cascade)
        return cascade

    def incremental_update(
        self,
        new_facts: Dict[str, Any],
        retract_facts: Optional[List[str]] = None,
    ) -> "ReasoningTrace":
        """
        Apply incremental fact changes and re-run only affected rules.

        Upgrade #2 (incremental inference):
          1. Assert new/updated facts.
          2. Retract old facts (with TMS cascade if requested).
          3. Re-run forward_chain() — the RuleIndex ensures only affected
             rules are evaluated.

        Parameters
        ----------
        new_facts     : Dict of {fact_name: value} to assert.
        retract_facts : Optional list of fact names to retract (with cascade).

        Returns
        -------
        ReasoningTrace from the incremental forward_chain() run.
        """
        # First retract with cascade (TMS handles dependencies)
        for fact_name in (retract_facts or []):
            self.retract_with_cascade(fact_name)

        # Assert new/updated facts
        for name, value in new_facts.items():
            self._memory.assert_fact(name, value, source="user")

        # Re-run forward chain (index-optimised from cycle 2 onwards)
        return self.forward_chain()

    # ── #3 Rete ───────────────────────────────────────────────────────────

    @property
    def rete(self) -> "ReteNetwork":
        """The Rete-like matching network."""
        return self._rete

    # ── #4 Uncertainty ────────────────────────────────────────────────────

    @property
    def propagator(self) -> "UncertaintyPropagator":
        """The uncertainty propagation component."""
        return self._propagator

    def set_confidence_strategy(self, strategy: "ConfidenceStrategy") -> None:
        """Change the confidence propagation strategy."""
        self._propagator.strategy = strategy

    # ── #9 Confluence / scoring ───────────────────────────────────────────

    @property
    def scoring_strategy(self) -> "ScoringStrategy":
        """The scoring-based conflict resolution strategy."""
        return self._scoring

    def score_rules(self, rules: Optional[List[Rule]] = None) -> List[dict]:
        """
        Return composite scores for all (or given) rules.

        Useful for introspection / debugging conflict resolution.
        """
        target = rules or self._rules
        return [
            self._scoring.explain_score(r, target)
            for r in target
        ]

    # ── #10 Static analysis ───────────────────────────────────────────────

    def analyze_knowledge_base(self) -> "AnalysisReport":
        """
        Run static analysis on the current rule set.

        Upgrade #10: STATIC ANALYSIS ENGINE
        Detects: unreachable rules, redundant rules, conflicting rules,
                 circular dependencies, dead facts, unsatisfiable rules.

        Returns
        -------
        AnalysisReport
            Structured report with all issues and statistics.
        """
        analyzer = KnowledgeBaseAnalyzer(self._rules)
        return analyzer.analyze()

    # ── #12 Audit ─────────────────────────────────────────────────────────

    @property
    def audit_log(self) -> "AuditLog":
        """The audit log from the most recent forward_chain() call."""
        return self._audit

    # ── #8 Fixpoint (improved) ────────────────────────────────────────────

    def check_fixpoint(self) -> bool:
        """
        Upgrade #8: TRUE FIXPOINT COMPUTATION

        Memory is at a TRUE FIXPOINT if running a complete forward_chain()
        on a deep copy produces IDENTICAL memory.  This handles:
          - Idempotent set_fact rules (already produce same value)
          - Handler (call) rules that recompute the same result
          - set_fact_if_unset rules that no longer change anything

        Returns True if the engine is at a stable fixpoint.
        """
        snap_original = self._memory.snapshot()
        # Run a complete forward_chain on an isolated copy
        sim_mem = copy.deepcopy(self._memory)
        sim_eng = InferenceEngine(
            rules=list(self._rules),
            memory=sim_mem,
            rule_engine=self._rule_engine,
        )
        sim_eng.forward_chain()
        return sim_mem.snapshot() == snap_original

    def __repr__(self) -> str:
        return (
            f"InferenceEngine("
            f"rules={len(self._rules)}, "
            f"facts={len(self._memory)}, "
            f"index={self._rule_index!r})"
        )
