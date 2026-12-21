# Sobol AgentX — a UI framework for LLMs

**The contract and verification layer for LLM-first products (`Human <-> Inference <-> Product`).**

`License: MIT` · `Python 3.11+` · `Core: stdlib` · `Contract: AgentX v2` · `Version: 0.1.0`

Sobol AgentX gives teams building MCP, HTTP, CLI, or GraphQL products a standard way to declare human value, guided scenarios, caller constraints, and verifiable acceptance criteria—closing the gap between raw tool availability and delivered user outcomes. **A successful tool call does not equal delivered human value.**

**AgentX Explorer** is **Swagger + Storybook for AI-native products**: inspect the exact six-part contract a model sees, run read-only examples and counterexamples, and verify structured evidence against acceptance criteria without writing custom frontend code.

![AgentX Explorer showing the six-part contract for a live Shadow Pacer service (LIVE_NATIVE_AGENTX)](docs/images/explorer-live-overview.png)

## Why `Human <-> Inference <-> Product` Needs a Six-Part Contract

Traditional software connects `Human <-> Product`, where a person reads UI labels and checks state directly. LLM-first software connects `Human <-> Inference <-> Product`: a person states an intent, inference invokes tools, and the person needs independent evidence that the outcome succeeded.

| Contract part | Side | What the product declares |
|---|---|---|
| **1. Value** | Human Value | Who benefits, intended outcome, why it matters, and explicit `not_for` scope |
| **2. Scenarios** | Inference Delivery | Supported, gated, and unsupported tasks with steps, examples, and counterexamples |
| **3. Capabilities** | Inference Delivery | Callable tools, HTTP operations, or GraphQL queries with bounded JSON schemas |
| **4. Constraints** | Inference Delivery | Caller roles, permissions, feature flags, policies, and honest limitations |
| **5. Verification** | Human Value | Acceptance criteria, verification method, and evidence status (`NOT_RUN`, `PASSED`, `FAILED`) |
| **6. Feedback** | Inference Delivery | Structured gap and defect reporting with durable local receipts |

**Product-neutral by design:** AgentX has **zero mandatory dependency on Sobol, Matryoshka, or Shadow Pacer**. Any Python, Go, or HTTP/MCP product can implement the AgentX v2 contract and connect to Explorer.

### Runtime evidence in Verification and Feedback

Use `ProductVerification(runtime_conformance=..., ...)` to publish an observation.
List the exact goals that depend on the component in `goal_scope_ids`, including
indirect dependencies. The compact index carries only drift status and freshness
alongside the existing verification summary. Fetch the full observation before
making a decision about a specific goal.

Call `event.accepts_goal(goal_scope_id, observations)` with all relevant observations.
The event must identify that goal and record independent live acceptance. Drift
on a component shared by A and B blocks both. Drift scoped only to A leaves B
unaffected. The SDK evaluates the observation time in UTC and treats the TTL
boundary as expired. Only current exceptions belong in `bounded_exceptions`.
Remove expired entries and collect fresh evidence before reporting convergence.
Include only non-secret configuration and opaque binding identifiers in the
configuration digest.

For product acceptance, classify each scenario as `user_goal` or
`technical_operation`. Give each user goal an `expected_outcome` and at least
one entry in `acceptance_criteria`. Legacy scenarios without a kind remain
readable but block acceptance. A supported scenario can still be `NOT_RUN`.
A full contract claiming `PASSED` needs runtime conformance and scenario
attestations in addition to the evidence summary.

Pin the scenario IDs and component digests before running verification. Pass
the full contract and trusted records for that release to the SDK.

```python
from sobol_agentx import accepts_product

ready = accepts_product(
    contract, goal_scope_id, events, observations,
    required_scenario_ids={"release_review"},
    required_components={"reviewer": reviewer_digest, "worker": worker_digest},
)
```

Every required goal needs one matching live event and a passing attestation
with a unique `attestation_id` and the target `runtime_digest`. Use
`live_acceptance` or `live_paired_eval` for both records. Supply one fresh
`in_memory_digest` observation per component in scope. The caller verifies
the origin of the records and selects the current deployment and run.

For [telemetry v2](schemas/telemetry-event.schema.json), use a de-identified
goal label and distinct opaque performer and verifier IDs. Report unmeasured
cost or duration as `UNKNOWN`, `NOT_RUN`, or null. Version 1 records remain
readable. Explorer accepts optional `telemetry_events` alongside the discovery
catalog and displays them within Verification. Feedback can identify the
affected goal, instance, and desired and observed digests. See the
[executable examples](tests/test_runtime_evidence.py).

