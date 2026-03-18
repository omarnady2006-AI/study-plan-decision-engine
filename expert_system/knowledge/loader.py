"""
knowledge/loader.py
-------------------
KnowledgeBaseLoader — loads, validates, and assembles the knowledge base.

Refactored from: ES_original/rules.py  (RULES list) &
                 ES_original/knowledge_base.py  (KnowledgeBase.__init__)
  - Original: rules were Python objects defined in source code.
    Loading = importing the module.  No external file, no validation.
  - New design: rules live in rules.yaml.  This loader:
      1. Reads and parses the YAML.
      2. Validates every rule (schema + semantic checks).
      3. Constructs Rule/RuleCondition/RuleAction objects.
      4. Builds a RuleEngine pre-loaded with domain handlers.
      5. Exposes a factory method build_engine() that returns a fully
         wired InferenceEngine ready to run.

Validation checks
-----------------
  • Each rule has a non-empty unique ID and description.
  • Priority is a non-negative integer.
  • Each condition uses a known operator (VALID_OPS).
  • Each action uses a known type (VALID_ACTION_TYPES).
  • Call actions reference a handler that is registered.
  • No duplicate rule IDs.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

import yaml

from ..models.rule import Rule, VALID_OPS, VALID_ACTION_TYPES
from ..core.working_memory import WorkingMemory
from ..core.rule_engine import RuleEngine
from ..core.conflict_resolution import create_default_strategy
from ..core.agenda import Agenda
from ..core.inference_engine import InferenceEngine
from .handlers import HANDLER_REGISTRY

log = logging.getLogger(__name__)

# Default path (same directory as this file)
_DEFAULT_RULES_PATH = os.path.join(os.path.dirname(__file__), "rules.yaml")


# ── Validation error ──────────────────────────────────────────────────────────

class RuleValidationError(ValueError):
    """Raised when a rule fails schema or semantic validation."""


# ── Loader ────────────────────────────────────────────────────────────────────

class KnowledgeBaseLoader:
    """
    Loads and validates a YAML knowledge base.

    Usage::

        loader = KnowledgeBaseLoader()
        rules  = loader.load()          # List[Rule]
        engine = loader.build_engine(memory)  # InferenceEngine
    """

    def __init__(
        self,
        rules_path: Optional[str] = None,
        extra_handlers: Optional[Dict[str, Any]] = None,
    ) -> None:
        self._rules_path = rules_path or _DEFAULT_RULES_PATH
        self._handlers = dict(HANDLER_REGISTRY)
        if extra_handlers:
            self._handlers.update(extra_handlers)
        self._rules: Optional[List[Rule]] = None
        self._meta: Dict[str, Any] = {}

    # ── public API ────────────────────────────────────────────────────────────

    def load(self, validate: bool = True) -> List[Rule]:
        """
        Read rules.yaml and return a list of validated Rule objects.

        Parameters
        ----------
        validate : bool
            When True (default), raises RuleValidationError on any
            structural or semantic problem.

        Returns
        -------
        List[Rule]
            Ordered as they appear in the YAML file.
        """
        raw = self._read_yaml()
        self._meta = raw.get("meta", {})
        raw_rules: List[dict] = raw.get("rules", [])

        if not raw_rules:
            raise RuleValidationError("No rules found in YAML file.")

        rules: List[Rule] = []
        seen_ids: set = set()

        for i, raw_rule in enumerate(raw_rules):
            if validate:
                self._validate_rule_dict(raw_rule, index=i, seen_ids=seen_ids)

            rule = Rule.from_dict(raw_rule)
            rules.append(rule)
            seen_ids.add(rule.id)

        log.info(
            "Loaded %d rules from %r (domain=%r).",
            len(rules),
            self._rules_path,
            self._meta.get("domain", "unknown"),
        )

        self._rules = rules
        return rules

    def build_engine(
        self,
        memory: Optional[WorkingMemory] = None,
        strategy=None,
        validate: bool = True,
    ) -> InferenceEngine:
        """
        Build a fully wired InferenceEngine.

        Parameters
        ----------
        memory : WorkingMemory | None
            Provide an existing WorkingMemory (with user facts already
            asserted) or leave None to create an empty one.
        strategy : ConflictResolutionStrategy | None
            Override the default (priority > specificity > recency).
        validate : bool
            Passed to load().

        Returns
        -------
        InferenceEngine
        """
        rules = self._rules if self._rules is not None else self.load(validate=validate)

        rule_engine = RuleEngine(handlers=self._handlers)
        working_memory = memory or WorkingMemory()

        engine = InferenceEngine(
            rules=rules,
            memory=working_memory,
            rule_engine=rule_engine,
            strategy=strategy,
        )
        return engine

    # ── validation ────────────────────────────────────────────────────────────

    def _validate_rule_dict(
        self, data: dict, index: int, seen_ids: set
    ) -> None:
        ctx = f"Rule[{index}]"

        # Required fields
        rule_id = data.get("id", "")
        if not rule_id:
            raise RuleValidationError(f"{ctx}: 'id' is required.")
        if rule_id in seen_ids:
            raise RuleValidationError(f"{ctx}: Duplicate rule id {rule_id!r}.")
        if not data.get("description"):
            raise RuleValidationError(
                f"{ctx} ({rule_id!r}): 'description' is required."
            )

        priority = data.get("priority", 10)
        if not isinstance(priority, (int, float)) or priority < 0:
            raise RuleValidationError(
                f"{ctx} ({rule_id!r}): 'priority' must be a non-negative number."
            )

        # Conditions
        for ci, cond in enumerate(data.get("conditions", [])):
            cctx = f"{ctx} ({rule_id!r}) condition[{ci}]"
            if "fact" not in cond:
                raise RuleValidationError(f"{cctx}: 'fact' is required.")
            op = cond.get("op", "")
            if op not in VALID_OPS:
                raise RuleValidationError(
                    f"{cctx}: Unknown operator {op!r}.  "
                    f"Valid: {sorted(VALID_OPS)}"
                )

        # Actions
        for ai, action in enumerate(data.get("actions", [])):
            actx = f"{ctx} ({rule_id!r}) action[{ai}]"
            atype = action.get("type", "")
            if atype not in VALID_ACTION_TYPES:
                raise RuleValidationError(
                    f"{actx}: Unknown action type {atype!r}.  "
                    f"Valid: {sorted(VALID_ACTION_TYPES)}"
                )
            if atype in ("set_fact", "set_fact_if_unset", "retract_fact"):
                if not action.get("fact"):
                    raise RuleValidationError(
                        f"{actx}: Action type {atype!r} requires 'fact'."
                    )
            if atype == "call":
                handler_name = action.get("handler", "")
                if not handler_name:
                    raise RuleValidationError(
                        f"{actx}: Action type 'call' requires 'handler'."
                    )
                if handler_name not in self._handlers:
                    raise RuleValidationError(
                        f"{actx}: Handler {handler_name!r} is not registered.  "
                        f"Available: {list(self._handlers)}"
                    )

    # ── file I/O ──────────────────────────────────────────────────────────────

    def _read_yaml(self) -> dict:
        if not os.path.isfile(self._rules_path):
            raise FileNotFoundError(
                f"Rules file not found: {self._rules_path!r}"
            )
        with open(self._rules_path, "r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
        if not isinstance(data, dict):
            raise RuleValidationError(
                "Expected a YAML mapping at the top level of the rules file."
            )
        return data

    # ── meta ──────────────────────────────────────────────────────────────────

    @property
    def meta(self) -> Dict[str, Any]:
        return dict(self._meta)

    # ── convenience class-level factory ──────────────────────────────────────

    @classmethod
    def from_path(
        cls,
        path: str,
        extra_handlers: Optional[Dict[str, Any]] = None,
    ) -> "KnowledgeBaseLoader":
        return cls(rules_path=path, extra_handlers=extra_handlers)
