# AgentX: A Six-Part Contract and Verification Architecture for LLM-First Products

*Closing the Gap Between Raw Tool Availability and Verified Human Value*

## Abstract

In LLM-first software, the traditional `Human <-> Product` interaction loop shifts to `Human <-> Inference <-> Product`. A user states an intent, an inference layer discovers and invokes product tools, and the user must independently verify whether the requested outcome was actually achieved. Across diverse software domains, syntactically successful tool calls routinely fail to deliver verifiable human value: queries silently omit records with unknown eligibility, telemetry probes return stale or missing data that downstream prompts misread as free capacity, diagnostic checks are mistaken for independent admission evidence, and voice workflows interrupt performers when host platform boundaries are left unstated.

This paper introduces **AgentX v2**, a product-neutral, stdlib-first six-part contract (`Value`, `Scenarios`, `Capabilities`, `Constraints`, `Verification`, and `Feedback`), progressive discovery projections, fail-closed evidence semantics, and **AgentX Explorer**—a zero-edit visual contract inspector inspired by Swagger UI and Storybook. AgentX operates at the individual product boundary rather than as an organizational developer portal, carries zero mandatory dependency on Sobol, Matryoshka, or Shadow Pacer, and works across heterogeneous languages and transports (Python, Go, HTTP, MCP, and GraphQL). We present the architecture, trace its historical design provenance across empirical agent-interface research and open standards, provide a post-design contemporary boundary comparison with Spotify Backstage's 2026 AI portal extensions, and report empirical observations strictly separated across `DETERMINISTIC_SANDBOX` microbenchmarks, live native integrations (`Shadow Pacer` and `Nightingale Karaoke`), and planned architectures (`Matryoshka`). Scripted S0 results measure protocol overhead only; live paired inference trials remain `NOT_RUN` and formal human acceptance remains `NOT_EVALUATED`.

---

## 1. Motivation & Premise

Direct-manipulation software assumes a two-party loop: `Human <-> Product`. The user sees navigation labels, disabled controls, warning banners, and resulting state directly on screen. When an AI model mediates access, that loop becomes three-party: `Human <-> Inference <-> Product`. The user may never inspect a tool schema or raw payload, while the model sees only what the product explicitly declares over its machine interface.

This structural shift exposes a core engineering problem:

> **A successful tool call does not equal delivered human value.**

Across real product integrations and sandbox dogfooding, four recurring failure modes illustrate why raw tool schemas are insufficient:

1. **Silent exclusion on read queries:** A GraphQL item search returns an empty `items` list with `excludedUnknownLevelCount = 1`. A model that reads only the empty list without inspecting exclusion provenance can falsely tell a player that no upgrades exist, rather than disclosing that an unrated item was excluded.
2. **Stale or missing telemetry treated as zero:** A quota probe returns `UNKNOWN` because upstream provider telemetry is missing or stale. Treating `UNKNOWN` as `0` consumed—or as confirmed available capacity—causes over-commitment and policy violations.
3. **Diagnostic pass conflated with independent admission:** A local immunity replay succeeds (`G01_FINAL_RESULT`), yet `derive_status` returns `BLOCKED` and `admission` remains `false` because no validated independent ledger exists. Collapsing both states into a single green check misleads operators.
4. **Unstated platform boundaries in consumer workflows:** A local voice karaoke gateway completes a song (`finished = true`), yet the external voice host provides no confirmed API for programmatic barge-in suppression. Without explicit `[Platform limit]` disclosures in verification criteria, users are led to expect silence enforcement that the host client cannot guarantee.

Wire-level schemas (JSON Schema, OpenAPI, GraphQL SDL, or flat MCP `tools/list`) specify *how to call* an operation. They do not declare *who the product serves*, *which goals are supported, gated, or unsupported*, *what constitutes acceptable evidence*, or *how defects are reported with durable receipts*. AgentX is designed to close that contract gap without replacing existing transports or tool definitions.

---

## 2. Related Work & Design Provenance

AgentX builds on established protocol standards, empirical agent-interface research, and classic software-engineering and usability methods. It is an engineering synthesis rather than a new scientific discipline. To keep design provenance honest, we strictly separate three categories below: (1) historical foundations adopted or adapted during initial design, (2) what AgentX synthesizes itself, and (3) contemporary post-design comparisons that did not influence AgentX's initial design.

### 2.1 Historical Design Foundations (Adopted & Adapted During Initial Design)

- **Agent-computer interfaces and tool design.** Prior work showed that the interface exposed to a language model changes outcomes independently of model weights (SWE-agent [1], Gorilla [2], API-Bank [3]) and that structured environmental feedback supports iterative recovery (Reflexion [4]). Industry field reports further highlighted flat typed arguments over nested JSON payloads [5], aggressive retries on ambiguous errors [6], cost-per-outcome surprises when cheaper-per-token models burn more tokens [7], token growth from verbose tool payloads [8], and trajectory-level prefix dominance and truncation harm (*Where the Tokens Go* [9]).
- **MCP, tool smells, and progressive disclosure.** Empirical MCP studies documented retrieval as a dominant bottleneck across large tool catalogs (MCP-Bench [10], LiveMCPBench [11]), widespread description smells where naive text expansion adds steps and regressions (*MCP Tool Descriptions Are Smelly!* [12]), non-linear effects of tool granularity (MCP-GRANITE [13]), action-boundary failures and "lucky successes" (*Action Boundary Blindness* [14]), and mixed caching trade-offs for progressive skill loading (*Progressive Disclosure of Agent Skills* [15], *Skill Blocks* [16]). In line with machine-readable signifiers [17] and reuse-first design, AgentX builds directly on native Model Context Protocol (MCP) primitives [18, 19, 20], Agent Skills (`SKILL.md` and Skills over MCP) [21, 22], JSON Schema Draft 2020-12 [23], OpenAPI 3.1.1 and Arazzo [24, 25], GraphQL introspection and Apollo MCP Server [26, 27], RFC 9457 Problem Details [28], and RFC 6901 / 6902 pointers and patches [29, 30].
- **Verification, safety bounds, and negative decisions.** Multi-agent failure taxonomies warned against trusting weak task verification or LLM judges alone (MAST [31]). Evidence on delegation-induced livelocks motivated finite external step, retry, and wall-time budgets (*Livelock in the Agent Harness* [32]). Research on structured error recovery (Findings of ACL 2026 [33], PRFC at Findings of EMNLP 2026 [34]) informed actionable error hints and retry bounds while reminding us that static envelopes remain an unvalidated hypothesis without model training. Work on selective clarification (*Clarify When Necessary* [35]) served as secondary boundary context against arbitrary question quotas. Research on learned model routing (RouteLLM [36]) grounded an explicit **negative design decision**: excluding any embedded model router from the contract library.
- **Value, scenarios, usability, and interactive inspection.** Value-based software engineering (VBSE [37]), Jobs to Be Done (JTBD [38]), scenario-based architecture analysis (ATAM [39]), classic usability heuristics and signifiers (Norman [40], Nielsen [41, 42]), and Goals-Signals-Metrics measurement (HEART [43]) informed how AgentX frames product value, scenarios, and observable outcomes. Interactive inspection in AgentX Explorer borrows its browser workflow from Swagger UI [44] and named example selection from Storybook [45]. Evaluation harnesses such as Inspect AI [46] and Promptfoo [47], checklist standards such as AgentReady [48], and project instruction files such as AGENTS.md [49] remain complementary tools rather than components rebuilt by AgentX.

