"""
Expert System Engine – CLI Entry Point
=======================================
Demonstrates the full pipeline:
  1. Load knowledge base from rules.yaml
  2. Assert user facts into Working Memory
  3. Run Forward Chaining
  4. Run Backward Chaining on a specific goal
  5. Print Explanation (why / why_not / full_report)
  6. Persist session to SQLite and reload it

Run:
    python -m expert_system.main
    python -m expert_system.main --demo stress_level      # backward-chain demo
    python -m expert_system.main --interactive            # interactive CLI
    python -m expert_system.main --session <id>           # replay saved session
"""

from __future__ import annotations

import argparse
import os
import sys
import textwrap
from pathlib import Path

# ---------------------------------------------------------------------------
# Make sure the package root is importable when running as a script
# ---------------------------------------------------------------------------
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from expert_system.core.working_memory import WorkingMemory
from expert_system.knowledge.loader import KnowledgeBaseLoader
from expert_system.explanation.explainer import Explainer
from expert_system.storage.repository import Repository

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_RULES_YAML = Path(__file__).parent / "knowledge" / "rules.yaml"
_DB_PATH    = Path(__file__).parent.parent / "expert_system_sessions.db"

_SEPARATOR  = "─" * 64


def _sep(title: str = "") -> str:
    if title:
        pad = max(0, 64 - len(title) - 2)
        return f"── {title} {'─' * pad}"
    return _SEPARATOR


def _print_facts(memory: WorkingMemory, title: str = "Working Memory") -> None:
    print(f"\n{_sep(title)}")
    facts = memory.get_all_facts()
    if not facts:
        print("  (empty)")
        return
    for name, fact in sorted(facts.items()):
        src   = fact.source[:4].upper()
        conf  = f"{fact.confidence:.0%}"
        val   = repr(fact.value) if isinstance(fact.value, str) else fact.value
        print(f"  [{src}  {conf}]  {name:<35s} = {val}")


def _build_engine(memory: WorkingMemory):
    loader = KnowledgeBaseLoader(_RULES_YAML)
    return loader.build_engine(memory)


# ---------------------------------------------------------------------------
# Default demo scenario
# ---------------------------------------------------------------------------

DEFAULT_INPUT_FACTS = {
    "student_name":           "Alice",
    "subjects":               ["Mathematics", "Physics", "Chemistry", "Biology", "History"],
    "num_subjects":           5,
    "days_until_exam":        8,
    "hours_per_day":          4,
    "subject_difficulties":   {
        "Mathematics": "hard",
        "Physics":     "medium",
        "Chemistry":   "easy",
        "Biology":     "hard",
        "History":     "medium",
    },
    "learning_style":         "Visual",
}


