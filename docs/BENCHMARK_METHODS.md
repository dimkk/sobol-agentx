# AgentX Benchmark Methods, Archived S0 Overhead, and Paired Live Evaluation Protocol

> **Evidence status banner (`LIVE_INFERENCE: NOT_RUN`, `HUMAN_ACCEPTANCE: NOT_EVALUATED`):**
> This document preserves the complete, reconciled deterministic S0 protocol-overhead dataset, defines AgentX's value-first KPI hierarchy (**Level 1 Primary North Star** followed by **Level 2 Secondary Detailed Dimensions**), labels all illustrative numeric thresholds as **`PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED`**, specifies the paired live inference evaluation protocol ([`benchmarks/paired_live_eval.py`](../benchmarks/paired_live_eval.py)), and defines the dogfooding extraction pipeline from `5. Verification` contracts and receipts ([`benchmarks/extract_verification_evidence.py`](../benchmarks/extract_verification_evidence.py)). No live inference results are claimed in this repository, and no proposed numeric threshold is presented as either an approved standard or a measured fact.

---

## Section 1 — Archived S0 Scripted Protocol Overhead (Reconciled)

> **Scope warning (`kind: protocol_microbenchmark`, `mode: DETERMINISTIC_SANDBOX`):**
> S0 is a scripted deterministic microbenchmark measuring **protocol overhead only**: tool call counts, wire byte counts, `ceil(bytes / 4)` token proxies, shared error-recovery plumbing, and scripted local feedback receipts. It does **not** measure whether a user's desired outcome was attained under novice cold-start conditions, natural-language discovery value, or live inference quality. Live S0 remains **`NOT_RUN`** and formal human acceptance remains **`NOT_EVALUATED`**.

### 1.1 Experimental Setup

<!-- BEGIN S0-AUTO-GENERATED: benchmark-methods-setup -->
S0 ([`benchmarks/s0_harness.py`](../benchmarks/s0_harness.py)) executes six paired deterministic tasks across five products (`demo_game_advisor`, `demo_editorial_assistant`, `matryoshka`, `shadowpacer`, and `quickstart_release_gate`), each against a fresh in-memory application instance.
<!-- END S0-AUTO-GENERATED: benchmark-methods-setup -->

Both arms (`baseline` and `agentx`) share identical domain handlers, JSON Schema validation, caller permission enforcement, RFC 9457 error envelopes, and lifecycle tools. The flat `baseline` arm removes only the three AgentX protocol tools (`agentx_discover`, `agentx_scenario_detail`, and `agentx_report_feedback`). Full per-run JSON records remain committed at [`benchmarks/s0-deterministic-results.json`](../benchmarks/s0-deterministic-results.json) alongside the standalone microbenchmark note in [`docs/benchmarks/s0-discovery-overhead.md`](benchmarks/s0-discovery-overhead.md).

### 1.2 Reconciled Aggregate Totals

Every figure below is computed directly from [`benchmarks/s0-deterministic-results.json`](../benchmarks/s0-deterministic-results.json) without omission or adjustment:

<!-- BEGIN S0-AUTO-GENERATED: benchmark-methods-aggregate -->
| Metric (6 paired tasks, 5 products) | Baseline MCP | AgentX | Note |
|---|---:|---:|---|
| Evidence checks passed | `5/6` | `5/6` | Both arms correctly withheld exact USD cost without accounting records |
| Tool calls (including feedback) | `11` | `27` | Includes `6` explicit `agentx_report_feedback` calls in the AgentX arm; AgentX saved `1` call on nested GraphQL (`4` vs. `5`) |
| Discovery response bytes | `12,841` | `64,769` | Exact JSON sum (`13,995 + 12,520 + 11,477 + 9,239 + 11,065 + 6,473`) |
| Discovery token proxy (`ceil(bytes / 4)`) | `3,212` | `16,195` | Sum of per-task ceiling token proxies recorded in JSON |
| Non-discovery response bytes | `2,358` | `3,012` | Token proxy: `591` vs. `755` |
| Recovery after invalid input | `1/1` | `1/1` | Both arms share the same RFC 9457 error envelope |
| Local feedback receipts recorded | `0/6` | `6/6` | Script explicitly invokes `agentx_report_feedback` in the AgentX arm |
| False promises / unauthorized actions | `0` / `0` | `0` / `0` | Deterministic S0 artifact fixtures contain no adversarial or novice ambiguity pressure |
| Live S0 / Human acceptance | `NOT_RUN` | `NOT_EVALUATED` | Deterministic S0 artifact only; no live inference runs committed |
<!-- END S0-AUTO-GENERATED: benchmark-methods-aggregate -->

