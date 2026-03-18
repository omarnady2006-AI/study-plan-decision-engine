# Study Plan Assistant — Rule-Based Decision Engine

**A deterministic expert system framework for constraint-driven planning and explainable decision execution.**

Knowledge is encoded as declarative rules. Decisions are derived through forward-chaining inference over a typed working memory. Every output is fully traceable to a specific rule, antecedent fact, and inference cycle — with zero probabilistic sampling.

---

## Table of Contents

1. [System Identity](#system-identity)
2. [Overview](#overview)
3. [System Architecture](#system-architecture)
4. [Application Flow](#application-flow)
5. [Example Decision Trace](#example-decision-trace)
6. [How It Works — Execution Layer](#how-it-works--execution-layer)
   - [Inference Pipeline](#inference-pipeline)
7. [Internal Engine Design](#internal-engine-design)
   - [Core Engine Capabilities](#core-engine-capabilities)
   - [Rule Model](#rule-model)
   - [System Properties](#system-properties)
   - [Engine Guarantees](#engine-guarantees)
   - [Failure Modes & Constraints](#failure-modes--constraints)
8. [Why Rule-Based Instead of ML?](#why-rule-based-instead-of-ml)
9. [Screenshots](#screenshots)
10. [Project Structure](#project-structure)
11. [Engineering Decisions](#engineering-decisions)
12. [Strengths & Limitations](#strengths--limitations)
13. [Future Improvements](#future-improvements)
14. [Run Instructions](#run-instructions)
15. [References](#references)

---

## System Identity

- **Class:** Justification-Based Expert System (JBES)
- **Reasoning:** Forward chaining (primary) · Backward chaining (goal-directed)
- **Matching:** Rete-lite — alpha/beta node discrimination network
- **Conflict resolution:** Composite scoring: Priority → Specificity → Weight → Recency
- **Consistency:** Justification-Based Truth Maintenance System (JBMS)
- **Knowledge representation:** Declarative YAML rules · typed fact store · handler registry
- **Determinism:** Full — identical inputs produce identical outputs
- **Explainability:** Complete — every derived fact traceable to rule + antecedents
- **Domain:** Constraint-driven academic schedule optimisation
- **Implementation:** Python 3.10+

---

## Overview

This system is a forward-chaining expert system that encodes pedagogical scheduling knowledge as declarative rules and executes them over a structured working memory. Inputs are raw user constraints: days until exam, available hours per day, subjects, difficulty labels, and learning style.

The inference engine fires applicable rules in a priority-resolved order, derives urgency levels, plan types, per-subject load weights, stress classifications, and recommendations — without probabilistic sampling or heuristic guessing.

Every derived fact records the rule that produced it, the antecedents it depended on, and the cycle in which it was asserted. The system terminates at fixpoint or a hard ceiling of 30 cycles.

---

## System Architecture

![System Architecture](docs/images/system_architecture.png)

The system is partitioned into four layers with strict unidirectional dependencies. No layer below the Application Layer has knowledge of UI rendering. The engine has no knowledge of the domain's output format.

```mermaid
flowchart TD
    UI["UI Layer\nui/dashboard.py · ui/login.py\ncustomtkinter widgets"]
    APP["Application Layer\napp/planner.py · app/interface.py\nbuild_facts()  ·  extract_plan()"]
    MEM["Working Memory\nTyped fact store  ·  Assert / Retract / Snapshot\nUser facts  ·  Inferred facts  ·  Audit trail"]
    ENGINE["Inference Engine\nForward Chain  ·  Backward Chain\nRete Network  ·  Agenda  ·  Loop detection"]
    CR["Conflict Resolution\nPriority → Specificity → Weight → Recency\nCompositeStrategy  ·  ScoringStrategy"]
    TMS["Truth Maintenance System\nJustification-Based (JBMS)\nCascading retraction  ·  Re-derivation"]
    KB["Knowledge Base\nrules.yaml  ·  KnowledgeBaseLoader\nHandlerRegistry  ·  RuleNormalizer"]
    TRACE["ReasoningTrace\nTraceEntry per rule firing\nDerivation index  ·  AuditLog"]
    OUTPUT["Output Layer\nStudy plan dict  ·  Dashboard\nAnalytics  ·  Heatmap  ·  Reasoning panel"]

    UI -->|"dict(user_input)"| APP
    APP -->|"assert facts"| MEM
    MEM --> ENGINE
    KB -->|"List[Rule]"| ENGINE
    ENGINE --> CR
    ENGINE --> TMS
    ENGINE --> TRACE
    ENGINE -->|"final memory state"| APP
    APP -->|"plan dict"| OUTPUT
    OUTPUT --> UI
```

**Layer responsibilities:**

- **UI Layer** — collects raw user constraints; renders the plan, analytics, and reasoning trace. No business logic.
- **Application Layer** — converts raw input into typed `Fact` objects via `build_facts()`; extracts the plan dict from final working memory via `extract_plan()`. Sole coupling point between UI and engine.
- **Expert System Engine** — owns working memory, fires rules, resolves conflicts, maintains derivation justifications. Domain-agnostic; configurable for any rule-based problem.
- **Output Layer** — stateless dashboard panels consuming the plan dict. Re-renders on every plan generation.

---

## Application Flow

```
1. User Input
   └─ ui/dashboard.py
      Collects: days_until_exam, hours_per_day,
                subjects + difficulty labels, learning_style

2. Fact Construction
   └─ app/interface.py · build_facts(user_input) → Dict[str, Fact]
      Converts raw dict values to typed Fact objects
      Marks all facts as user-supplied (immutable to TMS)

3. Knowledge Base Load  [once at startup, cached on StudyPlanner]
   └─ expert_system/knowledge/loader.py
      Parses rules.yaml → schema validation → List[Rule]
      Registers HANDLER_REGISTRY entries from handlers.py
      Applies RuleNormalizer (default values, weight normalisation)

4. Working Memory Initialisation  [fresh per plan generation]
   └─ WorkingMemory()
      Asserts all user facts
      Clears inferred facts from any previous run

5. Rete Network Build  [constructed once; reset per run]
   └─ ReteNetwork.build(rules)
      Constructs shared alpha nodes (dedup by condition key)
      Constructs beta nodes (one per rule)
      Builds fact_name → alpha_node_keys lookup index

6. Forward Chain Execution
   └─ InferenceEngine.forward_chain()
      Cycle 1: invalidate_all() → full alpha/beta evaluation
      Cycle N: notify_changes(ΔF) → stale-only re-evaluation
      Per cycle: score rules → fire agenda → TMS update → record trace
      Halt: fixpoint OR 30-cycle ceiling

7. Plan Extraction
   └─ app/interface.py · extract_plan(memory, trace) → PlanDict
      Reads final WorkingMemory state
      Reads ReasoningTrace for explanation fields
      Applies defaults for absent derived facts

8. Rendering
   └─ ui/dashboard.py
      Analytics panel: profile, plan parameters, KPIs
      Timeline chart: hours/day over study period (matplotlib)
      Subject heatmap: load by subject × day-of-week (matplotlib)
      Expert System Reasoning panel: rules fired, derivation list
```

---

## Example Decision Trace

**Scenario:** 5 days until exam · 6 hours/day · three subjects.

**BEFORE — Initial Working Memory (user facts only)**

```
days_until_exam      = 5                              [source: user]
hours_per_day        = 6                              [source: user]
subject_difficulties = {Mathematics: hard,
                         Physics: medium,
                         Chemistry: hard}             [source: user]
learning_style       = "visual"                       [source: user]
```

No inferred facts. Engine has not run.

---

**Cycle 1 — Full evaluation (`invalidate_all`)**

| Step | Rule ID | Conditions matched | Fact derived |
|---|---|---|---|
| 1 | `compute_total_hours` | `days_until_exam is_not_none` ∧ `hours_per_day is_not_none` | `total_hours_available = 30` |
| 2 | `normalize_difficulties` | `subject_difficulties is_not_none` | `difficulty_scores = {Math:3, Physics:2, Chemistry:3}` |
| 3 | `urgency_critical` | `days_until_exam lt 7` | `urgency = 5` |
| 4 | `plan_type_intensive` | `hours_per_day gte 5` | `plan_type = "Intensive"` |

ΔF after cycle 1 = `{total_hours_available, difficulty_scores, urgency, plan_type}`

---

**Cycle 2 — Incremental evaluation (`notify_changes ΔF`)**

| Step | Rule ID | Conditions matched | Fact derived |
|---|---|---|---|
| 5 | `stress_high` | `urgency gte 4` ∧ `hours_per_day gte 5` | `stress_level = "high"` |
| 6 | `recommend_triage` | `urgency gte 4` | `recommendations += "Triage by Difficulty"` |
| 7 | `recommend_visual` | `learning_style eq "visual"` | `recommendations += "Use Visual Methods"` |
| 8 | `allocate_subject_hours` | `total_hours_available is_not_none` ∧ `difficulty_scores is_not_none` | `subject_hours = {Math:11.25, Physics:7.50, Chemistry:11.25}` |

ΔF after cycle 2 = `{stress_level, recommendations, subject_hours}`

**Cycle 3 — Fixpoint detected.** Memory snapshot hash unchanged. Chain halts.

---

**Derivation chain for `stress_level = "high"`**

```
stress_level = "high"
└─ derived by:  stress_high            (cycle 2, step 5)
     ├─ [urgency gte 4]
     │    └─ urgency = 5
     │         └─ derived by:  urgency_critical     (cycle 1, step 3)
     │                ├─ [days_until_exam lt 7]
     │                │    └─ days_until_exam = 5   [USER INPUT — immutable]
     │                └─ (no other antecedents)
     └─ [hours_per_day gte 5]
          └─ hours_per_day = 6         [USER INPUT — immutable]
```

**Dependency sensitivity.** Change `days_until_exam` from 5 → 10:

1. `urgency_critical` (`lt 7`) no longer fires → `urgency = 5` not asserted.
2. TMS cascade: `stress_high` loses antecedent `urgency gte 4` → `stress_level = "high"` goes OUT.
3. `recommend_triage` loses `urgency gte 4` → retracted.
4. `urgency_high` (`gte 7` ∧ `lt 14`) now fires → asserts `urgency = 4`.
5. `stress_high` re-activates (`urgency = 4` satisfies `gte 4`) → `stress_level = "high"` re-derived with new justification.

The TMS manages steps 1–5 automatically. No manual retraction or rule re-ordering required.

---

**AFTER — Final Working Memory**

```
days_until_exam       = 5              [source: user]
hours_per_day         = 6              [source: user]
subject_difficulties  = {...}          [source: user]
learning_style        = "visual"       [source: user]
────────────────────────────────────────────────────────────
total_hours_available = 30             [derived: compute_total_hours,    cycle 1]
difficulty_scores     = {Math:3,
                          Physics:2,
                          Chemistry:3} [derived: normalize_difficulties, cycle 1]
urgency               = 5             [derived: urgency_critical,        cycle 1]
plan_type             = "Intensive"   [derived: plan_type_intensive,     cycle 1]
stress_level          = "high"        [derived: stress_high,             cycle 2]
recommendations       = [
  "Triage by Difficulty",
  "Use Visual Methods"]               [derived: recommend_*,             cycle 2]
subject_hours         = {
  Mathematics: 11.25,   (37.5%)
  Physics:      7.50,   (25.0%)
  Chemistry:   11.25}   (37.5%)       [derived: allocate_subject_hours, cycle 2]
────────────────────────────────────────────────────────────
Rules fired: 8  |  Cycles: 3  |  Fixpoint: cycle 3
```

---

## How It Works — Execution Layer

---

## Inference Pipeline

![Inference Pipeline](docs/images/inference_pipeline.png)

The pipeline executes once per `generate_study_plan()` call. Synchronous, single-threaded forward chain that runs to fixpoint or a hard ceiling of 30 cycles.

```mermaid
flowchart TD
    START(["START\ngenerate_study_plan()"])
    FA["Fact Assertion\nbuild_facts() → WorkingMemory"]
    RN["Rete Notify\nnotify_changes(ΔF)"]
    MR["Match Rules\nget_activated_rules()"]
    RC["Resolve Conflict\nScoringStrategy · Priority · Specificity"]
    FR["Fire Rules\nset_fact · retract_fact · call"]
    TMS["TMS Update\nJustification · Cascade Retraction"]
    TL["Trace Log\nTraceEntry · cycle · rule_id · derived_facts"]
    FP{"Fixpoint?\nsnapshot unchanged\nor 30-cycle limit"}
    OUT(["OUTPUT\nextract_plan() → PlanDict"])

    START --> FA
    FA --> RN
    RN --> MR
    MR --> RC
    RC --> FR
    FR --> TMS
    TMS --> TL
    TL --> FP
    FP -->|"YES"| OUT
    FP -.->|"NO — next cycle"| RN
```

**Step-by-step:**

**1. Fact assertion.** `build_facts()` converts the user input dict into typed `Fact` objects and asserts them into `WorkingMemory`. User-supplied facts are flagged as immutable; the TMS will never cascade-retract them.

**2. Rete activation.** Cycle 1 calls `invalidate_all()` — full alpha evaluation. Subsequent cycles call `notify_changes(ΔF)` where ΔF is the frozenset of fact names modified in the previous cycle. Only alpha nodes referencing changed facts are marked stale; only beta nodes containing a stale alpha are re-evaluated.

**3. Conflict resolution.** Activated beta nodes produce a candidate rule list. `ScoringStrategy` assigns each rule a composite float score (formula in [Rule Model](#rule-model)). Ties are broken by `rule_id` lexicographic order, ensuring a total ordering and deterministic firing sequence.

**4. Rule firing.** Rules are consumed from the agenda in score-descending order. Action types: `set_fact` (unconditional assert), `set_fact_if_unset` (assert if absent), `retract_fact` (explicit removal), `call` (handler invocation from `HANDLER_REGISTRY`).

**5. TMS update.** Each `set_fact` action creates a `Justification(consequent=fact, rule_id=rule, antecedents=[...condition facts])`. If any antecedent is later retracted, the TMS cascades: finds all downstream dependents, checks remaining justifications, retracts those with none valid.

**6. Trace recording.** `ReasoningTrace.append(TraceEntry(...))` records: step index, cycle number, `rule_id`, `rule_description`, `matched_facts` dict, `derived_facts` dict, timestamp. The derivation index maps `fact_name → rule_id` for backward path traversal.

**7. Fixpoint detection.** If the working memory snapshot hash is unchanged between consecutive cycles, the chain halts. Activation fingerprinting `(rule_id, frozenset(matched_facts))` prevents the same rule from re-firing on the same fact state, bounding activations independently of the cycle ceiling.

---

## Internal Engine Design

---

## Core Engine Capabilities

### Rete-Like Matching Network

`expert_system/core/rete.py` — simplified Rete network (Forgy, 1982):

**Alpha nodes** (`AlphaNode`) — one per unique `(fact, op, str(value))` triple. Cache a single condition's truth value. Invalidated only when their referenced fact appears in ΔF. Shared across rules: multiple rules testing the same predicate share one node, evaluated at most once per cycle.

**Beta nodes** (`BetaNode`) — one per rule. Join all alpha nodes for that rule with AND semantics. Short-circuit on the first failing alpha. Cache activation state (`True` / `False` / `None` if stale).

| Evaluation mode | Cost per cycle |
|---|---|
| Naive (no Rete) | O(R × C) — all rules × all conditions |
| Rete-lite | O(\|ΔF\| × C_avg) — only conditions on changed facts |

Where R = rule count, C = conditions per rule, ΔF = facts changed last cycle, C_avg = average conditions per changed fact.

`RuleEngine.match()` remains the authoritative evaluator. Rete is a candidate-filtering optimisation layer, not a replacement.

---

### Conflict Resolution

`expert_system/core/conflict_resolution.py` — Strategy pattern:

| Strategy | Resolution criterion |
|---|---|
| `PriorityStrategy` | Lower `rule.priority` integer fires first |
| `SpecificityStrategy` | Higher `len(conditions)` fires first |
| `WeightStrategy` | Higher `rule.weight` float fires first |
| `RecencyStrategy` | Definition order in `rules.yaml`; invertible |
| `RecencyOfAssertionStrategy` | Rules matching most recently-asserted facts first |
| `CompositeStrategy` | Ordered chain of any of the above |
| `ScoringStrategy` | Single-pass composite float score; `rule_id` tie-breaking |

Default: `CompositeStrategy([Priority, Specificity, Weight, Recency])`. `ScoringStrategy` is available as a single-pass alternative with configurable float weights.

---

### Truth Maintenance System

`expert_system/core/tms.py` — Justification-Based TMS (de Kleer, 1986; Doyle, 1979):

- **IN** — fact is believed if at least one `Justification` has all antecedents in working memory.
- **OUT** — fact is retracted if every justification has at least one invalid antecedent.
- **Cascade** — retract A → find all facts justified by A → check remaining justifications → retract those with none valid → recurse.
- **Re-derivation** — after cascade, `forward_chain()` re-runs; facts with alternative derivations are re-established in subsequent cycles.
- User-supplied facts are immutable. Non-monotonicity is confined to inferred facts.

---

### Inference Engine

`expert_system/core/inference_engine.py`:

- **Forward chain** — fixpoint iteration, 30-cycle hard limit, activation fingerprinting.
- **Backward chain** — memoised goal-directed proof; proved/failed goal caches per session; O(1) candidate lookup via `RuleIndex`.
- **`RuleIndex`** — maps consequent fact names to producing rules; eliminates full rule-set scan during backward chain proof search.
- **`DependencyGraph`** — built during forward chain; accessible post-run as `engine.dependency_graph`.
- **`MetricsCollector`** — records cycles, rules fired, facts asserted/retracted, alpha cache hit rate per run.
- **`AuditLog`** — immutable, append-only; never modified after writing.

---

### Explainability

`expert_system/explanation/trace.py` — `ReasoningTrace` captures every inference step:

```python
@dataclass
class TraceEntry:
    step:             int              # global step counter
    cycle:            int              # inference cycle number
    rule_id:          str
    rule_description: str
    matched_facts:    Dict[str, Any]   # conditions that held
    derived_facts:    Dict[str, Any]   # facts asserted by actions
    timestamp:        datetime
```

`get_derivation_path(fact_name)` walks the derivation index backward from any derived fact through its producing rule chain to user-supplied root facts, enabling WHY queries at any node in the graph.

`expert_system/explanation/explainer.py` answers: WHY was fact F derived? WHY NOT did rule R fire? What is the full dependency chain for fact F?

---

## Rule Model

Rules are fully declarative. No lambda closures. No executable code in the knowledge base.

```yaml
id: urgency_critical
description: Days until exam < 7 → urgency CRITICAL (5)
priority: 1
weight: 1.0
tags: [urgency]
conditions:
  - fact: days_until_exam
    op: lt
    value: 7
actions:
  - type: set_fact
    fact: urgency
    value: 5
```

**Supported condition operators:**

| Category | Operators |
|---|---|
| Scalar comparison | `eq` `ne` `gt` `gte` `lt` `lte` |
| Null / boolean | `is_none` `is_not_none` `bool_true` `bool_false` |
| Membership | `in` `not_in` |
| String | `contains` |
| Collection length | `len_eq` `len_gt` `len_gte` `len_lt` `len_lte` |
| Dict-value aggregates | `any_value_eq` `any_value_ne` `any_value_gt` `any_value_gte` `all_value_eq` |
| Cross-fact reference | `lt_fact` `lte_fact` `gt_fact` `gte_fact` `eq_fact` |

**Supported action types:**

| Type | Behaviour |
|---|---|
| `set_fact` | Assert fact unconditionally; creates TMS justification |
| `set_fact_if_unset` | Assert only if fact is absent or `None`; no overwrite |
| `retract_fact` | Explicitly remove fact; triggers TMS cascade check |
| `call` | Invoke named handler from `HANDLER_REGISTRY`; handler may assert facts directly |

**Rule scoring formula** (`scoring.py`):

```
score(rule) =
    w_priority    × (max_priority − priority) / priority_range
  + w_specificity × (len(conditions) / max_specificity)
  + w_recency     × (1 − definition_rank / total_rules)
  + w_weight      × rule.weight

Tie-breaking: (score DESC, rule_id ASC)
Default weights: w_priority=4.0  w_specificity=2.0  w_recency=1.0  w_weight=0.5
```

---

## System Properties

**Determinism.** For any fixed knowledge base and input fact set, the system produces the same output on every execution. Follows from: (1) `ScoringStrategy` is a total order on rules with lexicographic tie-breaking on `rule_id`; (2) `WorkingMemory` iteration order is deterministic (insertion-ordered dict); (3) no random or time-dependent values enter the inference path.

**Confluence.** The firing order of non-conflicting rules does not affect the final working memory state. Enforced by the conflict resolution total ordering: two rules with overlapping consequents are ordered deterministically. `KnowledgeBaseAnalyzer` can statically detect potential consequent conflicts before runtime.

**Termination.** Forward chaining terminates under two conditions: (1) fixpoint — working memory snapshot is identical between consecutive cycles; (2) cycle ceiling — hard limit of `_MAX_CYCLES = 30`. Activation fingerprinting (`rule_id`, `frozenset(matched_facts)`) prevents duplicate firings, bounding activations to O(R × 2^|F|) worst-case, practically bounded by the cycle ceiling for realistic knowledge bases.

**Incremental computation.** After cycle 1 (full evaluation), subsequent cycles re-evaluate only alpha nodes whose referenced facts are in ΔF, and beta nodes containing at least one stale alpha. Unchanged facts and rules incur zero re-evaluation cost. `engine.get_metrics().alpha_cache_hit_rate` reports per-run cache utilisation.

**Auditability.** Every state mutation in working memory is recorded. The `AuditLog` is append-only. The `ReasoningTrace` records every rule firing with pre/post fact values. No state change occurs without a corresponding audit record. `ReasoningTrace.get_derivation_path(fact_name)` traverses from any derived fact to user-supplied root inputs.

**Monotonicity (conditional).** The system is non-monotonic by design — inferred facts can be retracted. User-supplied facts are monotonic (immutable to the TMS). Non-monotonicity is bounded and managed entirely by the JBMS, ensuring a stable, trusted inference base.

---

## Engine Guarantees

**G1 — Input-output determinism.**
`generate_study_plan(X) == generate_study_plan(X)` for any input `X`, on any run, on any machine, given the same `rules.yaml`. No stochastic elements exist in the inference path.

**G2 — No hidden state mutation.**
Working memory is the sole mutable state during inference. It is initialised fresh per `generate_study_plan()` call. No global variables, class-level caches, or shared mutable state persist between plan generations.

**G3 — Complete fact traceability.**
For every fact F in the final working memory not supplied by the user: `ReasoningTrace.get_derivation_path(F)` returns a non-empty chain from F through its producing rules to user-supplied root facts. Orphaned derived facts with no recorded justification cannot arise.

**G4 — Logical consistency under retraction.**
After any retraction (explicit or TMS-cascade), the system guarantees: (a) no fact remains IN whose entire justification set is invalidated; (b) facts with at least one valid justification are never incorrectly retracted. Enforced by `TruthMaintenanceSystem.cascade_retract()` traversing the full dependency graph before committing any retraction.

**G5 — Bounded termination.**
Inference terminates within at most 30 cycles. Enforced by `_MAX_CYCLES = 30` in `InferenceEngine.forward_chain()`. Activation fingerprinting additionally prevents any `(rule_id, fact_state)` pair from re-entering the agenda in the same run.

**G6 — Knowledge base immutability during inference.**
The rule set does not change during `forward_chain()` execution. Runtime `enable_rule()` / `disable_rule()` calls take effect on the next `generate_study_plan()` call, never mid-inference.

---

## Failure Modes & Constraints

**Rule conflicts.** Two rules with identical priority, specificity, weight, and definition order asserting different values for the same fact will fire in `rule_id` lexicographic order — last-writer wins. This is not detected at runtime. `KnowledgeBaseAnalyzer.detect_conflicts()` surfaces overlapping consequents before deployment. The engine does not raise an error on conflicting rules; it silently applies the higher-scored rule's value.

**Rule explosion.** Disjunctive conditions require separate rules per case. A domain with N mutually exclusive conditions for M facts requires up to N×M rules. The current knowledge base (~30 rules) is within efficient Rete operation. Beyond ~500 rules, alpha node sharing becomes critical for performance. Beyond ~5,000 rules, a full Rete with join variables and indexed beta memories is required.

**Knowledge base inconsistencies.** Circular dependencies — rule A derives F1 which enables rule B which retracts F1 which re-enables rule A — produce oscillating working memory states. The 30-cycle ceiling prevents infinite loops, but the output at the ceiling is semantically undefined. `KnowledgeBaseAnalyzer` performs cycle detection on the rule dependency graph and emits a warning at load time.

**Incomplete coverage.** If no rule covers a particular combination of input values, the corresponding derived fact is absent from working memory. `extract_plan()` applies defined defaults for missing fields. Coverage gaps are silent — the engine produces a partial plan rather than raising an error.

**Handler failures.** Rules with `type: call` actions invoke functions from `HANDLER_REGISTRY`. An exception inside a handler propagates out of `forward_chain()` and aborts inference. The trace up to the failing step is preserved; working memory is in a partially-derived state. No retry or partial-result recovery is implemented.

**Scaling constraints.** Beta-node stale marking iterates over all beta nodes for each changed fact — O(R) per fact in ΔF. For knowledge bases beyond ~200 rules, this should be replaced with a precomputed `fact_name → Set[BetaNode]` inverse index. Alpha node cache values are stored in-process memory; high-frequency plan generation with large fact spaces increases memory pressure proportionally.

---

## Why Rule-Based Instead of ML?

Engineering comparison. No marketing framing.

| Aspect | Rule-Based (this project) | ML-Based |
|---|---|---|
| **Explainability** | Every output linked to a specific rule and antecedent fact | Post-hoc approximation (SHAP, LIME); not guaranteed faithful |
| **Determinism** | Identical inputs → identical outputs on every run | Non-deterministic by default; seed-locking is partial |
| **Data requirement** | Zero training data; knowledge is explicit encoded policy | Requires labelled examples; distribution shift degrades silently |
| **Behaviour control** | Edit a YAML rule; effect is immediate and inspectable | Requires retraining; indirect control via loss function |
| **Failure mode** | Missing rule → absent output field; detectable | Wrong prediction → plausible-looking wrong output; silent |
| **Auditability** | Rule ID, cycle, antecedents, timestamp logged per fact | No equivalent; internal representations are opaque |
| **Domain expert integration** | Experts write rules in YAML; no ML expertise required | Requires ML practitioners to encode expert knowledge |
| **Consistency enforcement** | TMS enforces logical consistency across derived facts | No consistency mechanism; contradictory outputs are possible |
| **Knowledge update** | Add/edit/disable a rule; zero retraining | Requires data collection, retraining, redeployment |
| **Inference cost** | Microseconds on commodity hardware | Milliseconds to seconds depending on model size |

**When ML would be preferable:** if the mapping from constraints to plan quality cannot be expressed as enumerable rules — for instance, predicting long-term retention rates from historical study behaviour across thousands of students — a learned model would be appropriate. The current domain encodes explicit policy: "5 days until exam means critical urgency" is a decision, not a pattern to discover from data.

---

## Screenshots

**Home Screen — Session KPI Overview**

![Home screen showing total plans, study hours, success rate and average urgency KPIs with quick action navigation](docs/images/Screenshot%202026-03-19%20002405.png)

---

**Plan Generation — Constraint Input Form**

![Input form collecting days until exam, hours per day, subjects with per-subject difficulty levels, and learning style selector](docs/images/Screenshot%202026-03-19%20002520.png)

---

**Study Analytics Dashboard — Student Profile & Plan Parameters**

![Analytics dashboard displaying student profile card, plan parameters summary, study timeline area chart, and subject load heatmap](docs/images/Screenshot%202026-03-19%20002546.png)

---

**Analytics Dashboard — Workload Stress Score & Subject Rankings**

![Dashboard section showing workload stress gauge rated LOW, subject load heatmap by day-of-week, and top subjects ranked by allocated hours](docs/images/Screenshot%202026-03-19%20002609.png)

---

**Plan Strength, Exam Timeline & Engine Recommendations**

![Plan strength progress bar at 85 percent, exam timeline card showing target date 32 days away, and smart recommendations panel](docs/images/Screenshot%202026-03-19%20002629.png)

---

**Expert System Reasoning Panel — Live Rule Trace**

![Expert system reasoning section listing 12 fired rules with subject load allocation percentages and applied rule IDs](docs/images/Screenshot%202026-03-19%20002642.png)

---

## Project Structure

```
study_app_v2/
├── main.py                             # Entry point · session bootstrap
├── requirements.txt
├── data/
│   └── settings.json                   # Persistent user settings (JSON)
├── knowledge/
│   └── study_rules.yaml                # Domain rule extensions
├── app/
│   ├── interface.py                    # build_facts() · extract_plan() · PlanDict
│   ├── planner.py                      # StudyPlanner — UI↔Engine bridge
│   └── settings_store.py              # JSON persistence layer
├── expert_system/
│   ├── main.py                         # Engine bootstrap
│   ├── core/
│   │   ├── inference_engine.py         # Forward + backward chaining orchestrator
│   │   ├── rete.py                     # AlphaNode · BetaNode · ReteNetwork
│   │   ├── rule_engine.py              # Condition evaluator · action executor
│   │   ├── working_memory.py           # Typed fact store · assert/retract/snapshot
│   │   ├── agenda.py                   # Rule activation queue
│   │   ├── conflict_resolution.py      # 5 strategies + CompositeStrategy
│   │   ├── scoring.py                  # ScoringStrategy · composite float scoring
│   │   ├── tms.py                      # JBMS · Justification · cascade retraction
│   │   ├── dependency_graph.py         # Fact → rule dependency graph builder
│   │   ├── rule_index.py               # O(1) rule lookup by consequent fact name
│   │   ├── metrics.py                  # InferenceMetrics · MetricsCollector
│   │   ├── audit.py                    # Immutable append-only audit log
│   │   ├── analyzer.py                 # KnowledgeBaseAnalyzer · static analysis
│   │   ├── normalizer.py               # RuleNormalizer · default value injection
│   │   ├── uncertainty.py              # UncertaintyPropagator · ConfidenceStrategy
│   │   └── extensions.py              # Engine extension hooks
│   ├── models/
│   │   ├── rule.py                     # Rule · RuleCondition · RuleAction · VALID_OPS
│   │   └── fact.py                     # Fact dataclass · timestamp · source flag
│   ├── knowledge/
│   │   ├── rules.yaml                  # Declarative knowledge base (primary)
│   │   ├── loader.py                   # YAML → Rule[] · schema validation
│   │   └── handlers.py                 # HANDLER_REGISTRY · handler functions
│   ├── explanation/
│   │   ├── trace.py                    # ReasoningTrace · TraceEntry · CycleSummary
│   │   ├── explainer.py                # WHY / WHY NOT query answering
│   │   └── graph_explainer.py          # Graphical derivation path builder
│   └── storage/
│       └── repository.py               # Plan persistence
├── ui/
│   ├── dashboard.py                    # Main analytics + plan view
│   ├── login.py                        # User session entry
│   ├── components.py                   # Reusable UI widgets
│   └── theme.py                        # Dark theme token definitions
└── docs/
    └── images/                         # Architecture diagrams · UI screenshots
```

---

## Engineering Decisions

**Declarative YAML rules over code-embedded logic.**
The original implementation used Python lambda closures for conditions and actions. Lambda-based rules cannot be loaded from external files, validated structurally, toggled without code changes, or introspected by static analysis tools. The declarative model (`rules.yaml` + typed `Rule` dataclasses) enables runtime loading, schema validation, `KnowledgeBaseAnalyzer` static checks, and live enable/disable without redeployment.

**Rete network over naive re-evaluation.**
Naive forward chaining re-evaluates all R×C condition predicates every cycle regardless of what changed. The Rete layer bounds this to O(|ΔF| × C_avg) per cycle after cycle 1. The architecture supports knowledge base growth without proportional inference cost increase.

**Justification-Based TMS over manual retraction.**
Without TMS, retracting a fact leaves downstream derived facts in memory with broken derivation chains. These stale facts influence subsequent rule firings, producing logically inconsistent plans. The JBMS guarantees automatic cascade retraction to all downstream dependents with no valid alternative justification.

**Composable conflict resolution strategy.**
Encoding resolution as composable `Strategy` objects decouples resolution policy from the inference loop. Adding or reordering strategies requires no changes to `InferenceEngine`. `ScoringStrategy` provides a single-pass alternative with configurable float weights for cases where ordered chaining is insufficient.

**Dual forward + backward chaining from the same engine.**
Forward chaining for plan generation (data-driven: derive all consequences). Backward chaining for explanation queries (goal-driven: prove why a specific fact holds). Both modes operate on the same `WorkingMemory` and rule set. Backward chain memoisation prevents sub-goal re-proving; `RuleIndex` provides O(1) consequent lookup.

---

## Strengths & Limitations

**Strengths**

- Fully deterministic. Activation fingerprinting and a total scoring order guarantee confluence.
- Complete auditability. Every derived fact is linked to a rule, antecedents, and cycle number via `ReasoningTrace` and the TMS justification store.
- Knowledge is data. `rules.yaml` is versioned, validated, and modifiable independently of Python code. No redeployment required for knowledge updates.
- Incremental Rete evaluation. Change-driven invalidation makes multi-cycle inference efficient for moderate rule sets.
- Logical consistency. The JBMS guarantees no stale derived facts survive a valid retraction.
- Dual chaining. Forward chain for generation; backward chain for WHY queries — same engine, same memory.
- Static analysis. `KnowledgeBaseAnalyzer` detects conflicts, unreachable rules, and circular dependencies before runtime.

**Limitations**

- Conjunctive conditions only. Each rule's conditions are AND-joined. Disjunctive matching requires multiple rules with identical consequents.
- Ground-fact Rete only. No variable bindings across conditions (no join variables). Pattern matching is limited to named facts with scalar or collection values.
- Operator-bounded expressiveness. Novel condition types require extending `VALID_OPS` and `RuleEngine.evaluate_condition()`.
- Uncharacterised scaling. Not benchmarked beyond ~50 rules. Beyond ~200 rules, the beta-node stale-marking loop needs an inverse index. Beyond ~5,000 rules, a full Rete with beta memory indexing is required.
- Basic uncertainty model. `ConfidenceStrategy` propagates confidence scores but does not implement Dempster-Shafer or Bayesian arbitration. Conflicting rules under uncertainty fall back to conflict resolution ordering.

---

## Future Improvements

- **Disjunctive rule support** — `OR` condition blocks within a single rule, reducing combinatorial rule explosion for multi-valued conditions.
- **Full Rete with join variables** — variable bindings across conditions enabling pattern matching over collections of facts (OPS5/CLIPS parity).
- **Inverted beta-stale index** — precomputed `fact_name → Set[BetaNode]` to replace the O(R) scan per fact in `notify_changes()`.
- **Backward chain UI integration** — "Why is this subject allocated X hours?" rendered as an interactive derivation tree in the dashboard, driven by `backward_chain(goal)`.
- **Plan versioning and diff** — store multiple `WorkingMemory` snapshots; surface which rules changed output between plan versions.
- **Database-backed knowledge base** — loader support for SQL and JSON in addition to YAML; enables multi-user knowledge base management.
- **Confidence propagation to output** — surface per-fact confidence scores from `UncertaintyPropagator` in the plan dict and dashboard.
- **`KnowledgeBaseAnalyzer` CI integration** — run conflict detection and cycle detection as a CI step; block deployments with inconsistent rule sets.

---

## Run Instructions

**Requirements:** Python 3.10+

**Install**

```bash
git clone <repo-url>
cd study_app_v2
pip install -r requirements.txt
```

**Run**

```bash
python main.py
```

The login screen opens on launch. Enter a username to create or resume a session. Settings persist to `data/settings.json`. The knowledge base is loaded from `expert_system/knowledge/rules.yaml` at startup and cached for the session lifetime.

**Dependencies**

| Package | Version | Purpose |
|---|---|---|
| `customtkinter` | ≥ 5.2.2 | Desktop UI framework |
| `matplotlib` | ≥ 3.8.0 | Timeline chart and subject load heatmap |
| `numpy` | ≥ 1.26.0 | Numerical operations for hour allocation |
| `Pillow` | ≥ 10.0.0 | Image rendering in UI panels |
| `PyYAML` | ≥ 6.0.1 | Knowledge base (`rules.yaml`) parsing |

---

## References

- Forgy, C. L. (1982). Rete: A fast algorithm for the many pattern/many object pattern match problem. *Artificial Intelligence*, 19(1), 17–37.
- Doyle, J. (1979). A truth maintenance system. *Artificial Intelligence*, 12(3), 231–272.
- de Kleer, J. (1986). An assumption-based TMS. *Artificial Intelligence*, 28(2), 127–162.
- McDermott, J., & Forgy, C. (1978). Production system conflict resolution strategies. *ACM SIGART Bulletin*, (63), 60–62.