def run_demo(goal_fact: str = "stress_level", save: bool = True) -> None:
    """Full forward + backward chaining demo."""

    print(f"\n{'═' * 64}")
    print("  EXPERT SYSTEM ENGINE  –  Study Plan Advisor")
    print(f"{'═' * 64}")

    # ── 1. Initialise ---------------------------------------------------------
    memory  = WorkingMemory()

    for name, value in DEFAULT_INPUT_FACTS.items():
        memory.assert_fact(name, value, source="user", confidence=1.0)

    engine  = _build_engine(memory)
    rules   = {r.id: r for r in engine._rules}       # for explainer

    _print_facts(memory, "Initial Facts (user input)")

    # ── 2. Forward Chaining ---------------------------------------------------
    print(f"\n{_sep('Forward Chaining')}")
    fc_trace = engine.forward_chain()
    print(f"  Cycles run : {fc_trace.total_cycles()}")
    print(f"  Rules fired: {len(fc_trace.get_fired_rule_ids())}")
    print(f"  New facts  : {len(fc_trace.all_derived_facts())}")

    _print_facts(memory, "Working Memory after Forward Chain")

    # ── 3. Backward Chaining --------------------------------------------------
    print(f"\n{_sep(f'Backward Chaining  →  goal: {goal_fact!r}')}")
    proved, bc_trace = engine.backward_chain(goal_fact, commit=True)
    status = "✓ PROVED" if proved else "✗ UNPROVABLE"
    goal_fact_obj = memory.get_fact(goal_fact)
    goal_val      = goal_fact_obj.value if goal_fact_obj else "(not in memory)"
    print(f"  Result : {status}")
    print(f"  Value  : {goal_val}")
    print(f"  Steps  : {len(bc_trace.get_entries())}")

    # ── 4. Explanation --------------------------------------------------------
    explainer = Explainer(list(rules.values()), engine._rule_engine)

    print(f"\n{_sep('WHY  –  ' + goal_fact)}")
    why_text = explainer.why(goal_fact, fc_trace, memory)
    print(textwrap.indent(why_text, "  "))

    # Show a WHY-NOT for a rule that likely did NOT fire
    print(f"\n{_sep('WHY NOT  –  plan_type = Intensive')}")
    wn_text = explainer.why_not("plan_type", memory, expected_value="Intensive")
    print(textwrap.indent(wn_text, "  "))

    print(f"\n{_sep('Full Report')}")
    report = explainer.full_report(fc_trace, memory)
    print(textwrap.indent(report, "  "))

    # ── 5. Persist & reload ---------------------------------------------------
    if save:
        repo       = Repository(str(_DB_PATH))
        session_id = repo.save_session(
            domain   = "study_plan",
            memory   = memory,
            trace    = fc_trace,
            metadata = {"student": DEFAULT_INPUT_FACTS["student_name"],
                        "goal":    goal_fact},
        )
        print(f"\n{_sep('Session Saved')}")
        print(f"  Session ID : {session_id}")
        print(f"  Database   : {_DB_PATH}")

        # Reload and verify
        sessions = repo.list_sessions()
        latest   = next((s for s in sessions if s["id"] == session_id), None)
        if latest:
            print(f"  Domain     : {latest['domain']}")
            print(f"  Facts saved: {latest['fact_count']}")
            print(f"  Trace saved: {latest['trace_count']}")

    print(f"\n{'═' * 64}\n")


# ---------------------------------------------------------------------------
# Interactive CLI
# ---------------------------------------------------------------------------

def run_interactive() -> None:
    """Simple interactive session: user enters facts one by one."""

    print(f"\n{'═' * 64}")
    print("  EXPERT SYSTEM ENGINE  –  Interactive Mode")
    print(f"{'═' * 64}")
    print("  Enter facts as  name = value  (blank line to run).")
    print("  Type 'quit' to exit.\n")

    memory = WorkingMemory()

    print("  Suggested facts:")
    print("    num_subjects        (int, e.g. 4)")
    print("    days_until_exam     (int, e.g. 14)")
    print("    hours_per_day       (int, e.g. 5)")
    print("    subject_difficulties (list, e.g. easy,hard,medium)")
    print("    learning_style      (e.g. Visual / Reading / Practice)\n")

    while True:
        try:
            line = input("  fact> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n  (interrupted)")
            break

        if line.lower() in ("quit", "exit", "q"):
            break

        if line == "":
            if not memory.snapshot():
                print("  No facts entered yet.\n")
                continue
            break

        if "=" not in line:
            print("  Format:  name = value")
            continue

        name, _, raw = line.partition("=")
        name = name.strip()
        raw  = raw.strip()

        # Basic type coercion
        if raw.startswith("[") or "," in raw:
            value = [v.strip() for v in raw.strip("[]").split(",")]
        elif raw.isdigit():
            value = int(raw)
        elif raw.replace(".", "").isdigit():
            value = float(raw)
        elif raw.lower() in ("true", "yes"):
            value = True
        elif raw.lower() in ("false", "no"):
            value = False
        else:
            value = raw

        memory.assert_fact(name, value, source="user", confidence=1.0)
        print(f"  ✓ {name} = {value!r}")

    if not memory.snapshot():
        print("  Nothing to run.\n")
        return

    print(f"\n{_sep('Running Forward Chaining …')}")
    engine  = _build_engine(memory)
    rules   = {r.id: r for r in engine._rules}
    fc_trace = engine.forward_chain()
    print(f"  Rules fired: {len(fc_trace.get_fired_rule_ids())}")

    _print_facts(memory, "Results")

    explainer = Explainer(list(rules.values()), engine._rule_engine)
    print(f"\n{_sep('Full Report')}")
    print(textwrap.indent(explainer.full_report(fc_trace, memory), "  "))

    print()


