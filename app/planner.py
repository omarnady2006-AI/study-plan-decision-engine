"""
app/planner.py
--------------
StudyPlanner — the authoritative bridge between the UI and the
advanced Rule-Based Expert System Engine.

Architecture
------------
                 ┌─────────────────────────────────┐
                 │           UI Layer              │
                 │  ui_dashboard  / ui_login       │
                 └──────────────┬──────────────────┘
                                │ dict (user_input)
                 ┌──────────────▼──────────────────┐
                 │         StudyPlanner            │  ← you are here
                 │  app/planner.py                 │
                 │  ┌────────────────────────────┐ │
                 │  │ app/interface.py           │ │  ← data contracts
                 │  │ build_facts()              │ │
                 │  │ extract_plan()             │ │
                 │  └────────────────────────────┘ │
                 └──────────────┬──────────────────┘
                                │ WorkingMemory
                 ┌──────────────▼──────────────────┐
                 │     Expert System Engine        │
                 │  InferenceEngine                │
                 │  TMS · Rete · Scoring · Audit   │
                 │  KnowledgeBaseLoader            │
                 │  expert_system/knowledge/       │
                 │     rules.yaml                  │
                 │  knowledge/study_rules.yaml     │
                 └─────────────────────────────────┘

API contract
------------
The UI calls ONE public method:

    planner = StudyPlanner()
    plan    = planner.generate_study_plan(user_input: dict) -> dict

The returned dict contains EVERY field that ui_dashboard.py reads.
No legacy logic files (rules.py / inference_engine.py / facts.py) are
used anywhere in this class.

Drop-in compatibility
---------------------
The DashboardWindow instantiates:

    self.engine = InferenceEngine()     # OLD
    self.engine = StudyPlanner()        # NEW (same interface)

Both expose `generate_study_plan(user_input)`, so only ONE import line
in ui_dashboard.py changes.
"""

from __future__ import annotations

import logging
import sys
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

# Ensure the project root (parent of 'app/') is on sys.path so that
# both 'expert_system' and 'knowledge' packages resolve correctly.
_APP_DIR  = Path(__file__).parent
_PROJ_DIR = _APP_DIR.parent
if str(_PROJ_DIR) not in sys.path:
    sys.path.insert(0, str(_PROJ_DIR))

from expert_system.core.working_memory   import WorkingMemory
from expert_system.core.rule_engine      import RuleEngine
from expert_system.core.inference_engine import InferenceEngine
from expert_system.core.normalizer       import RuleNormalizer
from expert_system.core.uncertainty      import ConfidenceStrategy
from expert_system.knowledge.loader      import KnowledgeBaseLoader
from expert_system.knowledge.handlers    import HANDLER_REGISTRY
from expert_system.models.rule           import Rule, RuleCondition, RuleAction

from app.interface import build_facts, extract_plan, PlanDict

log = logging.getLogger(__name__)


class StudyPlanner:
    """
    High-level planning interface powered by the expert system engine.

    Lifecycle
    ---------
    1. __init__: loads and normalises the knowledge base once.
    2. generate_study_plan: called per user request.
       a. Converts UI input → engine facts
       b. Asserts facts into a fresh WorkingMemory
       c. Runs forward_chain() to fixpoint
       d. Extracts and returns the structured plan dict

    Thread safety
    -------------
    Each call to generate_study_plan() creates a completely isolated
    WorkingMemory + InferenceEngine instance, so the planner is safe to
    call concurrently (though the UI is single-threaded).
    """

    def __init__(self) -> None:
        # Load and normalise rules ONCE at startup
        self._loader     = KnowledgeBaseLoader()
        self._normalizer = RuleNormalizer(
            sort_conditions=True,
            remove_duplicates=True,
            normalize_values=True,
        )
        # Pre-build a reference engine to extract the normalised rule list;
        # each generate_study_plan() call clones this list into a fresh engine.
        _ref_mem = WorkingMemory()
        _ref_mem.load_facts(
            {"days_until_exam": 14, "hours_per_day": 4.0,
             "subjects": ["Math"], "subject_difficulties": {"Math": "medium"},
             "learning_style": "Visual", "education_level": "University"},
            source="user",
        )
        _ref_engine    = self._loader.build_engine(_ref_mem)
        self._base_rules: List[Rule] = self._normalizer.normalize(_ref_engine.rules)
        log.info(
            "StudyPlanner: %d rules loaded and normalised.",
            len(self._base_rules),
        )

    # ── main public API ───────────────────────────────────────────────────────

    def generate_study_plan(self, user_input: Dict[str, Any]) -> PlanDict:
        """
        Generate a fully structured study plan from raw UI inputs.

        Parameters
        ----------
        user_input : dict with keys:
            days_until_exam       int
            hours_per_day         float
            subjects              list[str]
            subject_difficulties  dict[str, str]  ('easy'/'medium'/'hard')
            learning_style        str  ('Visual'/'Reading'/'Practice'/'Mixed')
            education_level       str  (optional, default 'University')

        Returns
        -------
        dict — the complete plan dict as expected by ui_dashboard.py.

        Raises
        ------
        ValueError  if user_input fails validation (propagated from interface).
        """
        # ── 1. Convert UI input → validated engine facts ──────────────────────
        facts = build_facts(user_input)
        log.debug("StudyPlanner: facts built → %s", list(facts.keys()))

        # ── 2. Assert facts into a fresh, isolated WorkingMemory ──────────────
        memory = WorkingMemory()
        memory.load_facts(facts, source="user")

        # ── 3. Build engine with pre-normalised rules ─────────────────────────
        rule_engine = RuleEngine(handlers=HANDLER_REGISTRY)
        engine      = InferenceEngine(
            rules=list(self._base_rules),   # shallow copy — rules are immutable
            memory=memory,
            rule_engine=rule_engine,
        )
        # Use MIN confidence strategy: conservative uncertainty propagation
        engine.set_confidence_strategy(ConfidenceStrategy.MIN)

        # ── 4. Run forward-chain inference to fixpoint ────────────────────────
        trace = engine.forward_chain()
        log.debug(
            "StudyPlanner: inference complete in %d cycle(s), %d rule(s) fired.",
            engine.get_metrics().cycles,
            engine.get_metrics().rules_fired,
        )

        # ── 5. Extract and return the structured plan ─────────────────────────
        plan = extract_plan(memory, trace, facts)
        log.info(
            "StudyPlanner: plan generated — urgency=%d, plan_type=%s, "
            "rules_fired=%d, confidence=%d%%",
            plan["conclusions"]["urgency"],
            plan["conclusions"]["plan_type"],
            len(plan["rules_applied"]),
            plan["conclusions"]["confidence_score"],
        )
        return plan

    # ── diagnostics ───────────────────────────────────────────────────────────

    def analyze(self) -> dict:
        """
        Run static analysis on the knowledge base.
        Returns a summary dict (see KnowledgeBaseAnalyzer.to_dict()).
        """
        from expert_system.core.inference_engine import InferenceEngine
        _ref_mem = WorkingMemory()
        _ref_mem.load_facts(
            {"days_until_exam":14,"hours_per_day":4.0,"subjects":["Math"],
             "subject_difficulties":{"Math":"medium"},"learning_style":"Visual",
             "education_level":"University"},
            source="user",
        )
        _ref_engine = self._loader.build_engine(_ref_mem)
        report = _ref_engine.analyze_knowledge_base()
        return report.to_dict()

    def rule_count(self) -> int:
        """Number of rules loaded in the knowledge base."""
        return len(self._base_rules)

    def __repr__(self) -> str:
        return f"StudyPlanner(rules={self.rule_count()})"
