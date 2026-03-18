"""
core/uncertainty.py
-------------------
Uncertainty Propagation — confidence computation across rule firings.

Upgrade: UNCERTAINTY PROPAGATION (#4)
----------------------------------------
Uses the existing ``Fact.confidence`` field (already in the data model)
to propagate uncertainty through the inference chain.

When a rule fires, the output fact's confidence is derived from the
confidences of the input (antecedent) facts using one of four strategies:

  MIN       (default) : output_conf = min(input_confs)
                        Conservative: the weakest link limits certainty.
                        Used in MYCIN-style systems.

  PRODUCT             : output_conf = product(input_confs)
                        Assumes independent evidence; confidence degrades
                        multiplicatively.  Risk of very low confidence in
                        long chains.

  MEAN                : output_conf = mean(input_confs)
                        Balanced approach; doesn't penalise as harshly as
                        PRODUCT.

  WEIGHTED            : output_conf = weighted_mean(input_confs, rule.weight)
                        Rule's own weight acts as a confidence adjustment
                        factor.  Allows domain experts to express rule
                        reliability.

  MAX                 : output_conf = max(input_confs)
                        Optimistic: best evidence wins.  Useful when any
                        one strong signal is sufficient.

Determinism guarantee
---------------------
All strategies produce a single deterministic float from a given set of
input confidences.  Given identical inputs, the output is always identical.
This is required for the confluence guarantee.

Integration
-----------
The RuleEngine.execute() method accepts an optional ``confidence_strategy``
parameter.  The InferenceEngine sets the global default via the engine's
``confidence_strategy`` attribute.
"""

from __future__ import annotations

import math
from enum import Enum
from typing import List, Optional


class ConfidenceStrategy(str, Enum):
    """Available uncertainty propagation strategies."""
    MIN      = "min"
    PRODUCT  = "product"
    MEAN     = "mean"
    WEIGHTED = "weighted"
    MAX      = "max"


def propagate_confidence(
    antecedent_confidences: List[float],
    strategy: ConfidenceStrategy = ConfidenceStrategy.MIN,
    rule_weight: float = 1.0,
) -> float:
    """
    Compute the output confidence for a derived fact.

    Parameters
    ----------
    antecedent_confidences : List of input fact confidence values ∈ [0, 1].
    strategy               : Propagation strategy to use.
    rule_weight            : Rule's weight (used by WEIGHTED strategy only).

    Returns
    -------
    float ∈ [0.0, 1.0]
        The derived confidence, clamped to [0, 1].
    """
    if not antecedent_confidences:
        return min(1.0, max(0.0, rule_weight)) if strategy == ConfidenceStrategy.WEIGHTED else 1.0

    result: float

    if strategy == ConfidenceStrategy.MIN:
        result = min(antecedent_confidences)

    elif strategy == ConfidenceStrategy.PRODUCT:
        result = math.prod(antecedent_confidences)

    elif strategy == ConfidenceStrategy.MEAN:
        result = sum(antecedent_confidences) / len(antecedent_confidences)

    elif strategy == ConfidenceStrategy.MAX:
        result = max(antecedent_confidences)

    elif strategy == ConfidenceStrategy.WEIGHTED:
        # Weighted mean: rule weight acts as a reliability multiplier.
        # Clamp rule_weight to [0, 2] to prevent extreme values.
        w = max(0.0, min(2.0, rule_weight))
        mean = sum(antecedent_confidences) / len(antecedent_confidences)
        result = mean * w

    else:
        # Fallback: MIN
        result = min(antecedent_confidences)

    # Clamp to valid range
    return max(0.0, min(1.0, result))


class UncertaintyPropagator:
    """
    Stateful propagation helper used by the RuleEngine.

    Wraps propagate_confidence() with a configurable default strategy
    and maintains per-run statistics.

    Usage::

        propagator = UncertaintyPropagator(ConfidenceStrategy.MIN)

        # During rule execution:
        output_conf = propagator.compute(
            antecedent_names=["urgency", "days_until_exam"],
            memory=working_memory,
            rule_weight=1.0,
        )
        # → e.g. 0.85 (min of urgency.confidence and days.confidence)
    """

    def __init__(
        self,
        strategy: ConfidenceStrategy = ConfidenceStrategy.MIN,
    ) -> None:
        self._strategy  = strategy
        self._propagations = 0
        self._total_loss   = 0.0   # accumulated confidence loss

    @property
    def strategy(self) -> ConfidenceStrategy:
        return self._strategy

    @strategy.setter
    def strategy(self, s: ConfidenceStrategy) -> None:
        self._strategy = s

    def compute(
        self,
        antecedent_names: List[str],
        memory,                         # WorkingMemory
        rule_weight: float = 1.0,
    ) -> float:
        """
        Compute the output confidence from antecedent fact confidences.

        Missing facts (not in memory) are treated as having confidence 0.0.

        Parameters
        ----------
        antecedent_names : Names of antecedent facts.
        memory           : WorkingMemory to retrieve confidences from.
        rule_weight      : Rule weight for WEIGHTED strategy.

        Returns
        -------
        float ∈ [0.0, 1.0]
        """
        confs: List[float] = []
        for name in antecedent_names:
            fact = memory.get_fact(name)
            confs.append(fact.confidence if fact is not None else 0.0)

        result = propagate_confidence(confs, self._strategy, rule_weight)

        self._propagations += 1
        if confs:
            self._total_loss += (max(confs) - result)

        return result

    def reset_stats(self) -> None:
        """Reset propagation statistics."""
        self._propagations = 0
        self._total_loss   = 0.0

    def stats(self) -> dict:
        return {
            "strategy":          self._strategy.value,
            "propagations":      self._propagations,
            "avg_confidence_loss": (
                round(self._total_loss / max(1, self._propagations), 4)
            ),
        }

    def __repr__(self) -> str:
        return f"UncertaintyPropagator(strategy={self._strategy.value!r})"
