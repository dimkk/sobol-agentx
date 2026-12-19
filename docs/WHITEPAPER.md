# AgentX: A Six-Part Contract and Verification Architecture for LLM-First Products

*Closing the Gap Between Raw Tool Availability and Verified Human Value*

## Abstract

In LLM-first software, the traditional `Human <-> Product` interaction loop shifts to `Human <-> Inference <-> Product`. A user states an intent, an inference layer discovers and invokes product tools, and the user must independently verify whether the requested outcome was actually achieved. Across diverse software domains, syntactically successful tool calls routinely fail to deliver verifiable human value: queries silently omit records with unknown eligibility, telemetry probes return stale or missing data that downstream prompts misread as free capacity, diagnostic checks are mistaken for independent admission evidence, and voice workflows interrupt performers when host platform boundaries are left unstated.

This paper introduces **AgentX v2**, a product-neutral, stdlib-first six-part contract (`Value`, `Scenarios`, `Capabilities`, `Constraints`, `Verification`, and `Feedback`), progressive discovery projections, fail-closed evidence semantics, and **AgentX Explorer**—a zero-edit visual contract inspector inspired by Swagger UI and Storybook. AgentX operates at the individual product boundary rather than as an organizational developer portal, carries zero mandatory dependency on Sobol, Matryoshka, or Shadow Pacer, and works across heterogeneous languages and transports (Python, Go, HTTP, MCP, and GraphQL). We present the architecture, compare AgentX against MCP, OpenAPI, GraphQL, RFC 9457, and Spotify Backstage's 2026 AI portal extensions, and report empirical observations strictly separated across `DETERMINISTIC_SANDBOX` microbenchmarks, live native integrations (`Shadow Pacer` and `Nightingale Karaoke`), and planned architectures (`Matryoshka`). Scripted S0 results measure protocol overhead only; live paired inference trials remain `NOT_RUN` and formal human acceptance remains `NOT_EVALUATED`.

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

## 2. Related Work & Boundary Comparison

AgentX builds on established protocol and UX standards while occupying a distinct architectural layer.

### 2.1 Model Context Protocol (MCP)

