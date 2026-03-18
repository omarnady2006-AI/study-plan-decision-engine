"""
storage/repository.py
---------------------
Repository — persistent storage for inference sessions and results.

Refactored from: ES_original/db.py  (Database class)
  - Original: pure in-memory dict storage.  Data lost on restart.
    Domain-specific (users, study plans only).
  - New design: SQLite-backed, domain-independent repository that stores:
      • Sessions  — each inference run
      • Facts     — all facts (user-supplied + inferred) per session
      • TraceEntries — every rule firing per session

The Repository also re-exposes the original user/plan API surface so the
existing UI can connect without modification during migration.

Schema
------
sessions(id, domain, created_at, metadata_json)
session_facts(id, session_id, name, value_json, confidence, source, timestamp)
trace_entries(id, session_id, step, cycle, rule_id, rule_description,
              matched_facts_json, derived_facts_json, timestamp)
users(id, username, email, password_hash)
study_plans(id, user_id, session_id, plan_json, created_at)
"""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from ..models.fact import Fact
from ..core.working_memory import WorkingMemory
from ..explanation.trace import ReasoningTrace

log = logging.getLogger(__name__)

# ── Schema DDL ────────────────────────────────────────────────────────────────

_SCHEMA_SQL = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    domain      TEXT    NOT NULL DEFAULT 'unknown',
    created_at  TEXT    NOT NULL,
    metadata    TEXT    NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS session_facts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    name        TEXT    NOT NULL,
    value_json  TEXT    NOT NULL,
    confidence  REAL    NOT NULL DEFAULT 1.0,
    source      TEXT    NOT NULL DEFAULT 'user',
    timestamp   TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS trace_entries (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id          INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    step                INTEGER NOT NULL,
    cycle               INTEGER NOT NULL,
    rule_id             TEXT    NOT NULL,
    rule_description    TEXT    NOT NULL DEFAULT '',
    matched_facts_json  TEXT    NOT NULL DEFAULT '{}',
    derived_facts_json  TEXT    NOT NULL DEFAULT '{}',
    timestamp           TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT    NOT NULL,
    email         TEXT    NOT NULL UNIQUE,
    password_hash TEXT    NOT NULL,
    created_at    TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS study_plans (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id),
    session_id  INTEGER REFERENCES sessions(id),
    plan_json   TEXT    NOT NULL,
    created_at  TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_session_facts_session
    ON session_facts(session_id);
CREATE INDEX IF NOT EXISTS idx_trace_session
    ON trace_entries(session_id);
CREATE INDEX IF NOT EXISTS idx_study_plans_user
    ON study_plans(user_id);
"""


# ── Repository ────────────────────────────────────────────────────────────────

class Repository:
    """
    SQLite-backed repository for the expert system.

    Usage::

        repo = Repository("expert_system.db")

        # Save a full inference result
        session_id = repo.save_session(
            domain="study_plan",
            memory=working_memory,
            trace=reasoning_trace,
            metadata={"user_id": 42},
        )

        # Retrieve later
        facts = repo.get_session_facts(session_id)
    """

    def __init__(self, db_path: str = "expert_system.db") -> None:
        self._db_path = str(db_path)
        self._init_db()
        log.info("Repository initialised at %r.", self._db_path)

    # ── connection management ─────────────────────────────────────────────────

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA_SQL)

    # ─────────────────────────────────────────────────────────────────────────
    # SESSIONS
    # ─────────────────────────────────────────────────────────────────────────

    def save_session(
        self,
        domain: str,
        memory: WorkingMemory,
        trace: ReasoningTrace,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> int:
        """
        Persist a complete inference session (facts + trace).

        Returns the new session ID.
        """
        now = datetime.now().isoformat()
        meta_json = json.dumps(metadata or {})

        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO sessions (domain, created_at, metadata) VALUES (?, ?, ?)",
                (domain, now, meta_json),
            )
            session_id = cur.lastrowid

            # Persist all facts
            for fact in memory:
                conn.execute(
                    "INSERT INTO session_facts "
                    "(session_id, name, value_json, confidence, source, timestamp) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        session_id,
                        fact.name,
                        json.dumps(fact.value),
                        fact.confidence,
                        fact.source,
                        fact.timestamp.isoformat(),
                    ),
                )

            # Persist trace entries
            for entry in trace.get_entries():
                conn.execute(
                    "INSERT INTO trace_entries "
                    "(session_id, step, cycle, rule_id, rule_description, "
                    " matched_facts_json, derived_facts_json, timestamp) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        session_id,
                        entry.step,
                        entry.cycle,
                        entry.rule_id,
                        entry.rule_description,
                        json.dumps(entry.matched_facts),
                        json.dumps(entry.derived_facts),
                        entry.timestamp.isoformat(),
                    ),
                )

        log.info("Session %d saved (%s).", session_id, domain)
        return session_id

    def get_session_facts(self, session_id: int) -> List[Fact]:
        """Retrieve all facts stored in a session."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM session_facts WHERE session_id = ? ORDER BY id",
                (session_id,),
            ).fetchall()

        facts = []
        for row in rows:
            facts.append(
                Fact(
                    name=row["name"],
                    value=json.loads(row["value_json"]),
                    confidence=row["confidence"],
                    source=row["source"],
                    timestamp=datetime.fromisoformat(row["timestamp"]),
                )
            )
        return facts

    def get_session_trace(self, session_id: int) -> List[Dict[str, Any]]:
        """Retrieve all trace entries for a session."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trace_entries WHERE session_id = ? ORDER BY step",
                (session_id,),
            ).fetchall()

        return [
            {
                "step": row["step"],
                "cycle": row["cycle"],
                "rule_id": row["rule_id"],
                "rule_description": row["rule_description"],
                "matched_facts": json.loads(row["matched_facts_json"]),
                "derived_facts": json.loads(row["derived_facts_json"]),
                "timestamp": row["timestamp"],
            }
            for row in rows
        ]

    def list_sessions(
        self,
        domain: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """List recent sessions, optionally filtered by domain."""
        query = "SELECT * FROM sessions"
        params: list = []
        if domain:
            query += " WHERE domain = ?"
            params.append(domain)
        query += " ORDER BY id DESC LIMIT ?"
        params.append(limit)

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()

        return [
            {
                "id": row["id"],
                "domain": row["domain"],
                "created_at": row["created_at"],
                "metadata": json.loads(row["metadata"]),
            }
            for row in rows
        ]

    def delete_session(self, session_id: int) -> bool:
        """Delete a session and all its associated data (cascade)."""
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM sessions WHERE id = ?", (session_id,)
            )
        return cur.rowcount > 0

    # ─────────────────────────────────────────────────────────────────────────
    # USER / PLAN API  (backward-compatible with original db.py)
    # ─────────────────────────────────────────────────────────────────────────

    def create_user(
        self, username: str, email: str, password: str
    ) -> Optional[Dict[str, Any]]:
        """Create a user account.  Returns user dict or None if email exists."""
        import hashlib
        password_hash = hashlib.sha256(password.encode()).hexdigest()
        try:
            with self._connect() as conn:
                cur = conn.execute(
                    "INSERT INTO users (username, email, password_hash, created_at) "
                    "VALUES (?, ?, ?, ?)",
                    (username, email, password_hash, datetime.now().isoformat()),
                )
                return {"id": cur.lastrowid, "username": username, "email": email}
        except sqlite3.IntegrityError:
            return None

    def login_user(self, email: str, password: str) -> Optional[Dict[str, Any]]:
        """Authenticate a user.  Returns user dict or None."""
        import hashlib
        password_hash = hashlib.sha256(password.encode()).hexdigest()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, username, email FROM users "
                "WHERE email = ? AND password_hash = ?",
                (email, password_hash),
            ).fetchone()
        if row:
            return {"id": row["id"], "username": row["username"], "email": row["email"]}
        return None

    def save_study_plan(
        self,
        user_id: int,
        plan_data: Dict[str, Any],
        session_id: Optional[int] = None,
    ) -> int:
        """Save a study plan for a user.  Returns plan ID."""
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO study_plans (user_id, session_id, plan_json, created_at) "
                "VALUES (?, ?, ?, ?)",
                (user_id, session_id, json.dumps(plan_data, default=str),
                 datetime.now().isoformat()),
            )
            return cur.lastrowid

    def get_user_plans(self, user_id: int) -> List[Dict[str, Any]]:
        """Return summary list of all study plans for a user."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, plan_json, created_at FROM study_plans "
                "WHERE user_id = ? ORDER BY id DESC",
                (user_id,),
            ).fetchall()

        results = []
        for row in rows:
            plan = json.loads(row["plan_json"])
            results.append(
                {
                    "id": row["id"],
                    "plan_date": plan.get("plan_date", row["created_at"][:10]),
                    "total_hours": plan.get("total_hours", 0),
                    "subjects_count": plan.get("subjects_count", 0),
                    "urgency": plan.get("conclusions", {}).get("urgency", 0),
                    "plan_type": plan.get("conclusions", {}).get("plan_type", "Unknown"),
                    "rules_fired": len(plan.get("rules_applied", [])),
                }
            )
        return results

    def get_plan_details(self, plan_id: int) -> Optional[Dict[str, Any]]:
        """Return full plan dict for a given plan ID."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT plan_json FROM study_plans WHERE id = ?", (plan_id,)
            ).fetchone()
        if row:
            return json.loads(row["plan_json"])
        return None

    def get_latest_plan(self, user_id: int) -> Optional[Dict[str, Any]]:
        """Return the most recently saved plan for a user."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT plan_json FROM study_plans "
                "WHERE user_id = ? ORDER BY id DESC LIMIT 1",
                (user_id,),
            ).fetchone()
        if row:
            return json.loads(row["plan_json"])
        return None

    def get_user_by_id(self, user_id: int) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, username, email FROM users WHERE id = ?", (user_id,)
            ).fetchone()
        if row:
            return {"id": row["id"], "username": row["username"], "email": row["email"]}
        return None

    # ── maintenance ───────────────────────────────────────────────────────────

    def vacuum(self) -> None:
        """Reclaim unused space (runs VACUUM)."""
        with self._connect() as conn:
            conn.execute("VACUUM;")

    def __repr__(self) -> str:
        return f"Repository(db={self._db_path!r})"
