# Design and boundaries

Sobol AgentX is a UI framework for LLMs. It describes what a person can achieve through a CLI, MCP server, HTTP service or library adapter, how to check the outcome and where the product must stop. The standards and schemas can be applied independently of the optional Python package.

## Three axes of evaluation

| Axis | Responsibility | Review question |
|---|---|---|
| `product` | Domain state, permissions, coverage and mutations | What can the product actually prove or change? |
| `harness_client` | Discovery, lazy search, schema handling, context management, confirmation and sandboxing | Which mechanisms does the client already provide? |
| `model` | Model grade, settings and supported reasoning effort | How do acceptance rate, cost and strong-model regressions vary? |

Keep domain fields with the product. Reuse client features where available. Record model settings in experiments so a change of model does not silently change the contract.

## L0 and P0

**L0, Value & Scenario.** Trace a human need to an outcome and acceptance criteria, then to supported scenarios, capabilities, tool calls and observable evidence. Trace each capability back to the need it serves. Measure cost, latency, errors and human interventions across the entire scenario.

**P0, Value Discoverability.** Test whether a cold-start model can identify useful scenarios, preconditions, limits and a verification path. The first-use experiment in [the benchmark protocol](MINIMAL-BENCHMARK.md) tests this hypothesis. Publishing a catalog alone establishes no improvement.

## Principles

| ID | Design rule | Evidence required |
|---|---|---|
| P1 | Use typed, machine-readable inputs and expose relevant details progressively. | Compare discovery and execution against the native client. |
| P2 | Make state, side effects, errors, coverage and provenance explicit. | Verify observable results and deterministic error ordering. Treat the choice of envelope as a hypothesis. |
| P3 | Optimize cost per accepted outcome (CpAO). | Include retries, verification and human work. Report failures and p50/p95 latency. |
| P4 | Match safeguards to risk. Isolate credentials and make mutations reversible where possible. | Check revisions, idempotency, recovery and wire evidence. Keep read-only paths simple. |
| P5 | Bound recovery and ask for missing information only when it changes the decision. | Enforce termination outside the model. Record actual effort and separate unrun checks from failures. |

## Optional mechanisms

| ID | Mechanism | Reuse decision |
|---|---|---|
| M1 | Discovery and progressive disclosure | Prefer MCP tools, resources, prompts and native lazy search. Use a compact capability index when the client cannot discover tools efficiently. |
| M2 | Semantic metadata and typed constraints | Reuse JSON Schema Draft 2020-12, OpenAPI and ToolAnnotations. Add metadata only when a consumer checks it. |
| M3 | Mutation lifecycle | The product owns validation, planning, application, rollback and verification. Use diagnostics where appropriate. |
| M4 | Errors and coverage | Profile RFC 9457 Problem Details with stable codes, field paths and explicit limits. Measure the effect of formatting separately. |
| M5 | Measurement | Reuse evaluation harnesses such as Inspect AI or Promptfoo. Collect local evidence under an explicit budget. |
| M6 | Elicitation | Prefer native MCP form or URL elicitation. Use a structured fallback on other surfaces and text only when needed. |

A value catalog can map outcomes to supported, gated and unsupported scenarios. Start with native instructions and resources. A separate catalog requires evidence that it improves discovery.

## Classification and residual gaps

| Category | Scope | Examples |
|---|---|---|
| A | Reuse native or open-source functionality | Transport, authentication, GraphQL introspection, validation, evaluation runners |
| B | Apply standards without executable dependencies | Naming, schemas, scenario descriptions, boundaries, checklists |
| C | Adopt optional shared code for a demonstrated gap | Deterministic errors, canonical hashes, lifecycle checks and compact indexes |
| D | Exclude from the shared layer | Product business logic, credential storage, model routing, proxies and hidden telemetry |

Before adding shared code, identify a reproducible failure, document the native baseline, try a standards-only remedy and measure the remaining gap. Compare the smallest implementation against both baselines. Retain it only when the benefit justifies maintenance and integration cost.

## Legacy heuristics and public scope

Keep historical prompt recipes, token targets, question quotas and model-specific workarounds out of normative requirements until independently tested. A model's own success claim cannot establish acceptance. Record missing runs as `NOT_RUN` and their quality as `NOT_EVALUATED`.

Public examples use synthetic data. The core requires no daemon, sidecar or remote telemetry. Applications own deployment, network access, identity and secrets. See [standards](STANDARDS.md), [integration paths](INTEGRATION-PATHS.md) and [package specification](OPTIONAL-PACKAGE-SPEC.md).