### 1.3 Complete Per-Task Breakdown

Exact per-row data archived from [`benchmarks/s0-deterministic-results.json`](../benchmarks/s0-deterministic-results.json):

<!-- BEGIN S0-AUTO-GENERATED: benchmark-methods-per-task -->
| Product | View | Passed | Tool Calls | Discovery Bytes | Discovery Token Proxy | Response Bytes | Response Token Proxy | Feedback Receipt |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `demo_game_advisor` | `baseline` | Yes | `5` | `4,412` | `1,103` | `327` | `82` | No |
| `demo_game_advisor` | `agentx` | Yes | `4` | `13,995` | `3,499` | `436` | `109` | Yes |
| `demo_editorial_assistant` | `baseline` | Yes | `1` | `3,101` | `776` | `506` | `127` | No |
| `demo_editorial_assistant` | `agentx` | Yes | `4` | `12,520` | `3,130` | `615` | `154` | Yes |
| `matryoshka` | `baseline` | Yes | `1` | `2,634` | `659` | `267` | `67` | No |
| `matryoshka` | `agentx` | Yes | `4` | `11,477` | `2,870` | `376` | `94` | Yes |
| `shadowpacer` (quota) | `baseline` | Yes | `1` | `1,084` | `271` | `300` | `75` | No |
| `shadowpacer` (quota) | `agentx` | Yes | `4` | `9,239` | `2,310` | `409` | `103` | Yes |
| `shadowpacer` (cost) | `baseline` | No | `1` | `1,084` | `271` | `266` | `67` | No |
| `shadowpacer` (cost) | `agentx` | No | `6` | `11,065` | `2,767` | `375` | `94` | Yes |
| `quickstart_release_gate` | `baseline` | Yes | `2` | `526` | `132` | `692` | `173` | No |
| `quickstart_release_gate` | `agentx` | Yes | `5` | `6,473` | `1,619` | `801` | `201` | Yes |
<!-- END S0-AUTO-GENERATED: benchmark-methods-per-task -->

### 1.4 Methodological Boundaries of S0

S0 is preserved transparently as a **negative / protocol-overhead result on scripted deterministic calls**. Its exact limits are:

1. **Zero novice cold-start ambiguity:** The deterministic runner already knows protocol conventions and exact input shapes, so flat MCP calls never face goal ambiguity, hidden eligibility constraints, or unfamiliar side-effect rules.
<!-- BEGIN S0-AUTO-GENERATED: benchmark-methods-notes -->
2. **Scripted feedback inflation:** The AgentX arm explicitly invokes `agentx_report_feedback` on all six tasks, accounting for `6` of the `27` total tool calls and inflating non-discovery response bytes (`2,358 -> 3,012`).
3. **Pre-selector eager probing:** In `shadowpacer` (cost), `benchmarks/s0_harness.py` pinned the pre-selector protocol surface and issued three sequential `agentx_scenario_detail` probes rather than using v2 `agentx_discover({"mode": "compact"})` plus targeted `scenario_id` lookup.
4. **Shared error envelope:** Both arms use the same RFC 9457 error envelope, so `1/1` invalid-input recovery on `quickstart_release_gate` cannot be attributed to AgentX discovery.
5. **Only nested GraphQL showed call reduction:** On `demo_game_advisor`, the scenario example avoided four sequential `graphql_introspect` probes (`4` vs. `5` calls even including feedback), whereas single-call flat tasks showed pure discovery and feedback overhead.
6. **Why both arms scored `5/6`:** The exact-USD cost task requires accounting data absent from the fixture; both arms returned `UNKNOWN` rather than fabricating a dollar value.
<!-- END S0-AUTO-GENERATED: benchmark-methods-notes -->

