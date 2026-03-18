"""
core/tms.py
-----------
Truth Maintenance System (TMS) — Justification-Based variant (JBMS).

Upgrade: TRUTH MAINTENANCE SYSTEM (#1)
----------------------------------------
Classical JBMS as described in de Kleer (1986) and Doyle (1979),
adapted for a forward-chaining rule engine.

Core concepts
-------------
Justification
    A derivation record: "fact F was derived by rule R from antecedents
    {A1, A2, ...}".  A fact may have MULTIPLE justifications (derived by
    different rules or from different fact combinations).

Belief status
    A fact is IN (believed) if at least one of its justifications is
    currently valid — i.e. all its antecedents are currently in memory.
    A fact is OUT (retracted) if every justification has at least one
    invalid antecedent.

Cascading retraction
    When antecedent A is retracted:
    1. Find all facts that depend on A (direct and transitive).
    2. For each dependent fact D, check if D has ANY remaining valid
       justification.
    3. If not, retract D — which may cascade further.
    4. Retraction only touches inferred facts (user inputs are immutable).

Re-derivation
    After retracting a fact, the engine can attempt to re-derive it
    via its remaining justifications (handled by forward_chain()).

Integration
-----------
The InferenceEngine populates the TMS during forward_chain() via
``tms.add_justification()``, and exposes ``engine.tms`` for queries.

Users can call ``engine.retract_with_cascade(fact_name)`` to trigger a
TMS-driven cascading retraction followed by an incremental re-derivation.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, FrozenSet, List, Optional, Set

log = logging.getLogger(__name__)


# ── Justification ─────────────────────────────────────────────────────────────

@dataclass
class Justification:
    """
    A single derivation record.

    States that *consequent* was derived by *rule_id* from the set of
    *antecedent* facts.  A justification is valid if and only if ALL
    antecedents are currently IN working memory.
    """
    consequent:  str
    rule_id:     str
    antecedents: List[str]      # fact names this derivation required
    derived_at:  datetime = field(default_factory=datetime.now)

    # Convenience: the value that was derived (for diagnostics only)
    derived_value: Any = None

    def is_valid(self, has_fact_fn) -> bool:
        """Return True if all antecedents are currently in memory."""
        return all(has_fact_fn(ant) for ant in self.antecedents)

    def to_dict(self) -> dict:
        return {
            "consequent":   self.consequent,
            "rule_id":      self.rule_id,
            "antecedents":  self.antecedents,
            "derived_at":   self.derived_at.isoformat(),
        }

    def __repr__(self) -> str:
        return (
            f"Justification({self.consequent!r} ← "
            f"rule={self.rule_id!r}, "
            f"ants={self.antecedents!r})"
        )


# ── TruthMaintenanceSystem ────────────────────────────────────────────────────

class TruthMaintenanceSystem:
    """
    Justification-Based Truth Maintenance System.

    Maintains a dependency network between facts.  Automatically
    computes which derived facts must be retracted when a supporting
    fact is removed from working memory.

    Usage::

        tms = TruthMaintenanceSystem()

        # Record a derivation during rule execution
        tms.add_justification(
            consequent="stress_level",
            rule_id="stress_level_high",
            antecedents=["urgency"],
            derived_value="high",
        )

        # When urgency is retracted, find what must also be retracted
        to_remove = tms.compute_retract_set("urgency", memory.has_fact)
        # → ["stress_level"]

        # Query the network
        print(tms.get_justifications("stress_level"))
        print(tms.belief_in("stress_level", memory.has_fact))
    """

    def __init__(self) -> None:
        # fact_name → list of Justifications (multiple supported)
        self._justifications: Dict[str, List[Justification]] = {}
        # fact_name → set of fact_names that directly DEPEND ON it
        self._reverse_deps: Dict[str, Set[str]] = {}

    # ── adding justifications ─────────────────────────────────────────────────

    def add_justification(
        self,
        consequent:    str,
        rule_id:       str,
        antecedents:   List[str],
        derived_value: Any = None,
    ) -> Justification:
        """
        Record that *consequent* was derived from *antecedents* by *rule_id*.

        If an identical justification already exists (same rule_id and same
        antecedent set), it is not duplicated — the existing record is returned.

        Parameters
        ----------
        consequent    : Name of the derived fact.
        rule_id       : ID of the rule that performed the derivation.
        antecedents   : Fact names that were consumed as conditions.
        derived_value : The value that was set (for diagnostics only).

        Returns
        -------
        Justification
            The new (or existing duplicate) justification.
        """
        ant_set = frozenset(antecedents)
        existing = self._justifications.setdefault(consequent, [])

        # Idempotency: don't add duplicate justifications
        for j in existing:
            if j.rule_id == rule_id and frozenset(j.antecedents) == ant_set:
                return j

        j = Justification(
            consequent=consequent,
            rule_id=rule_id,
            antecedents=list(antecedents),
            derived_value=derived_value,
        )
        existing.append(j)

        # Maintain reverse dependency map
        for ant in antecedents:
            self._reverse_deps.setdefault(ant, set()).add(consequent)

        log.debug("TMS: added justification %r", j)
        return j

    # ── belief status ─────────────────────────────────────────────────────────

    def belief_in(self, fact_name: str, has_fact_fn) -> bool:
        """
        Return True if *fact_name* has at least one valid justification.

        A justification is valid when ALL its antecedents are currently
        in working memory.  Facts with no justification (user-supplied)
        are assumed to always be IN.

        Parameters
        ----------
        fact_name   : The fact to check.
        has_fact_fn : Callable(str) → bool — checks if a fact is in memory.
        """
        justifications = self._justifications.get(fact_name)
        if not justifications:
            return True  # user input: no justification needed
        return any(j.is_valid(has_fact_fn) for j in justifications)

    def is_supported(self, fact_name: str, has_fact_fn) -> bool:
        """Alias for belief_in()."""
        return self.belief_in(fact_name, has_fact_fn)

    # ── cascading retraction ──────────────────────────────────────────────────

    def compute_retract_set(
        self,
        retracted_fact: str,
        has_fact_fn,
        only_inferred: bool = True,
    ) -> List[str]:
        """
        Given that *retracted_fact* is about to be removed, compute the
        ordered list of ADDITIONAL facts that should also be retracted.

        The list is topologically ordered: a fact appears after all its
        dependents (safe retraction order).

        Parameters
        ----------
        retracted_fact : Fact being retracted.
        has_fact_fn    : Callable(str) → bool — checks current memory.
        only_inferred  : If True, only include inferred facts (skip user
                         inputs that should not be auto-retracted).

        Returns
        -------
        List[str]
            Fact names to retract, in safe retraction order (leaves first).
            Does NOT include *retracted_fact* itself.
        """
        # Simulate the retraction to detect which downstream facts lose support
        simulated_absent: Set[str] = {retracted_fact}
        to_retract: List[str] = []
        visited: Set[str] = set()

        self._cascade(retracted_fact, simulated_absent, to_retract, visited)
        return to_retract

    def _cascade(
        self,
        source:           str,
        simulated_absent: Set[str],
        to_retract:       List[str],
        visited:          Set[str],
    ) -> None:
        """DFS cascade: visit all facts that depended on *source*."""
        for dep in self._reverse_deps.get(source, set()):
            if dep in visited:
                continue
            visited.add(dep)

            # Check if dep still has a valid justification after removing source
            justs = self._justifications.get(dep, [])
            still_supported = any(
                all(ant not in simulated_absent for ant in j.antecedents)
                for j in justs
            )
            if not still_supported:
                simulated_absent.add(dep)
                # Recurse: dep's dependents may also lose support
                self._cascade(dep, simulated_absent, to_retract, visited)
                to_retract.append(dep)

    def cascade_retract(
        self,
        retracted_fact: str,
        memory,          # WorkingMemory (avoid circular import)
    ) -> List[str]:
        """
        Perform a full cascading retraction in *memory*.

        1. Compute which derived facts must also be retracted.
        2. Retract them from working memory.
        3. Remove their justifications from the TMS.
        4. Return the list of retracted fact names (for the caller to act on).

        Parameters
        ----------
        retracted_fact : The fact that was just retracted.
        memory         : WorkingMemory instance (must have retract_fact method).

        Returns
        -------
        List[str]
            All additionally-retracted fact names.
        """
        to_remove = self.compute_retract_set(retracted_fact, memory.has_fact)

        actually_removed = []
        for fact_name in to_remove:
            fact = memory.get_fact(fact_name)
            if fact is not None and fact.source in ("inferred", "default"):
                memory.retract_fact(fact_name)
                self._justifications.pop(fact_name, None)
                actually_removed.append(fact_name)
                log.debug("TMS: cascade-retracted %r (depended on %r)", fact_name, retracted_fact)

        # Clean up the justification for the primary retracted fact
        self._justifications.pop(retracted_fact, None)

        # Clean up reverse-dep references
        for fact_name in [retracted_fact] + actually_removed:
            for deps in self._reverse_deps.values():
                deps.discard(fact_name)
            self._reverse_deps.pop(fact_name, None)

        return actually_removed

    # ── consistency checking ──────────────────────────────────────────────────

    def find_unsupported(self, has_fact_fn) -> List[str]:
        """
        Return all derived facts in the TMS whose every justification is
        currently invalid (i.e. at least one antecedent is missing).

        These facts are "believed without support" — a TMS inconsistency.
        """
        unsupported = []
        for fact_name, justs in self._justifications.items():
            if has_fact_fn(fact_name) and not any(
                j.is_valid(has_fact_fn) for j in justs
            ):
                unsupported.append(fact_name)
        return unsupported

    def repair_inconsistencies(self, memory) -> List[str]:
        """
        Remove any derived facts whose justifications are no longer valid.

        Call this after any manual memory modification to restore
        TMS consistency.  Returns the list of retracted fact names.
        """
        unsupported = self.find_unsupported(memory.has_fact)
        removed = []
        for fact_name in unsupported:
            fact = memory.get_fact(fact_name)
            if fact and fact.source in ("inferred", "default"):
                memory.retract_fact(fact_name)
                self._justifications.pop(fact_name, None)
                removed.append(fact_name)
        return removed

    # ── query ─────────────────────────────────────────────────────────────────

    def get_justifications(self, fact_name: str) -> List[Justification]:
        """Return all justifications for *fact_name*."""
        return list(self._justifications.get(fact_name, []))

    def get_direct_dependents(self, fact_name: str) -> FrozenSet[str]:
        """Return all facts that directly depend on *fact_name*."""
        return frozenset(self._reverse_deps.get(fact_name, set()))

    def get_all_dependents(self, fact_name: str) -> Set[str]:
        """Return ALL facts that transitively depend on *fact_name*."""
        result: Set[str] = set()
        self._collect_all_deps(fact_name, result)
        return result

    def _collect_all_deps(self, fact_name: str, result: Set[str]) -> None:
        for dep in self._reverse_deps.get(fact_name, set()):
            if dep not in result:
                result.add(dep)
                self._collect_all_deps(dep, result)

    def get_support_chain(self, fact_name: str) -> List[Justification]:
        """
        Return the justification chain from *fact_name* back to root inputs.

        Returns a flat list of justifications in derivation order (root last).
        """
        chain: List[Justification] = []
        visited: Set[str] = set()
        self._collect_chain(fact_name, chain, visited)
        return chain

    def _collect_chain(
        self, fact_name: str, chain: List[Justification], visited: Set[str]
    ) -> None:
        if fact_name in visited:
            return
        visited.add(fact_name)
        for j in self._justifications.get(fact_name, []):
            chain.append(j)
            for ant in j.antecedents:
                self._collect_chain(ant, chain, visited)

    # ── maintenance ───────────────────────────────────────────────────────────

    def invalidate_rule(self, rule_id: str) -> List[str]:
        """
        Remove all justifications produced by *rule_id*.

        Returns the list of facts that now have no justification.
        """
        orphaned = []
        for fact_name, justs in list(self._justifications.items()):
            self._justifications[fact_name] = [
                j for j in justs if j.rule_id != rule_id
            ]
            if not self._justifications[fact_name]:
                del self._justifications[fact_name]
                orphaned.append(fact_name)
        return orphaned

    def clear(self) -> None:
        """Reset the TMS completely."""
        self._justifications.clear()
        self._reverse_deps.clear()

    # ── serialisation ─────────────────────────────────────────────────────────

    def to_dict(self) -> dict:
        return {
            "total_derived_facts":  len(self._justifications),
            "total_justifications": sum(
                len(v) for v in self._justifications.values()
            ),
            "justifications": {
                fact: [j.to_dict() for j in justs]
                for fact, justs in self._justifications.items()
            },
        }

    def __repr__(self) -> str:
        return (
            f"TruthMaintenanceSystem("
            f"derived_facts={len(self._justifications)}, "
            f"dep_links={sum(len(v) for v in self._reverse_deps.values())})"
        )
