"""
models/fact.py
--------------
Fact — the atomic unit of knowledge in the working memory.

Refactored from: ES_original/facts.py
  - Original used a monolithic StudentFacts class with hardcoded attributes
    and flat attribute access.  Now a clean, typed, immutable-friendly Fact
    object that can represent ANY domain.

Each Fact carries:
  • name       – the fact identifier (string key)
  • value      – the payload (any JSON-serialisable Python value)
  • confidence – a [0.0, 1.0] certainty weight (default 1.0)
  • source     – how the fact entered working memory
                 ("user" | "inferred" | "default" | "system")
  • timestamp  – when the fact was last asserted
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

# ── valid source identifiers ────────────────────────────────────────────────
FACT_SOURCES = frozenset({"user", "inferred", "default", "system"})


@dataclass
class Fact:
    """A single, named piece of knowledge held in working memory."""

    name: str
    value: Any
    confidence: float = 1.0
    source: str = "user"
    timestamp: datetime = field(default_factory=datetime.now, compare=False)

    # ── validation ──────────────────────────────────────────────────────────
    def __post_init__(self) -> None:
        if not self.name or not isinstance(self.name, str):
            raise ValueError("Fact.name must be a non-empty string.")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(
                f"Fact.confidence must be in [0.0, 1.0], got {self.confidence!r}."
            )
        if self.source not in FACT_SOURCES:
            raise ValueError(
                f"Fact.source must be one of {FACT_SOURCES!r}, got {self.source!r}."
            )

    # ── convenience ─────────────────────────────────────────────────────────
    def is_user_supplied(self) -> bool:
        return self.source == "user"

    def is_inferred(self) -> bool:
        return self.source == "inferred"

    def with_value(self, new_value: Any) -> "Fact":
        """Return a new Fact with an updated value (keeps all other fields)."""
        return Fact(
            name=self.name,
            value=new_value,
            confidence=self.confidence,
            source=self.source,
        )

    # ── serialisation ───────────────────────────────────────────────────────
    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "value": self.value,
            "confidence": self.confidence,
            "source": self.source,
            "timestamp": self.timestamp.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Fact":
        ts = data.get("timestamp")
        return cls(
            name=data["name"],
            value=data["value"],
            confidence=float(data.get("confidence", 1.0)),
            source=data.get("source", "user"),
            timestamp=datetime.fromisoformat(ts) if ts else datetime.now(),
        )

    # ── dunder ──────────────────────────────────────────────────────────────
    def __repr__(self) -> str:
        return (
            f"Fact({self.name}={self.value!r}, "
            f"conf={self.confidence:.2f}, src={self.source!r})"
        )
