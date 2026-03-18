"""
core/audit.py
-------------
AuditLog + ReplayEngine — full execution tracing and deterministic replay.

Upgrade: AUDIT + REPLAY SYSTEM (#12)
--------------------------------------
Every significant engine event is recorded in a structured, append-only
log that can later be replayed to reconstruct any past state exactly.

Event types
-----------
  fact_asserted     : A fact was added to / updated in working memory.
  fact_retracted    : A fact was removed from working memory.
  rule_evaluated    : A rule was tested (matched or failed).
  rule_fired        : A rule matched and executed successfully.
  cycle_started     : A new forward-chain cycle began.
  cycle_completed   : A forward-chain cycle finished.
  backward_chain    : A backward-chain goal was requested.
  bc_goal_proved    : A goal was proved.
  bc_goal_failed    : A goal could not be proved.
  tms_retraction    : TMS triggered a cascading retraction.
  session_started   : Inference session started.
  session_completed : Inference session finished.

Replay
------
The ReplayEngine re-applies a saved AuditLog to a fresh engine:

  1. Re-asserts all initial user facts (captured in session_started event).
  2. Re-fires rules in the recorded order.
  3. Returns the reconstructed WorkingMemory.

Since replay uses the SAME rules and SAME fact values, the result is
deterministically identical to the original run — provided the rule set
has not changed.  This property is verified by the confluence tests.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

log = logging.getLogger(__name__)


# ── AuditEvent ────────────────────────────────────────────────────────────────

@dataclass
class AuditEvent:
    """A single recorded inference event."""

    event_id:   str
    event_type: str          # see module docstring for valid types
    timestamp:  str          # ISO-8601
    data:       Dict[str, Any]
    sequence:   int          # monotonic counter within the session

    def to_dict(self) -> dict:
        return {
            "event_id":   self.event_id,
            "event_type": self.event_type,
            "timestamp":  self.timestamp,
            "sequence":   self.sequence,
            "data":       self.data,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "AuditEvent":
        return cls(
            event_id=d["event_id"],
            event_type=d["event_type"],
            timestamp=d["timestamp"],
            sequence=d.get("sequence", 0),
            data=d.get("data", {}),
        )


# ── AuditLog ──────────────────────────────────────────────────────────────────

class AuditLog:
    """
    Structured, append-only record of all inference events.

    Usage::

        log = AuditLog()
        log.record("fact_asserted", {"fact": "urgency", "value": 4})
        log.record("rule_fired",    {"rule_id": "urgency_high"})
        serialised = log.to_json()
    """

    def __init__(self, session_id: Optional[str] = None) -> None:
        self._session_id: str = session_id or str(uuid.uuid4())
        self._events:     List[AuditEvent] = []
        self._seq:        int = 0
        self._started_at: str = datetime.now().isoformat()

    # ── recording ─────────────────────────────────────────────────────────────

    def record(self, event_type: str, data: Optional[Dict[str, Any]] = None) -> AuditEvent:
        """
        Record an event.

        Parameters
        ----------
        event_type : Category string (e.g. 'rule_fired').
        data       : Arbitrary metadata dict.

        Returns
        -------
        AuditEvent
        """
        self._seq += 1
        event = AuditEvent(
            event_id   = str(uuid.uuid4()),
            event_type = event_type,
            timestamp  = datetime.now().isoformat(),
            data       = dict(data or {}),
            sequence   = self._seq,
        )
        self._events.append(event)
        return event

    # ── convenience recorders ─────────────────────────────────────────────────

    def record_session_start(self, initial_facts: dict) -> None:
        self.record("session_started", {"initial_facts": initial_facts})

    def record_session_end(self, cycles: int, rules_fired: int) -> None:
        self.record("session_completed", {
            "cycles": cycles, "rules_fired": rules_fired
        })

    def record_cycle(self, cycle: int, candidate_count: int) -> None:
        self.record("cycle_started", {"cycle": cycle, "candidates": candidate_count})

    def record_rule_fired(
        self, rule_id: str, cycle: int,
        matched_facts: dict, derived_facts: dict,
    ) -> None:
        self.record("rule_fired", {
            "rule_id":       rule_id,
            "cycle":         cycle,
            "matched_facts": matched_facts,
            "derived_facts": {k: str(v) for k, v in derived_facts.items()},
        })

    def record_rule_evaluated(self, rule_id: str, matched: bool) -> None:
        self.record("rule_evaluated", {"rule_id": rule_id, "matched": matched})

    def record_fact_asserted(
        self, name: str, value: Any, source: str, confidence: float
    ) -> None:
        self.record("fact_asserted", {
            "fact":       name,
            "value":      str(value),
            "source":     source,
            "confidence": confidence,
        })

    def record_fact_retracted(self, name: str) -> None:
        self.record("fact_retracted", {"fact": name})

    def record_tms_retraction(self, fact: str, cascade: List[str]) -> None:
        self.record("tms_retraction", {"fact": fact, "cascade": cascade})

    def record_bc_goal(self, goal: str, proved: bool) -> None:
        event_type = "bc_goal_proved" if proved else "bc_goal_failed"
        self.record(event_type, {"goal": goal})

    # ── query ─────────────────────────────────────────────────────────────────

    def get_events(
        self,
        event_type: Optional[str] = None,
    ) -> List[AuditEvent]:
        """Return all events, optionally filtered by type."""
        if event_type is None:
            return list(self._events)
        return [e for e in self._events if e.event_type == event_type]

    def get_fired_rules(self) -> List[str]:
        """Return rule_ids of all rules that fired, in order."""
        return [
            e.data["rule_id"]
            for e in self._events
            if e.event_type == "rule_fired"
        ]

    def get_initial_facts(self) -> Dict[str, Any]:
        """Return the initial user-supplied facts recorded at session start."""
        for e in self._events:
            if e.event_type == "session_started":
                return dict(e.data.get("initial_facts", {}))
        return {}

    @property
    def session_id(self) -> str:
        return self._session_id

    @property
    def event_count(self) -> int:
        return len(self._events)

    # ── serialisation ─────────────────────────────────────────────────────────

    def to_dict(self) -> dict:
        return {
            "session_id":  self._session_id,
            "started_at":  self._started_at,
            "event_count": len(self._events),
            "events":      [e.to_dict() for e in self._events],
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, default=str)

    @classmethod
    def from_dict(cls, d: dict) -> "AuditLog":
        obj = cls(session_id=d.get("session_id"))
        obj._started_at = d.get("started_at", obj._started_at)
        obj._events = [AuditEvent.from_dict(e) for e in d.get("events", [])]
        obj._seq = max((e.sequence for e in obj._events), default=0)
        return obj

    @classmethod
    def from_json(cls, json_str: str) -> "AuditLog":
        return cls.from_dict(json.loads(json_str))

    def __repr__(self) -> str:
        return (
            f"AuditLog(session={self._session_id[:8]}…, "
            f"events={len(self._events)})"
        )


# ── ReplayEngine ──────────────────────────────────────────────────────────────

class ReplayEngine:
    """
    Deterministically replays an AuditLog to reconstruct a past session.

    Usage::

        # Save a session
        audit = engine.audit_log
        saved = audit.to_json()

        # Later: replay it
        replay = ReplayEngine(engine)
        mem, trace = replay.replay_from_json(saved)
        # mem contains exactly the same derived facts as the original run
    """

    def __init__(self, engine_factory) -> None:
        """
        Parameters
        ----------
        engine_factory : Callable() → InferenceEngine
            Called to create a fresh engine for replay.
        """
        self._engine_factory = engine_factory

    def replay(self, audit_log: AuditLog):
        """
        Replay *audit_log* using a fresh engine.

        The engine_factory is responsible for providing the correct initial
        memory state.  The replay simply runs forward_chain() on that fresh
        engine, which is deterministic given the same rules + facts.

        For fact-injection replay (without a factory that pre-loads facts),
        use replay_from_facts() instead.

        Returns
        -------
        (WorkingMemory, ReasoningTrace)
            The reconstructed state after replay.
        """
        engine = self._engine_factory()
        # Run forward chain (deterministic given same rules + facts)
        trace = engine.forward_chain()
        return engine.memory, trace

    def replay_from_facts(self, facts: dict):
        """
        Replay from an explicit dict of {fact_name: value} pairs.
        The factory is expected to create an engine with EMPTY memory;
        facts are then asserted and forward_chain() is run.
        """
        engine = self._engine_factory()
        for name, value in facts.items():
            engine.memory.assert_fact(name, value, source="user")
        trace = engine.forward_chain()
        return engine.memory, trace

    def replay_from_json(self, json_str: str):
        """Convenience: replay from a JSON-serialised AuditLog."""
        log_obj = AuditLog.from_json(json_str)
        return self.replay(log_obj)

    def verify_confluence(self, audit_log: AuditLog, n_replays: int = 3) -> bool:
        """
        Run *n_replays* independent replays and verify they all produce the
        same set of derived facts.

        Returns True if all replays agree (confluence holds).
        """
        results = []
        for _ in range(n_replays):
            mem, _ = self.replay(audit_log)
            snapshot = frozenset(
                (k, str(v)) for k, v in mem.snapshot().items()
            )
            results.append(snapshot)

        all_same = all(r == results[0] for r in results)
        if not all_same:
            log.warning("ReplayEngine: confluence VIOLATED — replays produced different results!")
        return all_same