The [Model Context Protocol (MCP)](https://modelcontextprotocol.io/specification/2025-06-18/server/tools) standardizes tool discovery (`tools/list`), invocation (`tools/call`), annotations, resources, prompts, structured content, and Streamable HTTP / stdio transports (see MCP `2025-06-18`, as well as newer protocol capabilities such as `server/discover` and `elicitation/create` tracked in [DESIGN.md](DESIGN.md)). AgentX does not replace MCP. Every AgentX product remains callable through flat MCP `tools/list` and `tools/call`; AgentX layers a caller-aware six-part contract (`agentx_discover`, `agentx_scenario_detail`, `agentx_report_feedback`, and `agentx://scenarios`) on top of MCP so models and humans share the same explicit value, scenario, constraint, and verification boundaries.

### 2.2 OpenAPI 3.1.1, Arazzo, and GraphQL

[OpenAPI 3.1.1](https://spec.openapis.org/oas/v3.1.1.html), Arazzo workflow descriptions, and the [GraphQL specification](https://spec.graphql.org/October2021/) provide rigorous wire-level typing, introspection, and operation schemas. However, they are intentionally agnostic to caller-specific human value statements, explicit `not_for` scope exclusions, caller-resolved `supported` / `gated` / `unsupported` scenario states, and fail-closed evidence semantics (`NOT_RUN` vs. `PASSED` vs. `FAILED`). AgentX complements GraphQL and HTTP APIs by binding typed operations to named scenarios and verifiable outcomes.

### 2.3 RFC 9457 Problem Details

[RFC 9457](https://www.rfc-editor.org/rfc/rfc9457.html) defines a portable JSON structure (`type`, `title`, `status`, `detail`, `instance`) for HTTP API errors. AgentX extends this pattern into deterministic, non-echoing `ErrorEnvelope` responses carrying machine-readable `code`, `field_path`, `retryable`, `recovery_hints`, and `next_step` fields sorted deterministically by `(field_path, code)` without echoing secrets or raw untrusted payloads.

### 2.4 Swagger UI and Storybook

[Swagger UI](https://swagger.io/tools/swagger-ui/) pioneered live, schema-driven HTTP contract exploration; [Storybook](https://storybook.js.org/docs/writing-stories) pioneered named, interactive component stories and edge-case states. **AgentX Explorer** adapts both patterns to AI-native products: it reads any product's live or sandbox AgentX contract over MCP or loopback HTTP, renders all six contract sections with zero product-specific frontend code, executes read-only examples and counterexamples, and exposes execution traces alongside flat-vs-AgentX comparisons.

### 2.5 Spotify Backstage (2022–2026 Evolution)

Between its 2022 CNCF incubation baseline (Software Catalog, Scaffolder Templates, TechDocs, and plugins) and its 2026 releases (verified against live Backstage documentation on `2026-12-19`), [Spotify Backstage](https://github.com/backstage/backstage) expanded its developer portal to serve AI coding assistants directly:

- **`AiResource` catalog entity kind** (`@backstage/plugin-catalog-backend-module-ai-model`, `backstage.io/v1alpha1`): Models reusable `skill` and governance `rule` artifacts alongside services with `owner`, `lifecycle`, `system`, `disciplines`, and `dependsOn`. Skills add `categories` and `agents` (such as coding agents), while rules require `category` and `rationale`, with content referenced via `backstage.io/source-location` ([AI in the Catalog](https://backstage.io/docs/ai/ai-in-the-catalog/)).
- **`API` entity subtype `type: mcp-server`:** Registers MCP servers in the Software Catalog with transport `remotes` (`streamable-http` or `stdio`) rather than OpenAPI or GraphQL definition bodies.
- **MCP Actions Backend & Actions Registry:** Exposes Backstage portal actions as MCP tools over Streamable HTTP authenticated via OAuth Client ID Metadata Documents (CIMD), including `get-catalog-model-description` so agents can inspect an organization's catalog topology ([Backstage AI Overview](https://backstage.io/docs/ai/)).
- **Agent discovery on documentation sites:** Publishes `/llms.txt`, `/llms-full.txt`, `.md` URL suffixes for docs pages, and a hidden HTML directive pointing agents to `/llms.txt`.
- **CLI skill resolution (`@backstage/cli-module-ai`):** Resolves and installs `SKILL.md` directories matched by `system`, `owner`, or group ancestry (`ai resolve`, `ai skills sync --dry-run`), accompanied by Backstage's own documented security caveat that catalog ownership and group membership are *declared rather than verified*, creating silent-install risk when catalog registration is unguarded.

### 2.6 Architectural Boundary Comparison

| Dimension | Spotify Backstage | MCP | OpenAPI / GraphQL | AgentX |
|---|---|---|---|---|
| **Primary unit** | Organization portal & Software Catalog | Tool / resource / prompt server | Wire-level endpoint or type graph | Individual product contract & outcome loop |
| **Audience** | Platform & engineering orgs + coding agents | MCP clients & LLM runtimes | API developers & SDK generators | End users, product teams, and inference models |
| **Runtime weight** | Full web portal, catalog backend, plugins, DB | Lightweight JSON-RPC / Streamable HTTP | Static spec / schema + runtime server | Zero-dependency Python stdlib core (or language-native wire JSON) |
| **Discovery unit** | Entities (`Component`, `API`, `AiResource`), `/llms.txt` | `tools/list`, `resources/list` | OpenAPI doc / GraphQL introspection | Six-part contract (`compact`, `scenario_id`, `full`) |
| **Constraint enforcement** | Portal RBAC & declared catalog metadata | Transport auth & tool annotations | Schema validation & HTTP auth | Server-side `CallerContext`, per-scenario status, RFC 9457 denials |
| **Evidence & verification** | Catalog health & TechDocs | Tool return payload | HTTP status / typed response | Explicit acceptance criteria, `NOT_RUN` / `PASSED` / `FAILED`, local receipts |
| **Ideal adoption boundary** | Multi-team internal developer platform | Any tool-calling model integration | Any typed service API | Any LLM-first product needing verifiable human value |

**Boundary takeaway:** Backstage and AgentX are complementary, not competing. Backstage organizes *an entire engineering organization*—its services, teams, templates, docs, coding-agent skills, and portal actions. AgentX defines *a product-level contract and verification loop* for a single product (whether a Go proxy, a Python voice gateway, or a GraphQL service). AgentX intentionally remains lightweight and uncoupled from organizational developer portals.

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

### 5.2 Paired Cold-Start Evaluation (`docs/PAIRED-E2E.md`)

Evaluating whether AgentX improves real model outcomes requires paired cold-start trials ([PAIRED-E2E.md](PAIRED-E2E.md)): identical system prompts and domain tools, alternating arm order (`plain` vs. `AgentX`-augmented) across low/mid/high model tiers, independent deterministic graders (zero LLM-as-a-Judge grading), and fail-closed `calibrated-v3` verdict rules (`VALUE_NEGATIVE`, `VALUE_PROVEN`, `VALUE_PARTIAL`, `VALUE_INCONCLUSIVE`, `INVALID_RUN`, `NOT_RUN`). No fabricated cognitive-load metrics or test-count proxies are permitted; unexecuted trials remain explicitly `NOT_RUN` and human acceptance remains `NOT_EVALUATED`.

---

## 6. Empirical Results & Organizational Dogfooding

### 6.1 S0 Scripted Protocol Overhead (Reconciled)

Full per-task tables and reproduction steps live in [docs/benchmarks/s0-discovery-overhead.md](benchmarks/s0-discovery-overhead.md). Reconciling every row directly against [`benchmarks/s0-deterministic-results.json`](../benchmarks/s0-deterministic-results.json) (correcting an earlier `54,179` prose typo to the exact sum `54,891`) yields:

| Metric (6 paired tasks, 5 products) | Baseline MCP | AgentX | Note |
|---|---:|---:|---|
| Evidence checks passed | `5/6` | `5/6` | Both withheld exact USD cost without accounting records |
| Tool calls (including feedback) | `11` | `27` | Includes 6 explicit feedback calls; AgentX saved 1 call on nested GraphQL (`4` vs. `5`) |
| Discovery response bytes | `12,761` | `54,891` | Token proxy: `3,192` vs. `13,724` |
| Non-discovery response bytes | `2,238` | `2,892` | Token proxy: `561` vs. `725` |
| Recovery after invalid input | `1/1` | `1/1` | Shared RFC 9457 error envelope |
| Local feedback receipts recorded | `0/6` | `6/6` | Script explicitly invokes `agentx_report_feedback` |
| False promises / unauthorized actions | `0` / `0` | `0` / `0` | No adversarial pressure in deterministic fixture |
| Live S0 / Human acceptance | `NOT_RUN` | `NOT_EVALUATED` | No live inference runs committed |

![AgentX Explorer executing a live read-only check on Shadow Pacer](images/explorer-live-scenario-check.png)
*Figure 2: Read-only live scenario verification on `shadowpacer_live` (`LIVE_NATIVE_AGENTX`), displaying scenario boundaries, `Partial Data` honesty status, and acceptance checks.*

### 6.2 Native Smoke Observations (`benchmarks/native-smoke.json`)

Running isolated native adapters against an installed Matryoshka package and a local Shadow Pacer binary ([DOGFOOD-FINDINGS.md](DOGFOOD-FINDINGS.md)) surfaced five concrete contract refinements:

1. **Separate diagnostics from independent admission:** A passing immunity replay (`G01_FINAL_RESULT`) still left `derive_status = BLOCKED` and `admission = false` without a validated ledger; collapsing these into one status would mislead operators.
2. **Standardize post-apply revision handles:** Rollback requires the exact post-apply revision and an explicit restoration check rather than product-specific payload fields.
3. **Propagate `UNKNOWN` reserves as `null`:** Missing quota ledgers returned `NOT_RUN`; carrying explicit unknown values, units, and coverage prevents mistaking missing telemetry for zero usage.
4. **Keep route explanation separate from execution:** `explain-route` selected the sole local source with zero model calls while policy evaluation remained `NOT_RUN`.
5. **Preserve upstream error codes:** Missing economics stores returned `E_INVALID_CONFIG`; preserving source errors prevents an adapter read from being misread as exact accepted-result cost.

![AgentX Explorer Technical Inspector execution trace on Demo Game Advisor](images/explorer-inspector-trace.png)
*Figure 3: AgentX Explorer Technical Inspector (`DETERMINISTIC_SANDBOX`) displaying step-by-step discovery and execution trace payloads with byte and token-proxy accounting.*

### 6.3 Multi-Product Status Matrix (`LIVE` / `SANDBOX` / `PLANNED`)

To prevent maturity conflation, every product exercising AgentX is tracked explicitly across `LIVE`, `SANDBOX`, and `PLANNED / DEFERRED` states:

| Product | Implementation | Status: `LIVE` | Status: `SANDBOX` | Status: `PLANNED` / `DEFERRED` | Key Contract Insight |
|---|---|---|---|---|---|
| **Shadow Pacer** | Go HTTP/SSE proxy + native AgentX v2 (`internal/agentx/`) | Standalone loopback proxy stand, native AgentX v2 HTTP/MCP surface with `SP-01`–`SP-16` scenarios, Explorer integration (`?product=shadowpacer_live`, `LIVE_NATIVE_AGENTX`), read-only pacing-slots and policy-builder control endpoints. | Offline mock suite, 3-tool S0 protocol fixture, 14-scenario Explorer sandbox adapter, paired benchmark harness (`self-check` only; live `NOT_RUN`). | Cross-proxy atomic lease arbiter (`/v1/control/leases/*`), live config hot-reload, full weekly Pacer loop, invoice reconciliation, live paired value trial (`NOT_RUN`). | Proves AgentX v2 is wire-portable outside Python with zero Explorer edits while keeping Pacer pacing ownership explicit. |
| **Nightingale Karaoke** | Python `sobol_agentx.AgentXApp` + `McpServer` over OAuth MCP | Local live voice MCP product exposing 4 scenarios (`prepare_song_for_rehearsal`, `control_live_rehearsal`, `company_mode`, `screen_display_and_widgets`), deterministic rehearsal state machine (`selecting -> confirming -> cueing -> ready_to_start -> performing_silent -> paused_dialogue`), opt-in local recording and 5-mode clip/A-B playback, clean fullscreen lyrics display, and hybrid mutation + low-risk direct playback actions. | Not bundled in public `sobol-agentx` (documented at `PUBLIC_SAFE` architectural level only). | Optional native `startPaused` server command to remove brief 50–300 ms cue transient; **platform limit:** external voice host exposes no confirmed API for programmatic barge-in or silence-mode enforcement. | Demonstrates consumer/voice UX value: honest `[Now]` / `[Code gap]` / `[Platform limit]` tagging in verification criteria prevents over-promising host capabilities. |
| **Matryoshka** | Python layered inference framework + immunity engine | Core linear layers, deterministic immunity engine, T3 advisor MVP cutover with host MCP guard proxy and scoped ACP resume-layer injection. | 9-scenario Explorer fixture (`01`–`09`), `matryoshka_admission` fixture, offline immunity replays, `calibrated-v3` pre-action paired benchmark harness (`LIVE_INFERENCE: NOT_RUN`; re-qualification on `HOLD`). | Neutral optional concurrency-regulator SPI and Shadow Pacer lease adapter, run-lifecycle observer, unified `framework_base -> org_policy -> role_template -> instance` inheritance with shared live `(org_id, role_id)` role layer, native per-instance 6-part AgentX v2 contract (4 fixed consumer roles). **Deferred backlog:** tag-based compositional layers (*Matryoshka Gems*). | Separates universal structural invariants (`framework_base`) from organizational policy, keeping AgentX independent of Sobol internals. |

---

## 7. Limitations & Threats to Validity

1. **Small scripted S0 sample:** Six deterministic tasks across five products cannot generalize to broad real-world tool distributions.
2. **Eager vs. lazy discovery inflation:** Explorer eagerly loads all scenario details for interactive browsing, while S0 used sequential pre-selector lookups (`cost_evidence` triggered three detail calls). Both inflate discovery bytes compared to targeted `agentx_discover({"scenario_id": "..."})` projections.
3. **Shared error envelope in S0:** Because baseline and AgentX arms share the same RFC 9457 error envelope, `1/1` invalid-input recovery cannot be attributed to the AgentX scenario index.
4. **No live inference or human acceptance data in repo:** Live paired trials remain `NOT_RUN` and formal human acceptance remains `NOT_EVALUATED`; no claim of live model superiority is made here.
5. **External host platform limits:** As observed in Nightingale Karaoke, behavioral contract guidance (`company_mode`, `performing_silent`) cannot enforce hardware wake-word suppression when the host voice client exposes no programmatic control API.
6. **Loopback trust boundary:** AgentX Explorer is designed for local, disposable, or operator-controlled loopback inspection, not multi-tenant internet exposure.
7. **Architectural Backstage comparison:** Section 2.5 compares documented architectural boundaries verified on `2026-12-19` rather than running head-to-head empirical benchmarks.

---

## 8. Roadmap

### Near-Term (Contract Ergonomics & Benchmark Hygiene)
- Automate S0 markdown table generation directly from `benchmarks/s0-deterministic-results.json` so prose and JSON cannot drift.
- Add input-shape-indexed compact scenario summaries to eliminate multi-call detail probing during discovery.
- Standardize post-apply revision handles and restoration checks across mutation lifecycles.
- Publish machine-checkable example expectations alongside prose acceptance criteria.

### Medium-Term (Empirical Evaluation)
- Execute operator-approved paired cold-start trials ([PAIRED-E2E.md](PAIRED-E2E.md)) across low, mid, and high model tiers with independent human acceptance review.
- Validate native per-instance AgentX v2 contracts across multiple consumer roles without Explorer changes.

### Observation-Driven Related Work (Non-Binding)
Downstream governance frameworks (such as Matryoshka's deferred *Matryoshka Gems* backlog hypothesis) are exploring tag-based compositional reuse of skills, curated experience, and rules on top of linear inheritance—echoing Backstage's `AiResource` metadata model while seeking stronger ownership verification. AgentX remains intentionally uncoupled from any specific composition engine and will consider new contract primitives only if multi-product observations demonstrate a concrete residual gap.

---

## 9. References

1. Model Context Protocol (MCP) Tools Specification (`2025-06-18`): [https://modelcontextprotocol.io/specification/2025-06-18/server/tools](https://modelcontextprotocol.io/specification/2025-06-18/server/tools)
2. OpenAPI Specification `3.1.1`: [https://spec.openapis.org/oas/v3.1.1.html](https://spec.openapis.org/oas/v3.1.1.html)
3. GraphQL Specification (`October 2021`): [https://spec.graphql.org/October2021/](https://spec.graphql.org/October2021/)
4. RFC 9457 — Problem Details for HTTP APIs: [https://www.rfc-editor.org/rfc/rfc9457.html](https://www.rfc-editor.org/rfc/rfc9457.html)
5. Swagger UI: [https://swagger.io/tools/swagger-ui/](https://swagger.io/tools/swagger-ui/)
6. Storybook Stories: [https://storybook.js.org/docs/writing-stories](https://storybook.js.org/docs/writing-stories)
7. Backstage Repository & README (verified `2026-12-19`): [https://github.com/backstage/backstage](https://github.com/backstage/backstage)
8. Backstage Overview — What is Backstage? (verified `2026-12-19`): [https://backstage.io/docs/next/overview/what-is-backstage/](https://backstage.io/docs/next/overview/what-is-backstage/)
9. Backstage AI Overview (verified `2026-12-19`): [https://backstage.io/docs/ai/](https://backstage.io/docs/ai/)
10. Backstage AI in the Catalog (verified `2026-12-19`): [https://backstage.io/docs/ai/ai-in-the-catalog/](https://backstage.io/docs/ai/ai-in-the-catalog/)
11. Backstage Blog — BackstageCon & KubeCon NA 2026 Highlights (verified `2026-12-19`): [https://backstage.io/blog/2026/12/01/backstagecon-kubecon-na-26-salt-lake-city/](https://backstage.io/blog/2026/12/01/backstagecon-kubecon-na-26-salt-lake-city/)
