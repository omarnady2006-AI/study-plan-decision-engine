"""
core/extensions.py
------------------
ExtensionRegistry — runtime extension point for the inference engine.

Upgrade: CLEAN EXTENSIBILITY LAYER (#9)
----------------------------------------
Provides a centralized, thread-local-safe registry for:

  1. Custom condition operators
     Register any callable as a new condition operator beyond VALID_OPS.
     The engine evaluates custom operators transparently after built-ins.

     Example::

         from expert_system.core.extensions import ExtensionRegistry

         def op_divisible_by(value, cmp) -> bool:
             return isinstance(value, int) and value % cmp == 0

         ExtensionRegistry.register_operator("divisible_by", op_divisible_by)

     Then in YAML::

         - fact: student_id
           op: divisible_by
           value: 3

  2. Custom conflict resolution strategies
     Register Strategy subclasses by name for use in engine factory methods.

  3. Custom rule preprocessors / postprocessors
     Hooks called before/after each rule fires.  Useful for logging,
     auditing, side-effects, or dynamic rule mutation.

Design constraints
------------------
* This module has ZERO imports from models/ or core/ to avoid circular deps.
* All registries are class-level dicts — process-global singletons.
* Thread safety: registration happens at startup, not during inference.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Set, Type

log = logging.getLogger(__name__)

# Type aliases
OperatorFn   = Callable[[Any, Any], bool]   # (fact_value, condition_value) → bool
PreprocessFn = Callable[[Any, Any], None]   # (rule, memory) → None
PostprocessFn = Callable[[Any, Any, dict], None]  # (rule, memory, derived) → None


class ExtensionRegistry:
    """
    Process-global registry for engine extensions.

    All methods are class-level; there is no instance state.
    """

    # ── operator registry ─────────────────────────────────────────────────────
    # Maps operator name → (fact_value, condition_value) → bool
    _operators: Dict[str, OperatorFn] = {}

    # ── strategy registry ─────────────────────────────────────────────────────
    # Maps strategy name → ConflictResolutionStrategy subclass
    _strategies: Dict[str, type] = {}

    # ── hook registry ─────────────────────────────────────────────────────────
    _pre_fire_hooks:  List[PreprocessFn]  = []
    _post_fire_hooks: List[PostprocessFn] = []

    # ── operator API ─────────────────────────────────────────────────────────

    @classmethod
    def register_operator(
        cls,
        name: str,
        fn: OperatorFn,
        *,
        overwrite: bool = False,
    ) -> None:
        """
        Register a custom condition operator.

        Parameters
        ----------
        name      : Operator name used in YAML conditions.
        fn        : Callable (fact_value, condition_value) → bool.
        overwrite : If False (default), raises if name is already registered.
        """
        if not callable(fn):
            raise TypeError(f"Operator {name!r}: fn must be callable.")
        if name in cls._operators and not overwrite:
            raise ValueError(
                f"Operator {name!r} already registered.  "
                f"Pass overwrite=True to replace it."
            )
        cls._operators[name] = fn
        log.debug("Custom operator registered: %r", name)

    @classmethod
    def get_operator(cls, name: str) -> Optional[OperatorFn]:
        """Return the operator function, or None if not registered."""
        return cls._operators.get(name)

    @classmethod
    def has_operator(cls, name: str) -> bool:
        return name in cls._operators

    @classmethod
    def list_operators(cls) -> FrozenSet[str]:
        return frozenset(cls._operators.keys())

    @classmethod
    def unregister_operator(cls, name: str) -> bool:
        """Remove a custom operator.  Returns True if found."""
        return cls._operators.pop(name, None) is not None

    # ── strategy API ──────────────────────────────────────────────────────────

    @classmethod
    def register_strategy(
        cls,
        name: str,
        strategy_class: type,
        *,
        overwrite: bool = False,
    ) -> None:
        """
        Register a custom ConflictResolutionStrategy subclass by name.

        The class can later be instantiated via
        ``ExtensionRegistry.create_strategy(name, **kwargs)``.
        """
        if name in cls._strategies and not overwrite:
            raise ValueError(
                f"Strategy {name!r} already registered.  "
                f"Pass overwrite=True to replace."
            )
        cls._strategies[name] = strategy_class
        log.debug("Custom strategy registered: %r → %s", name, strategy_class.__name__)

    @classmethod
    def get_strategy_class(cls, name: str) -> Optional[type]:
        return cls._strategies.get(name)

    @classmethod
    def create_strategy(cls, name: str, **kwargs: Any) -> Any:
        """
        Instantiate a registered strategy by name.

        Raises KeyError if name is not registered.
        """
        klass = cls._strategies.get(name)
        if klass is None:
            raise KeyError(
                f"Strategy {name!r} not registered.  "
                f"Known strategies: {sorted(cls._strategies)}"
            )
        return klass(**kwargs)

    @classmethod
    def list_strategies(cls) -> FrozenSet[str]:
        return frozenset(cls._strategies.keys())

    # ── hook API ──────────────────────────────────────────────────────────────

    @classmethod
    def register_pre_fire_hook(cls, fn: PreprocessFn) -> None:
        """
        Register a hook called immediately before a rule fires.

        Signature: hook(rule, memory) → None
        """
        if not callable(fn):
            raise TypeError("Pre-fire hook must be callable.")
        cls._pre_fire_hooks.append(fn)

    @classmethod
    def register_post_fire_hook(cls, fn: PostprocessFn) -> None:
        """
        Register a hook called immediately after a rule fires.

        Signature: hook(rule, memory, derived_facts) → None
        """
        if not callable(fn):
            raise TypeError("Post-fire hook must be callable.")
        cls._post_fire_hooks.append(fn)

    @classmethod
    def get_pre_fire_hooks(cls) -> List[PreprocessFn]:
        return list(cls._pre_fire_hooks)

    @classmethod
    def get_post_fire_hooks(cls) -> List[PostprocessFn]:
        return list(cls._post_fire_hooks)

    @classmethod
    def clear_hooks(cls) -> None:
        cls._pre_fire_hooks.clear()
        cls._post_fire_hooks.clear()

    # ── global reset (useful in tests) ────────────────────────────────────────

    @classmethod
    def reset(cls) -> None:
        """
        Clear all custom extensions.

        ⚠  Intended for test teardown — not for production use.
        """
        cls._operators.clear()
        cls._strategies.clear()
        cls._pre_fire_hooks.clear()
        cls._post_fire_hooks.clear()
        log.debug("ExtensionRegistry cleared.")

    # ── introspection ─────────────────────────────────────────────────────────

    @classmethod
    def summary(cls) -> dict:
        return {
            "custom_operators": sorted(cls._operators),
            "custom_strategies": sorted(cls._strategies),
            "pre_fire_hooks": len(cls._pre_fire_hooks),
            "post_fire_hooks": len(cls._post_fire_hooks),
        }

    def __repr__(self) -> str:
        return (
            f"ExtensionRegistry("
            f"operators={len(self._operators)}, "
            f"strategies={len(self._strategies)}, "
            f"hooks={len(self._pre_fire_hooks) + len(self._post_fire_hooks)})"
        )