#### Source-to-Decision Traceability

| Source | Concrete Idea | AgentX Decision | Implementation / Limitations |
|---|---|---|---|
| SWE-agent [1] | Interface design shifts agent success independently of weights | Treat the LLM-facing contract as a first-class engineering layer | `AgentXApp` contract and schemas; coding-scaffold results do not prove lift on arbitrary products |
| Gorilla [2], API-Bank [3] | Grounded live schemas reduce API hallucinations; planning remains hard | Serve caller-specific schemas and separate discovery from execution grading | `agentx_discover`, `agentx_scenario_detail`, paired benchmarks; committed S0 has no live LLM scores |
| Reflexion [4], ACL/EMNLP 2026 [33, 34] | Actionable feedback helps repair; recovery plateaus on repeated errors | Emit bounded `code`, `field_path`, `recovery_hint`, `next_step`, `retryable` | `src/sobol_agentx/errors.py`; paper gains used RL training, so static-envelope lift remains a hypothesis |
| MAST [31] | Specification drift and weak verification drive failures | Forbid LLM-as-a-Judge as sole grader; enforce deterministic checks | `ProductVerification` defaults to `NOT_RUN`; observational taxonomy, not a universal law |
| Livelock study [32] | External schema-valid loops can stall completion | Enforce finite external `max_steps`, `max_retries`, `wall_time_s` | `BudgetGuard` / `aborted_budget` in `lifecycle.py`; stops loops but cannot guarantee success |
| MCP Tool Smells [12], Progressive Disclosure [15], Skill Blocks [16] | Verbose prose hurts; disclosure trades tokens against latency and caching | Separate short value summary, compact index, and lazy scenario detail | 2,048-byte index target in `capabilities.py`; Explorer still loads all details eagerly |
| MCP-GRANITE [13], Action Boundary Blindness [14] | Granularity is non-linear; boundary gaps hide lucky successes | Ban `scenarios / tools` KPI; declare `covered`/`unsupported`/`gated` + counterexamples | `scenarios.py` and five orthogonal benchmark dimensions; narrow benchmark domains |
| Where the Tokens Go [9] | Fixed prefixes dominate input tokens; blind truncation harms accuracy | Track full discovery bytes/tokens; mark truncation explicitly | `truncated`/`total` in `errors.py` and byte/token proxies; live cache study not yet run |
| Microsoft AX cases [5, 7], WorkOS [6], Anthropic [8] | Nested JSON hurts; cheaper tokens can cost more; agents retry hard | Require flat typed args, optimize cost per accepted outcome, bound retries | `schemas/*.schema.json`, `STANDARDS.md`, `paired_e2e_benchmark.py`; small vendor samples |
| RouteLLM [36] | Routing is a learned, preference-data-dependent trade-off | Negative decision: exclude any embedded model router from `sobol-agentx` | Zero routing code in `src/sobol_agentx/`; gateway routing stays out of scope |
| Clarify When Necessary [35] | Optimal clarification depends on ambiguity and user speed-vs-accuracy preference | Reject arbitrary question quotas and total bans; clarify only missing material decisions | `schemas/elicitation-request.schema.json` (1–8 questions, `secrets_requested: false`); QA/NLI domain, not MCP tool calls |
| MCP [18–20], Agent Skills [21, 22], GraphQL [26, 27] | Native discovery, annotations, progressive skills, and typed introspection | Reuse native primitives first; add optional bounded read-only GraphQL adapter | `src/sobol_agentx/mcp/`, `src/sobol_agentx_graphql/`; optional `graphql-core` extra required |
| OpenAPI 3.1.1 / Arazzo [24, 25], JSON Schema [23], RFC 9457 / 6901 / 6902 [28–30] | Declarative HTTP/workflow specs, closed schemas, problem details, pointers, patches | Reuse OpenAPI/Arazzo without custom workflow engine; align errors and 6 closed Draft 2020-12 schemas | `schemas/*.schema.json`, `canon.py`, `errors.py`; stdlib validator covers bundled vocabulary only |
| VBSE [37], JTBD [38], ATAM [39], Norman & Nielsen [40–42], HEART [43] | Value-first outcomes, scenario trade-offs, signifiers, goal-to-metric links | Structure the six-part contract around human value and observable criteria | `product.py` (`ProductValue`), `telemetry-event.schema.json`; adapted by analogy, not proven law |
| Swagger UI [44], Storybook [45] | Interactive schema inspection and named state examples | Build AgentX Explorer over disposable session-scoped MCP factories | `playground/`, `docs/site/`; local inspector only, no production proxy or auth delegation |

### 2.2 Original AgentX Synthesis