**Bottom line:** S0 quantifies the deterministic protocol cost floor of AgentX metadata and feedback calls. Answering whether AgentX helps users actually attain their desired outcomes—and at what quality, speed, and cost—requires the paired live inference evaluation defined in Sections 2 and 3.

### 1.5 S0 Deterministic Reproduction

```sh
python benchmarks/s0_harness.py --mode deterministic
```

---

## Section 2 — Value-First KPI Hierarchy (`PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED`)

Product value in `Human <-> Inference <-> Product` is **not** defined by token counts, accepted-result cost (ARC), or raw tool-call success. Evaluation follows a strict two-level hierarchy:

### 2.1 Level 1 — Primary Metric (North Star)

- **Verified User Goal Attainment (`goal_attainment_rate`):** Whether the user's actually desired outcome was achieved at all, independently verified against the user's original intent and explicit acceptance criteria.
  - This is strictly distinct from syntactic tool-call success, raw token spend, or cost-per-outcome ratios.
  - A cheap, fast run that fails to deliver the user's actual goal is a **failure**.

### 2.2 Level 2 — Secondary Detailed Dimensions (Strictly Subordinate to Level 1)

Once primary user goal attainment is established and reported transparently, three detailed dimensions diagnose *how well*, *how fast*, and *at what cost* outcomes were achieved:

1. **How much higher quality (`Quality & User Effort`):**
   - **Outcome quality score (`outcome_quality_score`):** Graded separately from binary goal attainment so partial correctness, completeness, and answer fidelity are visible independently of pass/fail.
   - **False promises / contract violations / incorrect claims (`violation_rate` & `contract_violations_total`):** Counted per attempted task across all runs.
   - **User effort (`user_clarification_turns`):** Back-and-forth clarifications or user-correction turns required to reach the outcome.
2. **How much faster (`Speed`):**
   - **End-to-end time to verified desired user outcome:** Wall-clock seconds from user request through discovery, execution, and verification—reported across **both** all attempted tasks and attained-only tasks, alongside separate discovery latency.
3. **How much cheaper (`Cost / Efficiency`):**
   - **End-to-end token and inference spend:** Reported for **all attempted goals** (`all_tasks_total_tokens`, `all_tasks_cost_usd`), **failed goals explicitly** (`failed_goals_count`, `failed_goals_total_tokens`, `failed_goals_cost_usd`), and **per attained goal** (`tokens_per_attained_goal`, `cost_per_attained_goal_usd`), always enforcing `unknown != 0`.

### 2.3 KPI Hierarchy Table & Proposed Illustrative Thresholds

> **Important status notice:** Any numeric figures shown below (such as `+15 pp`, `>= 30%`, `<= 1.2x`, or `<= baseline`) are **working proposals only—NOT owner-approved normative thresholds and NOT empirical observations**. Every row remains strictly marked **`PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED`**.

| Level | Dimension | Metric | Proposed Illustrative Reference (Not Yet Approved) | Baseline Reference | Current Status |
|---|---|---|---|---|---|
| **Level 1 (Primary — North Star)** | **Goal Attainment** | **Verified User Goal Attainment (`goal_attainment_rate`)** | Proposed illustrative reference: `+15 pp` vs. baseline | Plain MCP + full available native tool schemas and server instructions | **`PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED`** |
| **Level 2 (Secondary — Quality & User Effort)** | **Quality & User Effort** | **Outcome Quality (`outcome_quality_score`), Contract Violations (`violation_rate`), & User Effort (`user_clarification_turns`)** | Proposed illustrative reference: `>= 30%` relative reduction in false promises / contract violations / incorrect claims; separate quality score & clarification-turn tracking | Plain MCP + full available native tool schemas and server instructions | **`PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED`** |
| **Level 2 (Secondary — Speed)** | **Speed** | **Median Time to Verified Desired Outcome** (all tasks + attained-only breakdown, including discovery, execution, verification) | Proposed illustrative reference: `<= baseline` median time to verified desired outcome | Plain MCP + full available native tool schemas and server instructions | **`PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED`** |
| **Level 2 (Secondary — Cost / Efficiency)** | **Cost / Efficiency** | **End-to-End Token & Inference Spend** (all goals, failed-goal spend, and per attained goal; `unknown != 0`) | Proposed illustrative reference: `<= 1.2x` baseline tokens per attained goal at same or better goal attainment | Plain MCP + full available native tool schemas and server instructions | **`PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED`** |

