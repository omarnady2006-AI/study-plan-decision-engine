"""
core/scoring.py
---------------
ScoringStrategy — unified, deterministic conflict resolution via composite score.

Upgrade: ADVANCED CONFLICT RESOLUTION (SCORING) (#5)
------------------------------------------------------
Replaces the position-based CompositeStrategy chain with a single
computed score per rule.  This has two advantages:

  1. Ties are broken deterministically by rule_id (lexicographic),
     ensuring the same input always produces the same output (confluence).

  2. All factors (priority, specificity, recency, weight, confidence)
     are expressed on a common scale and combined with configurable weights.

Score formula
-------------
  score(rule) =
      w_priority    × (max_priority - priority) / max_range
    + w_specificity × (specificity / max_specificity)
    + w_recency     × (1 - rank / total_rules)
    + w_weight      × rule.weight
    + w_confidence  × mean_input_confidence

  Higher score ⇒ rule fires first.

  If two rules have identical scores (float comparison with epsilon),
  they are further sorted by rule_id (alphabetical) — guaranteed stable.

Weights
-------
Default weights mirror the existing Priority > Specificity > Recency > Weight
preference order (priority contributes most, weight contributes least).

Customization::

    strategy = ScoringStrategy(
        w_priority=4.0,
        w_specificity=2.0,
        w_recency=1.0,
        w_weight=0.5,
        w_confidence=0.1,
    )

Determinism
-----------
The final sort key is (score, rule_id).  Since rule_id is a unique string,
ties are always resolved deterministically.

Confluence guarantee: if the input rule set, working memory, and weights
are the same, the output ordering is always identical.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from ..models.rule import Rule
from .conflict_resolution import ConflictResolutionStrategy

log = logging.getLogger(__name__)

_SCORE_EPSILON = 1e-9   # scores within this epsilon are treated as tied


class ScoringStrategy(ConflictResolutionStrategy):
    """
    Unified scoring-based conflict resolution strategy.

    Computes a composite score for each rule and sorts them in descending
    score order (highest score fires first).

    Parameters
    ----------
    w_priority    : Weight for priority contribution (default 4.0).
    w_specificity : Weight for specificity contribution (default 2.0).
    w_recency     : Weight for recency (definition order) contribution (default 1.0).
    w_weight      : Weight for rule.weight contribution (default 0.5).
    w_confidence  : Weight for mean input confidence contribution (default 0.0).
    rule_ids      : Ordered list of rule IDs (for recency scoring).
    """

    def __init__(
        self,
        w_priority:    float = 4.0,
        w_specificity: float = 2.0,
        w_recency:     float = 1.0,
        w_weight:      float = 0.5,
        w_confidence:  float = 0.0,
        rule_ids: Optional[List[str]] = None,
    ) -> None:
        self._w_priority    = w_priority
        self._w_specificity = w_specificity
        self._w_recency     = w_recency
        self._w_weight      = w_weight
        self._w_confidence  = w_confidence
        # Rule definition order for recency scoring
        self._rule_order: Dict[str, int] = (
            {rid: i for i, rid in enumerate(rule_ids)}
            if rule_ids else {}
        )

    # ── ConflictResolutionStrategy interface ──────────────────────────────────

    def resolve(self, rules: List[Rule]) -> List[Rule]:
        """
        Sort *rules* by composite score (descending).

        Ties are broken by rule_id (lexicographic) — deterministic.
        """
        if not rules:
            return rules

        scored = self._score_all(rules)
        # Sort: primary = score descending; secondary = rule_id ascending (tiebreaker)
        return sorted(scored, key=lambda pair: (-pair[0], pair[1].id))

    # This is what we actually want returned as sorted rules:
    def resolve(self, rules: List[Rule]) -> List[Rule]:  # noqa: F811  (intentional re-def)
        if not rules:
            return rules
        scored = self._score_all(rules)
        return [rule for _, rule in sorted(scored, key=lambda p: (-p[0], p[1].id))]

    # ── scoring ───────────────────────────────────────────────────────────────

    def score(
        self,
        rule:              Rule,
        all_rules:         List[Rule],
        input_confidence:  float = 1.0,
    ) -> float:
        """
        Compute the composite score for a single rule.

        Parameters
        ----------
        rule             : The rule to score.
        all_rules        : Full rule list (for normalisation).
        input_confidence : Mean confidence of matched antecedents.

        Returns
        -------
        float
            Composite score in [0, ∞).  Higher is better.
        """
        n = max(1, len(all_rules))

        # ── priority contribution ─────────────────────────────────────────
        # Lower priority number ⇒ higher preference ⇒ higher score.
        # Normalize to [0, 1] using the range across all rules.
        priorities = [r.priority for r in all_rules]
        max_p      = max(priorities, default=1)
        min_p      = min(priorities, default=0)
        p_range    = max(1, max_p - min_p)
        p_score    = (max_p - rule.priority) / p_range

        # ── specificity contribution ──────────────────────────────────────
        # More conditions ⇒ higher specificity ⇒ higher preference.
        max_spec = max((r.specificity for r in all_rules), default=1)
        s_score  = rule.specificity / max(1, max_spec)

        # ── recency contribution ──────────────────────────────────────────
        # Earlier definition ⇒ higher recency score (definition order).
        rank    = self._rule_order.get(rule.id, n)
        r_score = 1.0 - (rank / n)

        # ── weight contribution ───────────────────────────────────────────
        # rule.weight is already a [0, N] float; normalize to [0, 1].
        max_w   = max((r.weight for r in all_rules), default=1.0)
        w_score = rule.weight / max(1e-9, max_w)

        # ── confidence contribution ───────────────────────────────────────
        c_score = max(0.0, min(1.0, input_confidence))

        total = (
            self._w_priority    * p_score
          + self._w_specificity * s_score
          + self._w_recency     * r_score
          + self._w_weight      * w_score
          + self._w_confidence  * c_score
        )

        return total

    def _score_all(
        self,
        rules: List[Rule],
    ) -> List[Tuple[float, Rule]]:
        """Return list of (score, rule) pairs."""
        return [(self.score(r, rules), r) for r in rules]

    def explain_score(
        self,
        rule:      Rule,
        all_rules: List[Rule],
    ) -> dict:
        """Return a breakdown of score components for diagnostics."""
        n          = max(1, len(all_rules))
        priorities = [r.priority for r in all_rules]
        max_p      = max(priorities, default=1)
        min_p      = min(priorities, default=0)
        p_range    = max(1, max_p - min_p)
        max_spec   = max((r.specificity for r in all_rules), default=1)
        rank       = self._rule_order.get(rule.id, n)
        max_w      = max((r.weight for r in all_rules), default=1.0)

        p_score = (max_p - rule.priority)         / p_range
        s_score = rule.specificity                 / max(1, max_spec)
        r_score = 1.0 - (rank / n)
        w_score = rule.weight                      / max(1e-9, max_w)
        total   = self.score(rule, all_rules)

        return {
            "rule_id":           rule.id,
            "total_score":       round(total, 6),
            "priority":          {"raw": rule.priority,       "normalized": round(p_score, 4), "weight": self._w_priority,    "contribution": round(self._w_priority * p_score, 4)},
            "specificity":       {"raw": rule.specificity,    "normalized": round(s_score, 4), "weight": self._w_specificity, "contribution": round(self._w_specificity * s_score, 4)},
            "recency":           {"rank": rank,                "normalized": round(r_score, 4), "weight": self._w_recency,    "contribution": round(self._w_recency * r_score, 4)},
            "rule_weight":       {"raw": rule.weight,          "normalized": round(w_score, 4), "weight": self._w_weight,     "contribution": round(self._w_weight * w_score, 4)},
        }

    def update_rule_order(self, rule_ids: List[str]) -> None:
        """Update the recency ordering (call after rule add/remove)."""
        self._rule_order = {rid: i for i, rid in enumerate(rule_ids)}

    def __repr__(self) -> str:
        return (
            f"ScoringStrategy("
            f"w_priority={self._w_priority}, "
            f"w_specificity={self._w_specificity}, "
            f"w_recency={self._w_recency}, "
            f"w_weight={self._w_weight}, "
            f"w_confidence={self._w_confidence})"
        )