## Real-World Scenarios & Products

| Product | Mode | What it demonstrates |
|---|---|---|
| **Editorial Assistant & Game Advisor** | `DETERMINISTIC_SANDBOX` (bundled) | Multi-step mutations with revision checks, rollback, `403` counterexamples, and GraphQL exclusion reporting (`excludedUnknownLevelCount`) |
| **Shadow Pacer** | `LIVE_NATIVE_AGENTX` (Go HTTP/MCP) | Native AgentX v2 contract (`SP-01`–`SP-16`) for quota, routing, DLP, budgets, and policy building over loopback HTTP/MCP with zero Explorer edits |
| **Nightingale Karaoke** | Local live voice MCP (Python) | Voice-driven rehearsal workflow (`prepare_song_for_rehearsal`, `control_live_rehearsal`, `company_mode`, `screen_display_and_widgets`) with explicit host platform-limit disclosures |
| **Matryoshka** | `DETERMINISTIC_SANDBOX` + planned native | Layered inference governance with nine numbered scenarios (`01`–`09`), admission blockers, and individual immunity history (see [Matryoshka Verification](docs/MATRYOSHKA-VERIFICATION.md)) |

## Quickstart (< 2 Minutes)

Requires Python 3.11+ at the root of this checkout:

```sh
python -m pip install ".[graphql]"
python -m playground.server --host 127.0.0.1 --port 18445
```

Open `http://127.0.0.1:18445`, select **Demo Editorial Assistant**, run **Update and publish a catalog article**, and inspect the execution trace and the reader `403` counterexample.

For progressive discovery, start with `GET /api/products/<id>/discover?mode=brief`.
The UTF-8 response fits in 2,048 bytes. It lists scenario IDs and short titles,
capability IDs, total tool count, and verification and feedback flags. The response
`mode` identifies the product's runtime mode. If `truncated` is true, the index
omits entries and the counts still cover the full catalog.

Request `?mode=scenario&scenario_id=<id>` on the same endpoint for one scenario
and its capability and tool descriptors. Unknown scenarios return 404. Invalid
queries return 400. Omit the query to retrieve both full AgentX and baseline
views. Projections limit the response size sent to the caller. Native discovery
still reads the upstream contract and scenario list.

Explorer keeps state in memory by default. To supervise a local instance, pass
`--state-dir <private-directory>` or set `AGENTX_EXPLORER_STATE_DIR`. Use a dedicated
directory writable only by the operator, without symlinks or junctions. A process
lock protects the directory. Clean shutdown removes `explorer.pid`, and the next
start can recover a dead PID. The current snapshot in `manifest.json` records
registration modes and the registry SHA-256 digest. The directory also retains
two generations of 256 KiB lifecycle logs and up to 64 run summaries in `sessions/`.
Session cookies, request bodies and results are excluded from lifecycle records.
Contract bundles without an explicit `feedback_path` store redacted feedback in
`feedback/<product_id>.jsonl` under the state directory. Writes require owner-only
file permissions. Reload and offboard preserve these files.

Set `--release-sha` or `AGENTX_EXPLORER_RELEASE_SHA` to identify the deployed
revision in both health endpoints and the manifest. The flag takes precedence.
Supply 7 to 40 ASCII hexadecimal digits or omit both for `unknown`.

`GET /health` and `GET /api/health` report process uptime, PID, state status,
product counts by origin and a degraded product count without probing backends.
A failed or degraded discovery counts until a successful refresh. Undiscovered
products have no verified live status.

With `--registry-file`, send an empty JSON object (`{}`) using the same Explorer
session cookie or `X-AgentX-Token` as other writes. Both operations are local.

- `POST /api/products/reload-registry` validates the complete file and bundles
  before replacing registrations. Invalid input leaves the active set intact.
- `POST /api/products/{id}/offboard` removes one file registration from memory.
  Startup products are protected. Remove the entry from the file too if it
  should stay offline across reloads and restarts.

Both operations retire removed clients and caches, leave feedback JSONL history
on disk, and return 404 on subsequent requests for removed products. The manifest
lists active products and retains the digest of the last loaded file.

For a core-only local install use `python -m pip install .` (the registry equivalent `pip install sobol-agentx` assumes publication; current package version is `0.1.0`).