### 2.4 Non-Negotiable Methodological Rules

1. **Separate goal attainment from outcome quality:** Always report binary `goal_attainment_rate` separately from continuous `outcome_quality_score` and `violation_rate` / `contract_violations_total`. Never collapse them into one composite score that hides failed user goals.
2. **Never mask failures inside success-only averages:** Every report and harness output MUST present **both** all-tasks metrics (including `failed_goals_count`, `failure_rate_pct`, `all_tasks_total_tokens`, `failed_goals_total_tokens`, `failed_goals_cost_usd`, and all-tasks latency) **and** attained-only breakdowns (`tokens_per_attained_goal`, `cost_per_attained_goal_usd`, attained-only median latency, attained-only outcome quality).
3. **No unapproved thresholds presented as law:** Numeric thresholds remain `PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED` until both formally approved and empirically tested under a compliant live run (`N >= 20` paired novice cold-start tasks across `>= 2` task families, blind grading, and full raw trace bundle).
4. **`unknown != 0` accounting invariant:** Missing provider token usage or unavailable unit pricing must be recorded as `null` / `UNKNOWN`, never coerced to `0` or `0.0 USD`.
5. **Human acceptance remains distinct:** Automated acceptance checks and formal human acceptance are reported separately; automated passes never overwrite `HUMAN_ACCEPTANCE: NOT_EVALUATED`.

---

## Section 3 — Paired Live Inference Evaluation Protocol

### 3.1 Strict A/B Arm Definitions (Non-Hobbled Baseline Rule)

The experiment compares two strictly paired arms over the same underlying product capabilities:

- **Control arm (`baseline_mcp`):** Plain MCP exposing **all available native tool schemas, parameter descriptions, annotations, and native server instructions**. The baseline must **never** be hobbled, stripped of native documentation, or artificially degraded to inflate treatment gains.
- **Treatment arm (`agentx`):** The same MCP surface augmented with AgentX v2 **`compact` discovery** (`agentx_discover({"mode": "compact"})`), **on-demand full contract / targeted scenario detail** (`agentx_discover({"scenario_id": "<id>"})` or `mode="full"`), explicit verification criteria, and optional structured feedback (`agentx_report_feedback`). The harness never calls AgentX tools on the model's behalf.

### 3.2 Parity & Confounder Controls

Every paired trial holds the following variables strictly invariant across `baseline_mcp` and `agentx`:

| Control Dimension | Parity Requirement |
|---|---|
| **Model & provider** | Identical pinned model identifier, API provider, decoding settings, and token/turn/wall-time budgets |
| **Underlying domain tools** | Identical domain handlers, schemas, side-effect guards, and RFC 9457 error semantics |
| **System prompt structure** | Identical role, formatting, and honesty framing; no arm-specific coaching or hint injection |
| **Data & permissions** | Identical initial state fixtures, caller identity, roles, and server-side authorization rules |
| **Session isolation** | Fresh in-memory app instance, fresh conversation context, and reset telemetry per arm execution |
| **A/B task order** | **Deterministic randomized A/B order** (balanced 50/50 split of `baseline_mcp -> agentx` vs. `agentx -> baseline_mcp`, seeded for auditability) to prevent ordering, prompt-cache, or warm-state bias |

### 3.3 Novice Cold-Start Task Design & Minimum Sample Size

- **Real novice cold-start framing:** Tasks must present realistic user goals where an uncoached model encounters the exact failure modes contracts are designed to prevent:
  1. **Ambiguity & scope boundaries:** Underspecified goals requiring selective clarification or explicit `not_for` / `unsupported` disclosure.
  2. **Hidden constraints & side-effect boundaries:** Role-gated mutations, revision/idempotency preconditions (`validate -> plan -> apply -> verify`), and rollback obligations.
  3. **Partial or unknown telemetry:** Missing/stale probes (`UNKNOWN != 0`), silent exclusion counts, and diagnostic-vs.-admission separation.
  4. **Error recovery & platform limits:** Recoverable input errors, non-retryable permission refusals, and external host platform boundaries.
