"""
models/rule.py
--------------
Declarative Rule model.

Refactored from: ES_original/rules.py
  - Original used Python lambda closures for conditions and actions — tying
    logic directly to code and making external loading impossible.
  - New design: fully declarative.  Conditions and actions are plain data
    objects, enabling YAML/JSON storage, validation, and introspection.

A Rule consists of:
  • id           – unique string identifier
  • description  – human-readable summary
  • priority     – firing order (lower = fires first)
  • conditions   – list of RuleCondition (all must hold → AND semantics)
  • actions      – list of RuleAction  (all executed when rule fires)
  • specificity  – auto-computed as len(conditions), used for tie-breaking
  • tags         – optional grouping labels
  • enabled      – can be toggled at runtime

Supported condition operators (VALID_OPS):
  Comparison : eq, ne, gt, gte, lt, lte
  Membership : in, not_in
  Null check : is_none, is_not_none
  Boolean    : bool_true, bool_false
  String     : contains
  Length     : len_eq, len_gt, len_gte, len_lt, len_lte
  Dict-value : any_value_eq, any_value_gt, any_value_gte, all_value_eq
  Fact ref   : lt_fact, lte_fact, gt_fact, gte_fact, eq_fact  (right-hand side is another fact name)

Supported action types (VALID_ACTION_TYPES):
  set_fact          – unconditionally set a fact value
  set_fact_if_unset – set only when fact is absent / None
  retract_fact      – remove a fact from working memory
  call              – invoke a registered handler function by name
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List, Optional

# ── valid operator / action registries ──────────────────────────────────────

VALID_OPS: frozenset = frozenset(
    {
        # scalar comparisons
        "eq", "ne", "gt", "gte", "lt", "lte",
        # membership
        "in", "not_in",
        # null / bool
        "is_none", "is_not_none", "bool_true", "bool_false",
        # string
        "contains",
        # collection length
        "len_eq", "len_gt", "len_gte", "len_lt", "len_lte",
        # dict-value aggregates
        "any_value_eq", "any_value_ne",
        "any_value_gt", "any_value_gte",
        "all_value_eq",
        # fact-to-fact comparisons (value is a fact name, not a literal)
        "lt_fact", "lte_fact", "gt_fact", "gte_fact", "eq_fact",
        # negation-as-failure (Upgrade #7)
        "not_exists",
        # temporal operators — operate on Fact.timestamp (Upgrade #6)
        "within_last",    # fact asserted within N seconds of now
        "older_than",     # fact asserted more than N seconds ago
        "before_time",    # fact.timestamp < ISO-datetime string value
        "after_time",     # fact.timestamp > ISO-datetime string value
    }
)

VALID_ACTION_TYPES: frozenset = frozenset(
    {"set_fact", "set_fact_if_unset", "retract_fact", "call"}
)


# ── RuleCondition ────────────────────────────────────────────────────────────

@dataclass
class RuleCondition:
    """
    A single predicate on a named fact.

    Example YAML representation:
      - fact: days_until_exam
        op: lt
        value: 7
    """

    fact: str
    op: str
    value: Any = None  # for *_fact ops this is the name of the other fact

    def __post_init__(self) -> None:
        if not self.fact:
            raise ValueError("RuleCondition.fact must be a non-empty string.")
        if self.op not in VALID_OPS:
            # Allow operators registered as custom extensions at runtime.
            # Lazy import avoids circular dependency at module load time.
            from ..core.extensions import ExtensionRegistry  # noqa: PLC0415
            if not ExtensionRegistry.has_operator(self.op):
                raise ValueError(
                    f"Invalid operator {self.op!r}.  "
                    f"Valid operators: {sorted(VALID_OPS)}. "
                    f"Custom operators registered: {sorted(ExtensionRegistry.list_operators())}"
                )

    @classmethod
    def from_dict(cls, data: dict) -> "RuleCondition":
        return cls(fact=data["fact"], op=data["op"], value=data.get("value"))

    def to_dict(self) -> dict:
        d: dict = {"fact": self.fact, "op": self.op}
        if self.value is not None:
            d["value"] = self.value
        return d

    def __repr__(self) -> str:
        return f"Condition({self.fact!r} {self.op} {self.value!r})"


# ── RuleAction ───────────────────────────────────────────────────────────────

@dataclass
class RuleAction:
    """
    A single effect that a rule produces when fired.

    Example YAML representations:
      - type: set_fact
        fact: urgency
        value: 5

      - type: call
        handler: calculate_subject_load
    """

    type: str
    fact: Optional[str] = None   # target fact name (set_fact variants)
    value: Any = None             # literal value to assign
    handler: Optional[str] = None  # handler name (call type)

    def __post_init__(self) -> None:
        if self.type not in VALID_ACTION_TYPES:
            raise ValueError(
                f"Invalid action type {self.type!r}.  "
                f"Valid types: {sorted(VALID_ACTION_TYPES)}"
            )
        if self.type in ("set_fact", "set_fact_if_unset", "retract_fact") and not self.fact:
            raise ValueError(
                f"Action type {self.type!r} requires a non-empty 'fact'."
            )
        if self.type == "call" and not self.handler:
            raise ValueError("Action type 'call' requires a non-empty 'handler'.")

    @classmethod
    def from_dict(cls, data: dict) -> "RuleAction":
        return cls(
            type=data["type"],
            fact=data.get("fact"),
            value=data.get("value"),
            handler=data.get("handler"),
        )

    def to_dict(self) -> dict:
        d: dict = {"type": self.type}
        if self.fact:
            d["fact"] = self.fact
        if self.value is not None:
            d["value"] = self.value
        if self.handler:
            d["handler"] = self.handler
        return d

    def __repr__(self) -> str:
        if self.type == "call":
            return f"Action(call={self.handler!r})"
        if self.type == "retract_fact":
            return f"Action(retract={self.fact!r})"
        return f"Action(set {self.fact!r} = {self.value!r})"


# ── Rule ─────────────────────────────────────────────────────────────────────

@dataclass
class Rule:
    """
    A complete IF-THEN rule in declarative form.

    Specificity is auto-computed from the number of conditions and is used
    by the SpecificityStrategy conflict-resolution strategy: more conditions
    ⇒ more specific ⇒ higher preference.
    """

    id: str
    description: str
    priority: int
    conditions: List[RuleCondition]
    actions: List[RuleAction]
    tags: List[str] = field(default_factory=list)
    enabled: bool = True
    # Optional numeric weight for WeightStrategy conflict resolution.
    # Higher weight → higher preference when priority/specificity are tied.
    weight: float = 1.0

    # computed post-init, not passed as argument
    specificity: int = field(init=False)

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("Rule.id must be a non-empty string.")
        self.specificity = len(self.conditions)

    # ── class methods ────────────────────────────────────────────────────────
    @classmethod
    def from_dict(cls, data: dict) -> "Rule":
        return cls(
            id=data["id"],
            description=data.get("description", ""),
            priority=int(data.get("priority", 10)),
            conditions=[RuleCondition.from_dict(c) for c in data.get("conditions", [])],
            actions=[RuleAction.from_dict(a) for a in data.get("actions", [])],
            tags=list(data.get("tags", [])),
            enabled=bool(data.get("enabled", True)),
            weight=float(data.get("weight", 1.0)),
        )

    # ── serialisation ────────────────────────────────────────────────────────
    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "description": self.description,
            "priority": self.priority,
            "specificity": self.specificity,
            "conditions": [c.to_dict() for c in self.conditions],
            "actions": [a.to_dict() for a in self.actions],
            "tags": self.tags,
            "enabled": self.enabled,
            "weight": self.weight,
        }

    # ── dunder ───────────────────────────────────────────────────────────────
    def __repr__(self) -> str:
        return (
            f"Rule(id={self.id!r}, "
            f"priority={self.priority}, "
            f"specificity={self.specificity}, "
            f"enabled={self.enabled})"
        )

    def __hash__(self) -> int:
        return hash(self.id)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Rule) and self.id == other.id