No single prior source reviewed during design combined all of the following into one minimal, standard-library-first contract (this combination is AgentX's own engineering synthesis and still requires live empirical validation):

1. **Six-part product contract:** Unifying `Value`, `Scenarios`, `Capabilities`, `Constraints`, `Verification`, and `Feedback` (`contract_version: 2`) while separating a short technical summary from human value and re-enforcing authorization on every call.
2. **End-to-end traceability from human need to verified outcome:** Explicitly enforcing the invariant that a successful tool call does not equal delivered human value.
3. **Cold-start Value Discoverability under a profile-first rule:** Evaluating discoverability against honest baselines with no new schema or runtime by default unless a concrete residual gap is demonstrated.
4. **Five orthogonal expressiveness dimensions:** Measuring scenario coverage, interface width, trajectory depth, parameter complexity, and outcome reliability while explicitly rejecting raw `scenarios / tools` ratios as an anti-gaming KPI.
5. **Fail-closed verification honesty:** Keeping `NOT_RUN` as `NOT_EVALUATED` with null outcome metrics, preventing sandbox replays, protocol checks, or feedback receipts from promoting product verification status, and recording unsupported reasoning-effort requests honestly.
6. **Zero-edit AgentX Explorer over disposable session-scoped MCP factories:** Inspecting permission and risk metadata over the same MCP surface used by models without coupling to local application internals.

### 2.3 Contemporary Comparisons & Subsequent Observations (Post-Design — Explicitly Not Historical Precursors)

**Spotify Backstage (2022–2026)** was *not* part of AgentX's initial research corpus or design provenance. It is included here strictly as a post-design contemporary boundary comparison (verified against live Backstage documentation on `2026-12-19`) and as an independent source of useful architectural ideas—including concepts relevant to future observation-driven compositional layers—without attributing retrospective influence on AgentX's initial design.

Between its 2022 CNCF incubation baseline (Software Catalog, Scaffolder Templates, TechDocs, and plugins) and its 2026 releases [C1, C2, C5], [Spotify Backstage](https://github.com/backstage/backstage) expanded its developer portal to serve AI coding assistants directly:

- **`AiResource` catalog entity kind** (`@backstage/plugin-catalog-backend-module-ai-model`, `backstage.io/v1alpha1`): Models reusable `skill` and governance `rule` artifacts alongside services with `owner`, `lifecycle`, `system`, `disciplines`, and `dependsOn`. Skills add `categories` and `agents` (such as coding agents), while rules require `category` and `rationale`, with content referenced via `backstage.io/source-location` [C4].
- **`API` entity subtype `type: mcp-server`:** Registers MCP servers in the Software Catalog with transport `remotes` (`streamable-http` or `stdio`) rather than OpenAPI or GraphQL definition bodies [C4].
- **MCP Actions Backend & Actions Registry:** Exposes Backstage portal actions as MCP tools over Streamable HTTP authenticated via OAuth Client ID Metadata Documents (CIMD), including `get-catalog-model-description` so agents can inspect an organization's catalog topology [C3].
- **Agent discovery on documentation sites:** Publishes `/llms.txt`, `/llms-full.txt`, `.md` URL suffixes for docs pages, and a hidden HTML directive pointing agents to `/llms.txt` [C3].
- **CLI skill resolution (`@backstage/cli-module-ai`):** Resolves and installs `SKILL.md` directories matched by `system`, `owner`, or group ancestry (`ai resolve`, `ai skills sync --dry-run`), accompanied by Backstage's own documented security caveat that catalog ownership and group membership are *declared rather than verified*, creating silent-install risk when catalog registration is unguarded [C4].

#### Architectural Boundary Comparison

| Dimension | Spotify Backstage (Post-Design Comparison) | MCP | OpenAPI / GraphQL | AgentX |
|---|---|---|---|---|
| **Primary unit** | Organization portal & Software Catalog | Tool / resource / prompt server | Wire-level endpoint or type graph | Individual product contract & outcome loop |
| **Audience** | Platform & engineering orgs + coding agents | MCP clients & LLM runtimes | API developers & SDK generators | End users, product teams, and inference models |
| **Runtime weight** | Full web portal, catalog backend, plugins, DB | Lightweight JSON-RPC / Streamable HTTP | Static spec / schema + runtime server | Zero-dependency Python stdlib core (or language-native wire JSON) |
| **Discovery unit** | Entities (`Component`, `API`, `AiResource`), `/llms.txt` | `tools/list`, `resources/list` | OpenAPI doc / GraphQL introspection | Six-part contract (`compact`, `scenario_id`, `full`) |
| **Constraint enforcement** | Portal RBAC & declared catalog metadata | Transport auth & tool annotations | Schema validation & HTTP auth | Server-side `CallerContext`, per-scenario status, RFC 9457 denials |
| **Evidence & verification** | Catalog health & TechDocs | Tool return payload | HTTP status / typed response | Explicit acceptance criteria, `NOT_RUN` / `PASSED` / `FAILED`, local receipts |
| **Ideal adoption boundary** | Multi-team internal developer platform | Any tool-calling model integration | Any typed service API | Any LLM-first product needing verifiable human value |

**Boundary takeaway:** Backstage and AgentX are complementary, not competing, and evolved independently. Backstage organizes *an entire engineering organization*—its services, teams, templates, docs, coding-agent skills, and portal actions. AgentX defines *a product-level contract and verification loop* for a single product (whether a Go proxy, a Python voice gateway, or a GraphQL service). AgentX remains intentionally uncoupled from organizational developer portals while noting Backstage's `AiResource` model and ownership-verification caveat as valuable independent post-design context for future observation-driven compositional layers.

---

## 3. Research Questions

AgentX's design and evaluation harness are organized around four research questions:

- **RQ1 (Discoverability & Boundary Honesty):** Does a compact product-level projection of value, scenarios, constraints, and verification reduce unsupported promises (such as treating `gated`, `unsupported`, or `UNKNOWN` states as available or zero) relative to flat MCP tool descriptions?
- **RQ2 (Protocol Overhead vs. Outcome Cost):** What is the deterministic byte and tool-call overhead of progressive AgentX discovery (`compact` / `scenario_id` vs. eager `full`), and for which task structures (such as nested GraphQL queries) does scenario-guided discovery offset extra lookup calls?
- **RQ3 (Evidence Separation & Safety):** Does strict separation among capability availability, diagnostic execution, mutation lifecycle verification, and independent human acceptance prevent false-success reporting across heterogeneous products?
- **RQ4 (Cross-Product Portability Without Coupling):** Can a single contract schema (`contract_version: 2`) and a zero-edit Explorer inspect products written in different languages, transports, and domains (Go HTTP/MCP proxy, Python local voice MCP gateway, Python layered governance engine, and GraphQL read adapter) without product-specific frontend logic?

---

## 4. The AgentX Standard & Six-Part Contract Architecture

AgentX models an LLM-first product as two coupled halves—**Human Value** (`1. Value`, `5. Verification`) and **Inference Delivery** (`2. Scenarios`, `3. Capabilities`, `4. Constraints`, `6. Feedback`)—exposed over existing transports:

```mermaid
flowchart LR
    H["Human (Intent & Acceptance)"] --> V["1. Value & 5. Verification (Human Value)"]
    V <--> I["Inference (Model + Runtime)"]
    I <--> D["2. Scenarios, 3. Capabilities, 4. Constraints, 6. Feedback (Inference Delivery)"]
    D <--> P["Product (MCP / HTTP / CLI / GraphQL)"]
    P --> E["Structured Evidence & Local Receipts"]
    E --> H
```

### 4.1 Canonical Contract (`contract_version: 2`)

`AgentXApp.contract_summary()` projects the six parts under `contract_version: 2`, decoupled from the product's own semantic version:

1. **Value:** Declares `audience`, `outcome`, `why`, and explicit `not_for` exclusions, kept separate from the short technical `summary`.
2. **Scenarios:** Enumerates tasks with `supported`, `gated`, or `unsupported` status resolved for the active caller, optional ordered `ScenarioGuidance` steps, runnable examples, counterexamples, and `human_value` criteria.
3. **Capabilities:** Maps scenarios to callable tools, HTTP operations, or GraphQL queries with bounded JSON schemas (depth cap 20, regex pattern cap 256 chars, matched string cap 4,096 chars).
4. **Constraints:** Exposes resolved caller roles, permissions, feature flags, and public product policies alongside per-scenario unavailability reasons. Policy descriptions are informational; authorization executes again on every invocation.
5. **Verification:** Declares `method`, `criteria`, and `status` defaulting to `NOT_RUN` with empty evidence. Transitioning to `PASSED` or `FAILED` requires nonempty evidence, and neither sandbox runs, recorded replays, protocol checks, nor feedback receipts can silently promote product-level verification.
6. **Feedback:** Provides a structured route (`agentx_report_feedback`) for humans or models to report gaps or defects and inspect durable local receipts.

### 4.2 Progressive Discovery & Byte Budgets

To avoid flooding model context windows, AgentX v2 supports progressive projections via `agentx_discover`:

- `agentx_discover({"mode": "compact"})` returns product value, caller constraints, verification status, and concise scenario summaries.
- `agentx_discover({"scenario_id": "<id>"})` takes precedence over `mode` and returns one detailed scenario entry, its referenced capabilities, constraints, and matching verification comparisons (or `UNKNOWN_SCENARIO` with `available_scenario_ids`).
- `agentx_discover({"mode": "full"})` (or legacy `view="full"`) returns the complete catalog.

Standalone `CapabilityIndex` documents (both v1 and v2, discriminated by `version` under [`schemas/capability-index.schema.json`](../schemas/capability-index.schema.json)) enforce a 2,048-byte budget target so compact indexes remain predictable.

### 4.3 Error Semantics, Honesty Invariants, and Mutation Lifecycle

- **Structured errors:** Failures return RFC 9457-aligned `ErrorEnvelope` payloads with `code`, `field_path`, `retryable`, and `recovery_hints`, sorted deterministically by `(field_path, code)`. Callers must never infer authorization from a suggested retry.
- **Honesty tags:** Read responses carry explicit coverage and provenance (`covered`, `unsupported`, `unknown`, `join_blocked`) so missing or stale data cannot be mistaken for zero.
- **Conditional mutation lifecycle:** High-risk state changes follow `validate -> plan(plan_handle) -> apply(expected_revision, idempotency_key) -> verify/doctor` plus non-destructive `rollback`. Plans expire (1-hour default, 1,024-entry cap), apply/verify/rollback bind to the original capability and subject, and stale revisions fail closed with `409`. Low-risk idempotent actions may execute directly when appropriate.

### 4.4 Trust, Privacy, and Language-Neutral Implementation

- **Server-side caller trust:** `McpServer` accepts a trusted `CallerContext` or a zero-argument `caller_resolver` bound to authenticated transport metadata; client-supplied `_meta.caller` is ignored for identity and authorization.
- **Zero-secret discipline:** Schemas, errors, and feedback accept structural `credential_ref` handles only—never bearer tokens, API keys, or personal paths. Local JSONL feedback sinks enforce bounded request (8 KiB) and file (8 MiB) caps.
- **Loopback Explorer safety:** AgentX Explorer connects only to explicitly configured numeric loopback origins (`127.0.0.1` / `[::1]`) with read-only example checks, reporting `Unavailable` / `DEGRADED_UNKNOWN` rather than substituting sandbox fixtures when a live service is unreachable.
- **Optional Python core vs. standalone wire standard:** The reference package (`sobol-agentx` v0.1.0) uses Python 3.11+ stdlib only, with optional `[graphql]`, `[benchmark]`, and `[mcp-sdk]` extras. Because AgentX is a wire contract, non-Python products—such as Go-based Shadow Pacer—implement `contract_version: 2` natively without importing the Python package.

![AgentX Explorer inspecting the live native Shadow Pacer contract over loopback HTTP](images/explorer-live-overview.png)
*Figure 1: AgentX Explorer (`http://127.0.0.1:18445/?product=shadowpacer_live`, `LIVE_NATIVE_AGENTX`) rendering `#intro`, `#contract`, `1. Value`, and `2. Scenarios` directly from a Go service without frontend customization.*

---

## 5. Methodology

AgentX separates execution evidence into three non-interchangeable modes:

1. **`DETERMINISTIC_SANDBOX`:** Reproducible local code and fixture execution with zero network calls.
2. **`RECORDED_REPLAY`:** Static saved snapshots (such as the exported Explorer bundle in `docs/site/`).
3. **`LIVE_INFERENCE`:** Operator-approved calls to pinned models over HTTPS with recorded usage and manual transcript review.

### 5.1 Fair Framing of S0 (`protocol_microbenchmark`)

S0 ([`benchmarks/s0_harness.py`](../benchmarks/s0_harness.py)) is a scripted `DETERMINISTIC_SANDBOX` microbenchmark measuring **protocol overhead only**: tool call counts, discovery response bytes, non-discovery response bytes, `ceil(bytes / 4)` token proxies, error-recovery plumbing, and local feedback receipt emission. Because its deterministic selector knows protocol conventions and both arms share identical domain handlers and RFC 9457 error envelopes, S0 **cannot** estimate natural-language understanding, scenario usefulness, or live inference quality.

### 5.2 Paired Cold-Start & Live Inference Evaluation (`docs/BENCHMARK_METHODS.md`, `docs/PAIRED-E2E.md`)

Evaluating whether AgentX improves real user outcomes requires paired novice cold-start trials ([BENCHMARK_METHODS.md](BENCHMARK_METHODS.md), [PAIRED-E2E.md](PAIRED-E2E.md)): identical system prompt structures, domain tools, data, and permissions; a full, non-hobbled plain MCP baseline (including all available native tool schemas and server instructions) paired against AgentX (`compact` discovery + on-demand full contract + verification/feedback); deterministic randomized A/B task order; independent blind deterministic graders (zero LLM-as-a-Judge as sole grader); separate reporting of primary goal attainment, outcome quality, and failures (never masking failed goals inside success-only averages); exact McNemar's test plus paired bootstrap 95% confidence intervals; and fail-closed `calibrated-v3` verdict rules (`VALUE_NEGATIVE`, `VALUE_PROVEN`, `VALUE_PARTIAL`, `VALUE_INCONCLUSIVE`, `INVALID_RUN`, `NOT_RUN`). No fabricated cognitive-load metrics or test-count proxies are permitted; unexecuted trials remain explicitly `NOT_RUN`, illustrative numeric thresholds remain `PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED`, and human acceptance remains `NOT_EVALUATED`.

---

## 6. Value Hypothesis, KPI Hierarchy & Empirical Status

### 6.1 Product Value Hypothesis & Two-Level KPI Hierarchy

**Value hypothesis:** When an uncoached model interacts with an unfamiliar product under realistic cold-start ambiguity—hidden eligibility constraints, side-effect boundaries, unknown or stale telemetry (`UNKNOWN != 0`), and structured error recovery—flat wire schemas leave critical product semantics implicit. Exposing a concise six-part contract (`compact` discovery plus on-demand `scenario_id` detail, explicit constraints, and objective verification criteria) is hypothesized to help users actually attain their desired outcomes more reliably, with higher quality, lower user effort, faster resolution, and bounded inference cost.

AgentX refuses to collapse user value into raw token spend, accepted-result cost (ARC), or syntactic tool-call success. Evaluation is organized into a strict two-level hierarchy:

- **Level 1 — Primary Metric (North Star): Verified User Goal Attainment (`goal_attainment_rate`).** Whether the user's actually desired outcome was achieved at all, independently verified against the user's original intent and acceptance criteria (not mere tool-call success, not ARC, not token count).
- **Level 2 — Secondary Detailed Dimensions (Strictly Subordinate to Level 1):**
  1. **How much higher quality (`Quality & User Effort`):** Outcome quality (`outcome_quality_score`, measured separately from binary goal attainment), reduction in false promises / contract violations / incorrect claims (`violation_rate`), and reduced user effort / back-and-forth clarifications (`user_clarification_turns`).
  2. **How much faster (`Speed`):** End-to-end time to verified desired user outcome (discovery + execution + verification), reported across both all attempted tasks and attained-only tasks.
  3. **How much cheaper (`Cost / Efficiency`):** End-to-end token and inference spend across **all attempted goals**, **failed goals explicitly**, and **per attained goal** (`unknown != 0` whenever pricing or usage is absent).

**Non-negotiable measurement rules:**
1. **Separate attainment from quality:** Binary `goal_attainment_rate` is always reported separately from `outcome_quality_score` and `violation_rate`.
2. **Never mask failures inside success-only averages:** Every empirical report must disclose failed goal counts and failed-goal token/cost spend alongside attained-only breakdowns.
3. **Illustrative thresholds are proposals, not approved standards:** Any numeric reference figures below (such as `+15 pp`, `>= 30%`, `<= 1.2x`, or `<= baseline`) are working proposals only—explicitly marked **`PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED`**.

| Level | Dimension | Metric | Proposed Illustrative Reference (Not Yet Approved) | Current Status |
|---|---|---|---|---|
| **Level 1 (Primary — North Star)** | **Goal Attainment** | **Verified User Goal Attainment (`goal_attainment_rate`)** | Proposed illustrative reference: `+15 pp` vs. plain MCP + available native discovery/instructions | **`PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED`** |
| **Level 2 (Secondary — Quality & User Effort)** | **Quality & User Effort** | **Outcome Quality (`outcome_quality_score`), Contract Violations (`violation_rate`), & User Clarifications (`user_clarification_turns`)** | Proposed illustrative reference: `>= 30%` relative reduction in false promises / contract violations / incorrect claims; separate quality score & clarification tracking | **`PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED`** |
| **Level 2 (Secondary — Speed)** | **Speed** | **Time to Verified Desired Outcome** (all tasks + attained-only, including discovery, execution, and verification) | Proposed illustrative reference: `<= baseline` median time to verified desired outcome | **`PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED`** |
| **Level 2 (Secondary — Cost / Efficiency)** | **Cost / Efficiency** | **End-to-End Token & Inference Spend** (all goals + failed-goal spend + per attained goal; `unknown != 0`) | Proposed illustrative reference: `<= 1.2x` baseline tokens per attained goal at same or better goal attainment | **`PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED`** |

> **Honesty boundary:** None of the Level 1 or Level 2 metrics above has been empirically measured in live inference yet, and none of the illustrative numeric references is an owner-approved normative threshold. Live paired inference trials remain **`NOT_RUN`** and formal human acceptance remains **`NOT_EVALUATED`**. Complete definitions and reproducible harnesses live in [docs/BENCHMARK_METHODS.md](BENCHMARK_METHODS.md) and [`benchmarks/paired_live_eval.py`](../benchmarks/paired_live_eval.py).

### 6.2 Dogfooding `5. Verification` as the Empirical Data Source

To prevent prose drift and manual number-copying, empirical status reported in this whitepaper and [`README.md`](../README.md) is **dogfooded directly from the `5. Verification` contract sections and verification receipts** of active AgentX implementations—starting with available public evidence from the three active core products (**AgentX**, **Matryoshka**, and **Shadow Pacer**)—via [`benchmarks/extract_verification_evidence.py`](../benchmarks/extract_verification_evidence.py).

Extraction enforces four strict methodological boundaries ([BENCHMARK_METHODS.md, Section 4](BENCHMARK_METHODS.md#section-4--dogfooding-5-verification-as-the-empirical-data-source)):

1. **Absolute Implementation Effectiveness vs. Comparative AgentX Lift:** Whether a concrete AgentX-enabled product achieves real user goals is reported strictly separately from comparative AgentX lift, which may be claimed **only** when backed by a fair paired baseline (`plain MCP + available native discovery/instructions`).
2. **`live_paired_eval` / `live_acceptance` vs. `sandbox_diagnostic`:** Deterministic sandbox replays and diagnostic checks are never mixed into or presented as live user outcomes (`live_outcome`).
3. **Strict `UNKNOWN` / `NOT_RUN` preservation:** Missing primary or secondary measurements remain `UNKNOWN` or `NOT_RUN`—never zeroed out and never hiding failed runs.
4. **Public-safe provenance:** Every extracted record carries `runtime_digest`, `provenance`, `freshness`, `independent_acceptance`, `method`, and `baseline_ref` (when present) with zero private paths, identifiers, or secrets.

### 6.3 S0 Empirical Protocol Overhead (Transparent Negative / Overhead Result)

<!-- BEGIN S0-AUTO-GENERATED: whitepaper-s0-setup -->
Before running live inference, S0 ([`benchmarks/s0_harness.py`](../benchmarks/s0_harness.py)) measured deterministic wire-level protocol overhead across six scripted tasks on five products (`DETERMINISTIC_SANDBOX`, `sandbox_diagnostic`). The complete, unmodified reconciled tables and per-task rows are archived in [docs/BENCHMARK_METHODS.md (Section 1)](BENCHMARK_METHODS.md#section-1--archived-s0-scripted-protocol-overhead-reconciled), [docs/benchmarks/s0-discovery-overhead.md](benchmarks/s0-discovery-overhead.md), and [`benchmarks/s0-deterministic-results.json`](../benchmarks/s0-deterministic-results.json):
<!-- END S0-AUTO-GENERATED: whitepaper-s0-setup -->

<!-- BEGIN S0-AUTO-GENERATED: whitepaper-s0-summary -->
- **Outcome parity (`5/6` vs. `5/6`):** Both arms passed five of six evidence checks and correctly withheld an unverifiable exact-USD figure on the remaining task; invalid-input recovery was `1/1` in both arms because both share the same RFC 9457 error envelope.
- **Measured wire overhead (`11 -> 27` tool calls; `12,841 -> 64,769` discovery bytes):** On deterministic scripted tasks, AgentX added call and byte overhead (`12,841 -> 64,769` discovery response bytes; `2,358 -> 3,012` non-discovery response bytes; `11 -> 27` tool calls including `6` explicit `agentx_report_feedback` calls), reducing calls only on the nested GraphQL task (`4` vs. `5` by avoiding four `graphql_introspect` probes).
- **Why S0 is an overhead floor, not a value measurement:** S0 executes a deterministic script that already knows protocol conventions and input shapes with zero novice cold-start ambiguity, explicitly calls feedback 6 times, and probes pre-selector detail endpoints sequentially. S0 therefore establishes a transparent negative/overhead result for deterministic scripted calls; it **cannot** measure live verified user goal attainment.
<!-- END S0-AUTO-GENERATED: whitepaper-s0-summary -->

![AgentX Explorer executing a live read-only check on Shadow Pacer](images/explorer-live-scenario-check.png)
*Figure 2: Read-only live scenario verification on `shadowpacer_live` (`LIVE_NATIVE_AGENTX`), displaying scenario boundaries, `Partial Data` honesty status, and acceptance checks.*

### 6.4 Upcoming Paired Live Inference Evaluation

To test Level 1 goal attainment and Level 2 quality, speed, and cost honestly without conflating deterministic protocol plumbing with live user outcomes, the upcoming evaluation follows [docs/BENCHMARK_METHODS.md (Section 3)](BENCHMARK_METHODS.md#section-3--paired-live-inference-evaluation-protocol) using [`benchmarks/paired_live_eval.py`](../benchmarks/paired_live_eval.py):

- **Strict A/B pairing with an un-hobbled baseline:** `baseline_mcp` exposes plain MCP plus all available native tool schemas and server instructions; `agentx` adds `compact` discovery, on-demand full contract / `scenario_id` retrieval, and verification/feedback over the exact same underlying tools.
- **Controlled parity and randomized order:** Identical model, provider, underlying tools, system prompt structure, data fixtures, and caller permissions, with deterministic randomized A/B task ordering (`baseline_mcp -> agentx` balanced 50/50 against `agentx -> baseline_mcp`) to eliminate ordering and cache bias.
- **Real novice cold-start tasks at adequate scale:** At least **`N >= 20` paired novice tasks across `>= 2` task families** targeting ambiguity, constraints, side-effect boundaries, unknown telemetry, and error recovery.
- **Blind grading, failure transparency, and raw evidence:** Arm-stripped blind grading packets, separate `goal_attainment_rate` vs. `outcome_quality_score` / `violation_rate`, explicit all-tasks + failed-goal + attained-only reporting, `unknown != 0` cost discipline, exact McNemar's test plus paired bootstrap 95% confidence intervals, and a mandatory redacted raw trace evidence bundle.

### 6.5 Native Smoke Observations (`benchmarks/native-smoke.json`)

Running isolated native adapters against an installed Matryoshka package and a local Shadow Pacer binary ([DOGFOOD-FINDINGS.md](DOGFOOD-FINDINGS.md)) surfaced five concrete contract refinements:

1. **Separate diagnostics from independent admission:** A passing immunity replay (`G01_FINAL_RESULT`) still left `derive_status = BLOCKED` and `admission = false` without a validated ledger; collapsing these into one status would mislead operators.
2. **Standardize post-apply revision handles:** Rollback requires the exact post-apply revision and an explicit restoration check rather than product-specific payload fields.
3. **Propagate `UNKNOWN` reserves as `null`:** Missing quota ledgers returned `NOT_RUN`; carrying explicit unknown values, units, and coverage prevents mistaking missing telemetry for zero usage.
4. **Keep route explanation separate from execution:** `explain-route` selected the sole local source with zero model calls while policy evaluation remained `NOT_RUN`.
5. **Preserve upstream error codes:** Missing economics stores returned `E_INVALID_CONFIG`; preserving source errors prevents an adapter read from being misread as exact accepted-result cost.

![AgentX Explorer Technical Inspector execution trace on Demo Game Advisor](images/explorer-inspector-trace.png)
*Figure 3: AgentX Explorer Technical Inspector (`DETERMINISTIC_SANDBOX`) displaying step-by-step discovery and execution trace payloads with byte and token-proxy accounting.*

### 6.6 Multi-Product Status Matrix (`LIVE` / `SANDBOX` / `PLANNED`)

To prevent maturity conflation, every product exercising AgentX is tracked explicitly across `LIVE`, `SANDBOX`, and `PLANNED / DEFERRED` states:

| Product | Implementation | Status: `LIVE` | Status: `SANDBOX` | Status: `PLANNED` / `DEFERRED` | Key Contract Insight |
|---|---|---|---|---|---|
| **Shadow Pacer** | Go HTTP/SSE proxy + native AgentX v2 (`internal/agentx/`) | Standalone loopback proxy stand, native AgentX v2 HTTP/MCP surface with `SP-01`–`SP-16` scenarios, Explorer integration (`?product=shadowpacer_live`, `LIVE_NATIVE_AGENTX`), read-only pacing-slots and policy-builder control endpoints. | Offline mock suite, 3-tool S0 protocol fixture, 14-scenario Explorer sandbox adapter, paired benchmark harness (`self-check` only; live `NOT_RUN`). | Cross-proxy atomic lease arbiter (`/v1/control/leases/*`), live config hot-reload, full weekly Pacer loop, invoice reconciliation, live paired value trial (`NOT_RUN`). | Proves AgentX v2 is wire-portable outside Python with zero Explorer edits while keeping Pacer pacing ownership explicit. |
| **Nightingale Karaoke** | Python `sobol_agentx.AgentXApp` + `McpServer` over OAuth MCP | Local live voice MCP product exposing 4 scenarios (`prepare_song_for_rehearsal`, `control_live_rehearsal`, `company_mode`, `screen_display_and_widgets`), deterministic rehearsal state machine (`selecting -> confirming -> cueing -> ready_to_start -> performing_silent -> paused_dialogue`), opt-in local recording and 5-mode clip/A-B playback, clean fullscreen lyrics display, and hybrid mutation + low-risk direct playback actions. | Not bundled in public `sobol-agentx` (documented at `PUBLIC_SAFE` architectural level only). | Optional native `startPaused` server command to remove brief 50–300 ms cue transient; **platform limit:** external voice host exposes no confirmed API for programmatic barge-in or silence-mode enforcement. | Demonstrates consumer/voice UX value: honest `[Now]` / `[Code gap]` / `[Platform limit]` tagging in verification criteria prevents over-promising host capabilities. |
| **Matryoshka** | Python layered inference framework + immunity engine | Core linear layers, deterministic immunity engine, T3 advisor MVP cutover with host MCP guard proxy and scoped ACP resume-layer injection. | 9-scenario Explorer fixture (`01`–`09`), `matryoshka_admission` fixture, offline immunity replays, `calibrated-v3` pre-action paired benchmark harness (`LIVE_INFERENCE: NOT_RUN`; re-qualification on `HOLD`). | Neutral optional concurrency-regulator SPI and Shadow Pacer lease adapter, run-lifecycle observer, unified `framework_base -> org_policy -> role_template -> instance` inheritance with shared live `(org_id, role_id)` role layer, native per-instance 6-part AgentX v2 contract (4 fixed consumer roles). **Deferred backlog:** tag-based compositional layers (*Matryoshka Gems*). | Separates universal structural invariants (`framework_base`) from organizational policy, keeping AgentX independent of Sobol internals. |

---

## 7. Limitations & Threats to Validity

<!-- BEGIN S0-AUTO-GENERATED: whitepaper-s0-limitations -->
1. **Small scripted S0 sample:** Six deterministic tasks across five products cannot generalize to broad real-world tool distributions.
2. **Eager vs. lazy discovery inflation:** Explorer eagerly loads all scenario details for interactive browsing, while S0 used sequential pre-selector lookups (`cost_evidence` triggered three detail calls). Both inflate discovery bytes compared to targeted `agentx_discover({"scenario_id": "..."})` projections.
3. **Shared error envelope in S0:** Because baseline and AgentX arms share the same RFC 9457 error envelope, `1/1` invalid-input recovery cannot be attributed to the AgentX scenario index.
<!-- END S0-AUTO-GENERATED: whitepaper-s0-limitations -->
4. **No live inference or human acceptance data in repo:** Live paired trials remain `NOT_RUN` and formal human acceptance remains `NOT_EVALUATED`; no claim of live model superiority is made here.
5. **External host platform limits:** As observed in Nightingale Karaoke, behavioral contract guidance (`company_mode`, `performing_silent`) cannot enforce hardware wake-word suppression when the host voice client exposes no programmatic control API.
6. **Loopback trust boundary:** AgentX Explorer is designed for local, disposable, or operator-controlled loopback inspection, not multi-tenant internet exposure.
7. **Post-design Backstage comparison:** Section 2.3 compares documented architectural boundaries verified on `2026-12-19` as a post-design contemporary observation rather than running head-to-head empirical benchmarks or attributing historical design influence.

---

## 8. Roadmap

### Near-Term (Contract Ergonomics & Benchmark Hygiene)
- Automate S0 markdown table generation directly from `benchmarks/s0-deterministic-results.json` so prose and JSON cannot drift.
- Add input-shape-indexed compact scenario summaries to eliminate multi-call detail probing during discovery.
- Standardize post-apply revision handles and restoration checks across mutation lifecycles.
- Publish machine-checkable example expectations alongside prose acceptance criteria.

### Medium-Term (Empirical Evaluation)
- Execute operator-approved paired live novice cold-start trials ([BENCHMARK_METHODS.md](BENCHMARK_METHODS.md), [`benchmarks/paired_live_eval.py`](../benchmarks/paired_live_eval.py), and [PAIRED-E2E.md](PAIRED-E2E.md)) across low, mid, and high model tiers (`N >= 20` tasks, `>= 2` task families) with blind independent grading, separate goal-attainment vs. quality metrics, non-masked failure accounting, raw trace evidence bundles, and human acceptance review.
- Dogfood `5. Verification` receipts from active AgentX implementations (**AgentX**, **Matryoshka**, **Shadow Pacer**) through [`benchmarks/extract_verification_evidence.py`](../benchmarks/extract_verification_evidence.py) to keep whitepaper and README evidence reproducible without hand-copied figures.
- Validate native per-instance AgentX v2 contracts across multiple consumer roles without Explorer changes.

### Observation-Driven Related Work (Non-Binding)
Downstream governance frameworks (such as Matryoshka's deferred *Matryoshka Gems* backlog hypothesis) are exploring tag-based compositional reuse of skills, curated experience, and rules on top of linear inheritance—echoing Backstage's `AiResource` metadata model while seeking stronger ownership verification. AgentX remains intentionally uncoupled from any specific composition engine and will consider new contract primitives only if multi-product observations demonstrate a concrete residual gap.

---

## 9. References

### 9.1 Historical Design References (Used During Initial Design)

1. Yang, J., Jimenez, C. E., Wettig, A., Lieret, K., Yao, S., Narasimhan, K., & Press, O. (2024). *SWE-agent: Agent-Computer Interfaces Enable Automated Software Engineering*. NeurIPS 2024. <https://arxiv.org/abs/2405.15793>
2. Patil, S. G., Zhang, T., Wang, X., & Gonzalez, J. E. (2024). *Gorilla: Large Language Model Connected with Massive APIs*. NeurIPS 2024. <https://doi.org/10.52202/079017-4020>
3. Li, M., et al. (2023). *API-Bank: A Comprehensive Benchmark for Tool-Augmented LLMs*. EMNLP 2023. <https://aclanthology.org/2023.emnlp-main.187/>
4. Shinn, N., Cassano, F., Gopinath, A., Narasimhan, K., & Yao, S. (2023). *Reflexion: language agents with verbal reinforcement learning*. NeurIPS 2023. <https://doi.org/10.52202/075280-0377>
5. Microsoft Developer Blog (2026). *Don't rewrite your CLI for agents*. <https://developer.microsoft.com/blog/dont-rewrite-your-cli-for-agents/>
6. Paktiti, M. / WorkOS (2026). *Agent experience: How to design products that agents can actually use*. <https://workos.com/blog/agent-experience-oujuh>
7. Mastykarz, W. / Microsoft Developer Blog (2026). *Not all model upgrades are upgrades*. <https://developer.microsoft.com/blog/not-all-model-upgrades-are-upgrades/>
8. Anthropic (2025). *Writing effective tools for agents — with agents*; *Code execution with MCP*. <https://www.anthropic.com/research/writing-tools-for-agents> and <https://www.anthropic.com/research/code-execution-with-mcp>
9. Tran, T. (2026). *Where the Tokens Go: A Measured Anatomy of LLM Agent Trajectory Costs*. REALM 2026 Workshop (ACL Anthology). <https://aclanthology.org/2026.realm-1.24/>
10. Wang, Z., et al. (2025). *MCP-Bench: Benchmarking Tool-Using LLM Agents with Complex Real-World Tasks via MCP Servers*. arXiv preprint. <https://arxiv.org/abs/2508.20453>
11. Mo, G., et al. (2025). *LiveMCPBench: Can Agents Navigate an Ocean of MCP Tools?* arXiv preprint. <https://arxiv.org/abs/2508.01780>
12. Hasan, M. M., Li, H., Rajbahadur, G. K., Adams, B., & Hassan, A. E. (2026). *Model Context Protocol (MCP) Tool Descriptions Are Smelly!* arXiv preprint. <https://arxiv.org/abs/2602.14878>
13. Paschalides, D., Symeonides, M., Pallis, G., & Dikaiakos, M. D. (2026). *MCP-GRANITE Benchmark: GRANularity Interface TEsting for MCP-Based LLM Agents*. MASCOTS 2026 (author copy on arXiv). <https://arxiv.org/abs/2609.24161>
14. Wang, Z., Yu, B., Xu, J., & Li, Z. (2026). *Action Boundary Blindness: When LLM Agents Cannot Tell Where One Action Ends and Another Begins*. ACL 2026. <https://aclanthology.org/2026.acl-long.1711/>
15. Zhang, G., et al. (2026). *Report: Progressive Disclosure of Agent Skills*. arXiv preprint. <https://arxiv.org/abs/2609.35692>
16. Nakasuji, H. (2026). *Skill Blocks: How Should an Agent Load Its Skill?* arXiv preprint. <https://arxiv.org/abs/2608.14943>
17. Vachtsevanou, D., Ciortea, A., Mayer, S., & Lemée, J. (2023). *Signifiers as a First-class Abstraction in Hypermedia Multi-Agent Systems*. AAMAS 2023. <https://arxiv.org/abs/2302.06970>
18. Model Context Protocol (2025). *Specification: Server Tools* and *Lifecycle*. <https://modelcontextprotocol.io/specification/2025-06-18/server/tools> and <https://modelcontextprotocol.io/specification/2025-06-18/basic/lifecycle>
19. Model Context Protocol Blog (2025). *Server Instructions: Giving LLMs a user manual for your server*. <https://blog.modelcontextprotocol.io/posts/2025-11-03-using-server-instructions/>
20. Model Context Protocol (2024–2026). *Specification repository* and announcement. <https://github.com/modelcontextprotocol/modelcontextprotocol> and <https://www.anthropic.com/news/model-context-protocol>
21. Agent Skills (2026). *Open specification (`SKILL.md`)*. <https://github.com/agentskills/agentskills>
22. Model Context Protocol Skills Working Group (2026). *Skills over MCP extension overview*. <https://modelcontextprotocol.io/extensions/skills/overview>
23. JSON Schema (2020–2026). *Draft 2020-12*. <https://json-schema.org/draft/2020-12>
24. OpenAPI Initiative (2024). *OpenAPI Specification 3.1.1*. <https://spec.openapis.org/oas/v3.1.1.html>
25. OpenAPI Initiative (2026). *Arazzo Specification*. <https://github.com/OAI/Arazzo-Specification>
26. GraphQL Foundation (2021). *GraphQL Specification (October 2021)*. <https://spec.graphql.org/October2021/>
27. Apollo GraphQL (2026). *Apollo MCP Server*. <https://github.com/apollographql/apollo-mcp-server>
28. Nottingham, M., Wilde, E., & Dalal, S. (2023). *RFC 9457: Problem Details for HTTP APIs*. IETF. <https://www.rfc-editor.org/rfc/rfc9457.html>
29. Bryan, P., Zyp, K., & Nottingham, M. (2013). *RFC 6901: JavaScript Object Notation (JSON) Pointer*. IETF. <https://www.rfc-editor.org/rfc/rfc6901.html>
30. Bryan, P., & Nottingham, M. (2013). *RFC 6902: JavaScript Object Notation (JSON) Patch*. IETF. <https://www.rfc-editor.org/rfc/rfc6902.html>
31. Cemri, M., et al. (2025). *Why Do Multi-Agent LLM Systems Fail?* arXiv preprint. <https://arxiv.org/abs/2503.13657>
32. Hasan, M., Khan, A., Rashid, H., Billa, M. M., et al. (2026). *Livelock in the Agent Harness: Delegation-Induced Liveness Failure in LLM Systems*. arXiv preprint. <https://arxiv.org/abs/2612.09306>
33. Su, J., et al. (2026). *Failure makes the agent stronger: Enhancing Accuracy through Structured Reflection for Reliable Tool Interactions*. Findings of ACL 2026. <https://aclanthology.org/2026.findings-acl.618/>
34. Yu, B., Shen, T., & Chen, L. (2026). *PRFC: Learning Progressive Recovery from Function Calling Errors for Tool-Using LLMs*. Findings of EMNLP 2026. <https://aclanthology.org/2026.findings-emnlp.1762/>
35. Zhang, M. J. Q., & Choi, E. (2025). *Clarify When Necessary: Resolving Ambiguity Through Interaction with LMs*. Findings of NAACL 2025. <https://aclanthology.org/2025.findings-naacl.306/>
36. Ong, I., et al. (2025). *RouteLLM: Learning to Route LLMs with Preference Data*. ICLR 2025. <https://arxiv.org/abs/2406.18665>
37. Boehm, B. W. (2003). *Value-based software engineering*. ACM SIGSOFT Software Engineering Notes, 28(2). <https://doi.org/10.1145/638750.638776>
38. Christensen, C. M., Hall, T., Dillon, K., & Duncan, D. S. (2016). *Know Your Customers' "Jobs to Be Done"*. Harvard Business Review. <https://hbr.org/2016/09/know-your-customers-jobs-to-be-done>
39. Kazman, R., Klein, M., Barbacci, M., Longstaff, T., Lipson, H., & Carriere, J. (1998). *The Architecture Tradeoff Analysis Method (ATAM)*. CMU/SEI-98-TR-008. <https://www.sei.cmu.edu/documents/1186/1998_005_001_16646.pdf>
40. Norman, D. (2008). *Signifiers, not affordances*. JND.org / ACM Interactions 15(6). <https://jnd.org/signifiers-not-affordances/>
41. Nielsen, J. (1994). *10 Usability Heuristics for User Interface Design*. Nielsen Norman Group. <https://www.nngroup.com/articles/ten-usability-heuristics/>
42. Nielsen, J. (2006). *Progressive Disclosure*. Nielsen Norman Group. <https://www.nngroup.com/articles/progressive-disclosure/>
43. Rodden, K., Hutchinson, H., & Fu, X. (2010). *Measuring the User Experience on a Large Scale: User-Centered Metrics for Web Applications* (HEART). CHI 2010. <https://doi.org/10.1145/1753326.1753687>
44. Swagger UI. *Interactive API documentation*. <https://swagger.io/tools/swagger-ui/>
45. Storybook. *Writing stories*. <https://storybook.js.org/docs/writing-stories>
46. UK AI Security Institute. *Inspect AI*. <https://github.com/UKGovernmentBEIS/inspect_ai>
47. Promptfoo. *LLM evaluation and red-teaming framework*. <https://github.com/promptfoo/promptfoo>
48. AgentReady. *Open specification for agent-ready products*. <https://github.com/agentready-org/standard>
49. AGENTS.md. *Open instruction format for coding agents*. <https://github.com/agentsmd/agents.md>

*Note on terminology:* For background on the term "Agent Experience (AX)" (distinct from academic experience-learning papers), see Biilmann (2025), *Introducing AX: Why Agent Experience Matters*, <https://biilmann.blog/articles/introducing-ax/>.

### 9.2 Contemporary / Post-Design Comparison References (Not Historical Design Precursors)

- **[C1]** Backstage Repository & README (verified `2026-12-19`): <https://github.com/backstage/backstage>
- **[C2]** Backstage Overview — What is Backstage? (verified `2026-12-19`): <https://backstage.io/docs/next/overview/what-is-backstage/>
- **[C3]** Backstage AI Overview (verified `2026-12-19`): <https://backstage.io/docs/ai/>
- **[C4]** Backstage AI in the Catalog (verified `2026-12-19`): <https://backstage.io/docs/ai/ai-in-the-catalog/>
- **[C5]** Backstage Blog — BackstageCon & KubeCon NA 2026 Highlights (verified `2026-12-19`): <https://backstage.io/blog/2026/12/01/backstagecon-kubecon-na-26-salt-lake-city/>