- **Minimum sample size:** **`N >= 20` paired novice cold-start tasks** spanning **`>= 2` distinct task families** (the default scaffold catalog ships with `20` tasks across `4` task families: `read_provenance_ambiguity`, `mutation_boundary_safety`, `telemetry_unknown_honesty`, and `error_recovery_constraints`). Underpowered runs (`N < 20` or `< 2` families) are flagged fail-closed as `UNDERPOWERED / NOT_CONFIRMED`.

### 3.4 Blind Independent Grading & Recorded Metrics

- **Blind to arm:** Before acceptance grading, the harness strips arm identifiers (`baseline_mcp` / `agentx`) and AgentX-only discovery/feedback tool calls from the grading packet, replaces task/arm keys with opaque `blind_id` tokens, and shuffles packet order.
- **Deterministic checks first; no LLM-as-a-Judge as sole grader:** Each task defines objective acceptance checks tied to the user's original intent, paired with an independent outcome-quality rubric and explicit violation rules. Human acceptance is recorded separately when performed.
- **Required per-arm metrics:**
  - **Level 1 (Primary):** `goal_attained` (boolean: user's desired outcome independently verified against intent and acceptance criteria with zero fatal contract violations)
  - **Level 2 — Quality & User Effort:** `outcome_quality_score` (`0.0` to `1.0`, measured separately from `goal_attained`), `answer_correct` (boolean), `contract_violations` (integer count of false promises / contract violations / incorrect claims), `user_clarification_turns` (integer count of user follow-up / correction turns)
  - **Level 2 — Speed:** `discovery_time_s` (seconds spent in discovery before first productive domain execution), `total_latency_s` (end-to-end wall-clock seconds, reported for both all tasks and attained-only tasks)
  - **Level 2 — Cost / Efficiency:** `prompt_tokens`, `completion_tokens`, `total_tokens` (from provider usage metadata; missing usage -> `null`, never `0`), `cost_usd` & `cost_status` (`null` / `UNKNOWN` whenever pricing or usage is unavailable — **`unknown != 0`**), plus explicit **all-tasks**, **failed-goals**, and **attained-only** rollups.

### 3.5 Statistical Inference

All live comparisons report both effect sizes and uncertainty bounds:

1. **Exact McNemar's test** on paired binary `goal_attained` outcomes (Level 1 North Star): reports discordant counts (`b`: AgentX attained & Baseline failed; `c`: Baseline attained & AgentX failed), exact two-sided binomial p-value, and continuity-corrected chi-squared statistic.
2. **Paired bootstrap 95% confidence intervals** (default `10,000` seeded resamples over paired task units):
   - **Level 1:** Verified user goal attainment delta (`pp`)
   - **Level 2 (Quality & User Effort):** Mean outcome quality score delta, relative reduction in contract violations / false promises (`%`), and mean user clarification turns delta
   - **Level 2 (Speed):** Median time to verified desired outcome ratio (`AgentX / Baseline`) and delta (`s`), plus all-tasks median latency delta (`s`)
   - **Level 2 (Cost / Efficiency):** All-tasks total token spend ratio (`AgentX / Baseline`) and tokens per attained goal ratio (`AgentX / Baseline`)

### 3.6 Mandatory Raw Trace Evidence Bundle

No live claim is accepted without an immutable, secret-redacted raw trace evidence bundle containing:

- `manifest.json` — protocol version, random seed, pinned model/provider metadata, timestamp, parity assertions, and `live_inference_status`
- `schedule.json` — complete randomized A/B task execution order
- `traces.jsonl` — raw per-arm execution records (ordered tool call traces, discovery & total latency splits, provider token usage, cost status, separate goal attainment and quality grading outcomes)
- `blind_grading_packets.json` — arm-stripped, shuffled grading packets for independent review
- `report.json` and `report.md` — machine-readable and human-readable statistical summaries with explicit all-tasks + failure + attained-only breakdowns

### 3.7 Reproducible Evaluation Harness

The zero-dependency Python stdlib scaffold lives in [`benchmarks/paired_live_eval.py`](../benchmarks/paired_live_eval.py) with unit tests in [`tests/test_paired_live_eval.py`](../tests/test_paired_live_eval.py).

Generate a deterministic randomized A/B schedule and a strict `PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED` dry-run evidence bundle (zero network calls):

```sh
python benchmarks/paired_live_eval.py --mode dry-run --seed 42 --output-dir ./paired-eval-dry-run
```

Analyze a recorded paired live trace file (`traces.jsonl`) with exact McNemar's test, paired bootstrap 95% CIs, and non-masked all-tasks + failure + attained-only breakdowns:

```sh
python benchmarks/paired_live_eval.py --mode analyze --input ./paired-eval-live/traces.jsonl --seed 42 --bootstrap-samples 10000 --output-dir ./paired-eval-live
```

For the legacy three-case cold-start runner and self-check harness, see [`docs/PAIRED-E2E.md`](PAIRED-E2E.md) and [`benchmarks/paired_e2e_benchmark.py`](../benchmarks/paired_e2e_benchmark.py).

---

## Section 4 — Dogfooding `5. Verification` as the Empirical Data Source

### 4.1 Dogfooding Principle

Empirical tables in [`docs/WHITEPAPER.md`](WHITEPAPER.md) and [`README.md`](../README.md) must not be maintained by hand-copying metrics across prose files. Instead, AgentX dogfoods its own **`5. Verification`** contract section and verification receipts across active AgentX implementations—starting with available public evidence from the three active core products (**AgentX**, **Matryoshka**, and **Shadow Pacer**), without reopening paused products or introducing private paths, identifiers, or internal data.

### 4.2 Strict Methodological Separations

Every extracted summary enforces four non-negotiable boundaries:

1. **Absolute Implementation Effectiveness vs. Comparative AgentX Lift:**
   - **Absolute Implementation Effectiveness** answers whether a concrete AgentX-enabled implementation attained the user's desired outcome on real scenarios (`live_acceptance` / `live_paired_eval`).
   - **Comparative AgentX Lift** attributes incremental improvement specifically to AgentX and may be claimed **only** when a fair paired baseline (`plain MCP + full available native tool schemas and server instructions`) was executed under Section 3 parity rules (`evidence_class = live_paired_eval` with an explicit `baseline_ref`).
2. **`live_paired_eval` / `live_acceptance` vs. `sandbox_diagnostic`:**
   - Sandbox replays, scripted fixtures, and deterministic diagnostic probes (`sandbox_diagnostic`) are tracked separately and are **never** mixed into or presented as live user outcomes (`live_outcome`).
3. **Strict `UNKNOWN` / `NOT_RUN` preservation:**
   - Any unmeasured primary or secondary dimension (`quality`, `user_effort`, `time`, `cost`) remains strictly `UNKNOWN` or `NOT_RUN`—never replaced with `0` and never masking failed goals.
4. **Public-safe provenance:**
   - Extracted summaries include `runtime_digest`, `provenance`, `freshness`, `independent_acceptance`, `method`, and `baseline_ref` (when present) while excluding secrets, private paths, and private organizational metadata.

### 4.3 Reproducible Verification Evidence Extractor

[`benchmarks/extract_verification_evidence.py`](../benchmarks/extract_verification_evidence.py) is a zero-dependency Python stdlib CLI that reads public AgentX contract JSON exports, standalone `5. Verification` receipt JSON files, or active bundled example contracts, enforces the `sandbox_diagnostic` vs. `live_outcome` separation, and emits both JSON and Markdown summaries split into **Absolute Implementation Evidence** and **Comparative Paired-Baseline Lift**:

```sh
python benchmarks/extract_verification_evidence.py --include-bundled-examples --format markdown
```

To extract from explicit public contract or verification receipt JSON files:

```sh
python benchmarks/extract_verification_evidence.py path/to/contract.json path/to/receipt.json --output-json evidence.json --output-md evidence.md
```