<details>
<summary>Connect a live loopback AgentX service (<code>--live-product</code>)</summary>

Pass repeatable `--live-product` flags (or configure `AGENTX_EXPLORER_LIVE_PRODUCTS`) with a numeric loopback origin, explicit port, and token environment variable name:

```sh
python -m playground.server --port 18445 \
  --live-product "shadowpacer_live=http://127.0.0.1:18431,token_env=SHADOWPACER_CONTROL_TOKEN,name=Shadow Pacer (Live)"
```

Open a product directly via `?product=shadowpacer_live`. Checks invoke read-only examples only. If a live service is unreachable, Explorer reports `Unavailable` / `DEGRADED_UNKNOWN` fail-closed and never substitutes a sandbox fixture.

</details>

<details>
<summary>Add your own product (3 steps)</summary>

1. Copy [examples/quickstart_new_product/app.py](examples/quickstart_new_product/app.py) into `examples/<your_product>/app.py` and set a unique `PRODUCT_ID`.
2. Return a fresh `AgentXApp` from `build_app()` with `ProductValue`, `policies`, `ProductVerification`, capabilities, and scenarios (optionally with `ScenarioGuidance` and `EmpiricalComparison`).
3. Restart Explorer—all six contract sections appear automatically without frontend edits. Run over stdio via `python -m examples.quickstart_new_product.app`.

</details>

## Explore the Contract (Explorer Gallery)

All captures below are real, unedited views of AgentX Explorer (`#intro` and `#contract` anchors preserved):

### Live Native Scenario Verification (`LIVE_NATIVE_AGENTX`)
![Live read-only scenario verification on Shadow Pacer showing Partial Data badge and acceptance checks](docs/images/explorer-live-scenario-check.png)

### Fail-Closed Authorization Counterexample (`DETERMINISTIC_SANDBOX`)
![Demo Editorial Assistant reader counterexample returning structured RFC 9457 403 refusal with Constraints panel](docs/images/explorer-sandbox-counterexample.png)

### Technical Inspector & Execution Trace (`DETERMINISTIC_SANDBOX`)
![Demo Game Advisor Technical Inspector showing step-by-step discovery trace, byte counts, and token proxy](docs/images/explorer-inspector-trace.png)

## Progressive Discovery API

Query only what the model needs using `agentx_discover`:

- `agentx_discover({"mode": "compact"})` — product value, caller constraints, verification status, and short scenario summaries.
- `agentx_discover({"scenario_id": "<id>"})` — one detailed scenario, its referenced capabilities, constraints, and matching comparisons (`UNKNOWN_SCENARIO` if filtered or absent).
- `agentx_discover({"mode": "full"})` — complete contract catalog (also returned by `{}` and legacy `view="full"`).

## Architecture, Trust Model & Non-Goals

- **Zero-dependency stdlib core:** Discovery, authorization, bounded JSON Schema validation (depth 20, pattern 256 chars, string 4,096 chars), RFC 9457 structured errors, and local JSONL feedback (8 KiB request / 8 MiB file caps) live in `sobol_agentx`; `[graphql]` adds optional GraphQL support.
- **Safe mutation lifecycle:** High-risk mutations follow `validate -> plan -> apply(expected_revision, idempotency_key) -> verify/doctor` with non-destructive `rollback` and fail-closed `409` stale-revision checks.
- **Server-side caller trust:** `McpServer` binds authorization to a server-supplied `CallerContext` or `caller_resolver`; client `_meta.caller` is ignored.
- **Honest evidence discipline:** `DETERMINISTIC_SANDBOX`, `RECORDED_REPLAY`, and `LIVE_INFERENCE` are strictly separated; product verification starts at `NOT_RUN` and human acceptance stays `NOT_EVALUATED` until independently assessed.
- **Non-goals:** No hosted control plane, no built-in model router or traffic scheduler, no LLM-as-a-Judge grading, no mandatory daemon, and no replacement for organizational developer portals such as Backstage.

## How AgentX Measures Value (Primary vs. Secondary KPIs)

AgentX evaluates product value in a strict two-level hierarchy—**never** reducing human value to token counts, accepted-result cost (ARC), or syntactic tool-call success:

- **Primary Metric (Level 1 — North Star): Verified User Goal Attainment (`goal_attainment_rate`).** Did the user actually get their desired outcome, independently verified against user intent and acceptance criteria?
- **Secondary Detailed Dimensions (Level 2 — Subordinate to Level 1):**
  1. **Quality & User Effort:** Outcome quality (`outcome_quality_score`, measured separately from binary goal attainment), contract violations / false promises (`violation_rate`), and user clarification effort (`user_clarification_turns`).
  2. **Speed:** End-to-end time to verified desired outcome (discovery + execution + verification).
  3. **Cost / Efficiency:** End-to-end token and inference spend across **all attempted goals** and **per attained goal**, with failed-goal counts and spend explicitly reported (never masked inside success-only averages; `unknown != 0` when pricing or usage is absent).

**Dogfooding & honesty status:** Empirical tables in [docs/WHITEPAPER.md](docs/WHITEPAPER.md) and this README are extracted reproducibly from **`5. Verification`** contracts and receipts of active AgentX implementations (**AgentX**, **Matryoshka**, and **Shadow Pacer**) via [`benchmarks/extract_verification_evidence.py`](benchmarks/extract_verification_evidence.py), strictly separating **Absolute Implementation Effectiveness** from **Comparative AgentX Lift** (which requires a fair paired `plain MCP + native discovery/instructions` baseline) and never mixing `sandbox_diagnostic` checks with `live_outcome`. All illustrative numeric reference thresholds remain **`PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED`** (`LIVE_INFERENCE: NOT_RUN`, `HUMAN_ACCEPTANCE: NOT_EVALUATED`). See [docs/WHITEPAPER.md](docs/WHITEPAPER.md) (§6) and [docs/BENCHMARK_METHODS.md](docs/BENCHMARK_METHODS.md).

## Research, Benchmarks & Documentation

- **Whitepaper:** [docs/WHITEPAPER.md](docs/WHITEPAPER.md) — premise, Backstage/MCP related work, research questions, six-part contract architecture, value-first KPI hierarchy (§6), multi-product `LIVE / SANDBOX / PLANNED` matrix, and threats to validity.
- **Benchmark Methods, Archived S0 & Paired Live Protocol:** [docs/BENCHMARK_METHODS.md](docs/BENCHMARK_METHODS.md) — complete unmodified reconciled S0 overhead archive, Level 1/Level 2 KPI hierarchy (`PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED`), paired live inference protocol ([`benchmarks/paired_live_eval.py`](benchmarks/paired_live_eval.py)), and `5. Verification` dogfooding extractor ([`benchmarks/extract_verification_evidence.py`](benchmarks/extract_verification_evidence.py)).
- **S0 Discovery Overhead Microbenchmark:** [docs/benchmarks/s0-discovery-overhead.md](docs/benchmarks/s0-discovery-overhead.md) — scripted `DETERMINISTIC_SANDBOX` protocol overhead measurements from [benchmarks/s0-deterministic-results.json](benchmarks/s0-deterministic-results.json) (explicitly measures wire overhead only, **not** model usefulness; live S0 is `NOT_RUN`, human acceptance is `NOT_EVALUATED`).
- **Paired Cold-Start Protocol:** [docs/PAIRED-E2E.md](docs/PAIRED-E2E.md) — offline self-check (`python -m benchmarks.paired_e2e_benchmark --mode self-check`) and live paired evaluation design.
- **Dogfood Findings & Core Gaps:** [docs/DOGFOOD-FINDINGS.md](docs/DOGFOOD-FINDINGS.md), [docs/SHADOWPACER-CORE-GAPS.md](docs/SHADOWPACER-CORE-GAPS.md), [docs/SHADOWPACER-VERIFICATION.md](docs/SHADOWPACER-VERIFICATION.md), [docs/MATRYOSHKA-CORE-GAPS.md](docs/MATRYOSHKA-CORE-GAPS.md), [docs/MATRYOSHKA-VERIFICATION.md](docs/MATRYOSHKA-VERIFICATION.md).
- **Standards & References:** [docs/DESIGN.md](docs/DESIGN.md), [docs/STANDARDS.md](docs/STANDARDS.md), [docs/OPTIONAL-PACKAGE-SPEC.md](docs/OPTIONAL-PACKAGE-SPEC.md), [docs/MINIMAL-BENCHMARK.md](docs/MINIMAL-BENCHMARK.md), [docs/REFERENCES.md](docs/REFERENCES.md), and [MIT License](LICENSE).

## Developer Setup

```sh
python -m pip install ".[dev]"
python -m pytest -q
python benchmarks/s0_harness.py --mode deterministic
python -m playground.export_static
```