# ---------------------------------------------------------------------------
# Replay a saved session
# ---------------------------------------------------------------------------

def run_session_replay(session_id: int) -> None:
    """Load and display a previously saved session."""

    repo = Repository(str(_DB_PATH))

    print(f"\n{_sep(f'Session {session_id} – Facts')}")
    facts = repo.get_session_facts(session_id)
    if not facts:
        print(f"  Session {session_id} not found or has no facts.")
        return
    for f in sorted(facts, key=lambda x: x["name"]):
        print(f"  [{f['source'][:4].upper()}]  {f['name']:<35s} = {f['value']}")

    print(f"\n{_sep(f'Session {session_id} – Trace')}")
    entries = repo.get_session_trace(session_id)
    if not entries:
        print("  (no trace entries)")
    else:
        for e in entries:
            print(f"  cycle={e['cycle']}  rule={e['rule_id']:<35s}  derived={e['derived_facts']}")

    print()


# ---------------------------------------------------------------------------
# List all sessions
# ---------------------------------------------------------------------------

def run_list_sessions() -> None:
    repo = Repository(str(_DB_PATH))
    sessions = repo.list_sessions()
    if not sessions:
        print("\n  No sessions found.\n")
        return
    print(f"\n{_sep('Saved Sessions')}")
    print(f"  {'ID':<6} {'Domain':<20} {'Facts':<7} {'Trace':<7} {'Created'}")
    print(f"  {'──':<6} {'──────':<20} {'─────':<7} {'─────':<7} {'───────'}")
    for s in sessions:
        print(f"  {s['id']:<6} {s['domain']:<20} {s['fact_count']:<7} "
              f"{s['trace_count']:<7} {s['created_at'][:19]}")
    print()


# ---------------------------------------------------------------------------
# Argument parsing + dispatch
# ---------------------------------------------------------------------------

def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog        = "python -m expert_system.main",
        description = "Expert System Engine – Study Plan Advisor",
        formatter_class = argparse.RawDescriptionHelpFormatter,
        epilog = textwrap.dedent("""\
            Examples:
              python -m expert_system.main
              python -m expert_system.main --demo plan_type
              python -m expert_system.main --interactive
              python -m expert_system.main --list-sessions
              python -m expert_system.main --session 1
        """),
    )
    p.add_argument(
        "--demo", metavar="GOAL", nargs="?", const="stress_level",
        help="Run the built-in demo scenario, backward-chaining on GOAL "
             "(default: stress_level)",
    )
    p.add_argument(
        "--interactive", action="store_true",
        help="Enter facts interactively and run the engine",
    )
    p.add_argument(
        "--session", metavar="ID", type=int,
        help="Replay a saved session by numeric ID",
    )
    p.add_argument(
        "--list-sessions", action="store_true",
        help="List all saved sessions",
    )
    p.add_argument(
        "--no-save", action="store_true",
        help="Do not persist the demo session to the database",
    )
    return p.parse_args()


def main() -> None:
    args = _parse_args()

    if args.list_sessions:
        run_list_sessions()

    elif args.session is not None:
        run_session_replay(args.session)

    elif args.interactive:
        run_interactive()

    else:
        # Default: run demo (--demo with optional GOAL)
        goal = args.demo if args.demo else "stress_level"
        run_demo(goal_fact=goal, save=not args.no_save)


if __name__ == "__main__":
    main()
