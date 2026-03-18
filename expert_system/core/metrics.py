"""
core/metrics.py
---------------
InferenceMetrics — performance profiling and observability.

Upgrade: PERFORMANCE METRICS (#8)
-----------------------------------
Exposes internal engine statistics via ``engine.get_metrics()``.

Tracked counters
----------------
Forward chaining
  cycles              : total forward-chain cycles executed
  rules_evaluated     : rules checked for matching (condition evaluation attempts)
  rules_fired         : rules that matched AND executed
  conditions_evaluated: individual condition predicate evaluations
  conditions_skipped  : conditions that were short-circuited (early exit)

Backward chaining
  bc_calls            : total prove(goal) invocations
  bc_cache_hits       : memoization hits (goal already known in current session)
  bc_rules_tried      : candidate rules attempted per BC session
  bc_max_depth_reached: times the recursion depth cap was hit

Stability / loop detection
  loop_detections     : times the loop guard fired (duplicate activation found)
  fixpoint_cycles     : cycles that ended because state was unchanged

Timing
  elapsed_ms          : wall-clock time for the inference run (ms)

Derived properties
  rules_per_second    : throughput
  condition_hit_rate  : fraction of conditions NOT short-circuited
  bc_cache_hit_rate   : fraction of BC calls answered from cache

Usage::

    trace = engine.forward_chain()
    m = engine.get_metrics()
    print(m.to_dict())
    # {'cycles': 4, 'rules_fired': 12, 'elapsed_ms': 1.8, ...}
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class InferenceMetrics:
    """
    Snapshot of all performance counters for a single inference run.

    Immutable once ``stop()`` is called (stop() sets elapsed_ms).
    """

    # ── forward chaining ─────────────────────────────────────────────────────
    cycles:               int   = 0
    rules_evaluated:      int   = 0
    rules_fired:          int   = 0
    conditions_evaluated: int   = 0
    conditions_skipped:   int   = 0   # short-circuited on first failure

    # ── backward chaining ────────────────────────────────────────────────────
    bc_calls:             int   = 0
    bc_cache_hits:        int   = 0
    bc_rules_tried:       int   = 0
    bc_max_depth_reached: int   = 0

    # ── loop / stability ─────────────────────────────────────────────────────
    loop_detections:      int   = 0
    fixpoint_cycles:      int   = 0   # cycles that terminated at fixpoint

    # ── timing ───────────────────────────────────────────────────────────────
    elapsed_ms:           float = 0.0
    _start_time: Optional[float] = field(default=None, repr=False, compare=False)

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def start(self) -> None:
        """Begin timing."""
        self._start_time = time.perf_counter()

    def stop(self) -> None:
        """Finalize timing."""
        if self._start_time is not None:
            self.elapsed_ms = (time.perf_counter() - self._start_time) * 1000.0

    # ── derived properties ────────────────────────────────────────────────────

    @property
    def rules_per_second(self) -> float:
        """Inferred rule firings per second."""
        if self.elapsed_ms > 0:
            return self.rules_fired / (self.elapsed_ms / 1000.0)
        return 0.0

    @property
    def condition_hit_rate(self) -> float:
        """Fraction of conditions that were actually evaluated (not short-circuited)."""
        total = self.conditions_evaluated + self.conditions_skipped
        return (self.conditions_evaluated / total) if total > 0 else 0.0

    @property
    def bc_cache_hit_rate(self) -> float:
        """Fraction of backward-chain calls answered from memoization cache."""
        return (self.bc_cache_hits / self.bc_calls) if self.bc_calls > 0 else 0.0

    @property
    def rule_match_rate(self) -> float:
        """Fraction of evaluated rules that actually fired."""
        return (self.rules_fired / self.rules_evaluated) if self.rules_evaluated > 0 else 0.0

    # ── serialisation ─────────────────────────────────────────────────────────

    def to_dict(self) -> dict:
        return {
            # forward chain
            "cycles":               self.cycles,
            "rules_evaluated":      self.rules_evaluated,
            "rules_fired":          self.rules_fired,
            "conditions_evaluated": self.conditions_evaluated,
            "conditions_skipped":   self.conditions_skipped,
            # backward chain
            "bc_calls":             self.bc_calls,
            "bc_cache_hits":        self.bc_cache_hits,
            "bc_rules_tried":       self.bc_rules_tried,
            "bc_max_depth_reached": self.bc_max_depth_reached,
            # stability
            "loop_detections":      self.loop_detections,
            "fixpoint_cycles":      self.fixpoint_cycles,
            # timing
            "elapsed_ms":           round(self.elapsed_ms, 3),
            # derived
            "rules_per_second":     round(self.rules_per_second, 1),
            "condition_hit_rate":   round(self.condition_hit_rate, 3),
            "bc_cache_hit_rate":    round(self.bc_cache_hit_rate, 3),
            "rule_match_rate":      round(self.rule_match_rate, 3),
        }

    def __repr__(self) -> str:
        return (
            f"InferenceMetrics("
            f"cycles={self.cycles}, "
            f"fired={self.rules_fired}/{self.rules_evaluated} evaluated, "
            f"elapsed={self.elapsed_ms:.2f}ms, "
            f"loops={self.loop_detections})"
        )


class MetricsCollector:
    """
    Accumulates InferenceMetrics across multiple inference runs.

    The active run's counters are accessed via ``current``.
    ``start_run()`` resets counters; ``end_run()`` finalises timing
    and appends to history.

    Usage::

        collector.start_run()
        # ... inference runs ...
        m = collector.end_run()
        print(m.elapsed_ms)
    """

    def __init__(self) -> None:
        self._current: InferenceMetrics = InferenceMetrics()
        self._history: List[InferenceMetrics] = []

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def start_run(self) -> None:
        """Begin a new metrics collection run."""
        self._current = InferenceMetrics()
        self._current.start()

    def end_run(self) -> InferenceMetrics:
        """Finalize the current run, append to history, and return it."""
        self._current.stop()
        snapshot = self._current
        self._history.append(snapshot)
        return snapshot

    # ── forward chain counters ────────────────────────────────────────────────

    def inc_cycle(self) -> None:
        self._current.cycles += 1

    def inc_rules_evaluated(self, n: int = 1) -> None:
        self._current.rules_evaluated += n

    def inc_rules_fired(self, n: int = 1) -> None:
        self._current.rules_fired += n

    def inc_conditions_evaluated(self, n: int = 1) -> None:
        self._current.conditions_evaluated += n

    def inc_conditions_skipped(self, n: int = 1) -> None:
        self._current.conditions_skipped += n

    def inc_fixpoint(self) -> None:
        self._current.fixpoint_cycles += 1

    # ── backward chain counters ───────────────────────────────────────────────

    def inc_bc_call(self) -> None:
        self._current.bc_calls += 1

    def inc_bc_cache_hit(self) -> None:
        self._current.bc_cache_hits += 1

    def inc_bc_rules_tried(self, n: int = 1) -> None:
        self._current.bc_rules_tried += n

    def inc_bc_max_depth(self) -> None:
        self._current.bc_max_depth_reached += 1

    # ── loop / stability counters ─────────────────────────────────────────────

    def inc_loop_detection(self) -> None:
        self._current.loop_detections += 1

    # ── read ──────────────────────────────────────────────────────────────────

    @property
    def current(self) -> InferenceMetrics:
        """The in-progress metrics for the current run."""
        return self._current

    @property
    def history(self) -> List[InferenceMetrics]:
        """Completed metrics from previous runs (most recent last)."""
        return list(self._history)

    def reset_history(self) -> None:
        self._history.clear()

    def cumulative(self) -> dict:
        """Return aggregated totals across all completed historical runs.

        Does NOT include the currently-in-progress run (call end_run() first
        to commit it to history).
        """
        runs = self._history
        return {
            "total_runs":         len(runs),
            "total_cycles":       sum(m.cycles for m in runs),
            "total_rules_fired":  sum(m.rules_fired for m in runs),
            "total_elapsed_ms":   round(sum(m.elapsed_ms for m in runs), 3),
            "avg_elapsed_ms":     round(
                sum(m.elapsed_ms for m in runs) / max(1, len(runs)), 3
            ),
        }

    def __repr__(self) -> str:
        return (
            f"MetricsCollector("
            f"current={self._current!r}, "
            f"history_runs={len(self._history)})"
        )
