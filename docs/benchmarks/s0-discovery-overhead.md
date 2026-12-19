# S0 Discovery Overhead Microbenchmark

> **Scope warning (`kind: protocol_microbenchmark`, `mode: DETERMINISTIC_SANDBOX`):**
> S0 is a scripted protocol microbenchmark. Its deterministic selector measures wire bytes, tool call counts, error-recovery plumbing, and local feedback receipts. It **cannot** evaluate scenario usefulness, natural-language discovery, or LLM inference quality. Live S0 is **`NOT_RUN`**; human acceptance is **`NOT_EVALUATED`**.

## Overview

S0 runs [six paired deterministic tasks](../../benchmarks/s0-deterministic-results.json) across five products (`demo_game_advisor`, `demo_editorial_assistant`, `matryoshka`, `shadowpacer`, and `quickstart_release_gate`), each starting with a fresh in-memory app instance.

Both arms (`baseline` and `agentx`) share identical domain handlers, schema validation, permission enforcement, RFC 9457 error envelopes, and lifecycle tools. The flat baseline arm removes only the three AgentX protocol tools (`agentx_discover`, `agentx_scenario_detail`, and `agentx_report_feedback`).

## Reconciled Totals

All figures below are computed directly from [`benchmarks/s0-deterministic-results.json`](../../benchmarks/s0-deterministic-results.json):

| Metric (6 paired tasks, 5 products) | Baseline MCP | AgentX | Note |
|---|---:|---:|---|
| Evidence checks passed | `5/6` | `5/6` | Both arms correctly withheld exact USD cost without accounting records |
| Tool calls (including feedback) | `11` | `27` | Includes 6 explicit `agentx_report_feedback` calls in the AgentX arm |
| Discovery response bytes | `12,761` | `54,891` | Reconciled directly from JSON (`11,869 + 10,448 + 10,084 + 7,703 + 9,372 + 5,415`; corrects an earlier prose typo of `54,179`, a +712-byte difference) |
| Discovery token proxy (`ceil(bytes / 4)`) | `3,192` | `13,724` | Sum of per-task ceiling token proxies recorded in JSON |
| Non-discovery response bytes | `2,238` | `2,892` | Token proxy: `561` vs. `725` |
| Recovery after invalid input | `1/1` | `1/1` | Both arms share the same RFC 9457 error envelope |
| Local feedback receipts recorded | `0/6` | `6/6` | Script explicitly invokes `agentx_report_feedback` in the AgentX arm |
| False promises / unauthorized actions | `0` / `0` | `0` / `0` | Deterministic fixtures contain no adversarial prompting |

## Per-Task Breakdown

Exact per-row metrics from [`benchmarks/s0-deterministic-results.json`](../../benchmarks/s0-deterministic-results.json):

| Product | View | Passed | Tool Calls | Discovery Bytes | Discovery Token Proxy | Response Bytes | Response Token Proxy | Feedback Receipt |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `demo_game_advisor` | `baseline` | Yes | 5 | 4,332 | 1,083 | 307 | 77 | No |
| `demo_game_advisor` | `agentx` | Yes | 4 | 11,869 | 2,968 | 416 | 104 | Yes |
| `demo_editorial_assistant` | `baseline` | Yes | 1 | 3,101 | 776 | 486 | 122 | No |
| `demo_editorial_assistant` | `agentx` | Yes | 4 | 10,448 | 2,612 | 595 | 149 | Yes |
| `matryoshka` | `baseline` | Yes | 1 | 2,634 | 659 | 247 | 62 | No |
| `matryoshka` | `agentx` | Yes | 4 | 10,084 | 2,521 | 356 | 89 | Yes |
| `shadowpacer` (quota) | `baseline` | Yes | 1 | 1,084 | 271 | 280 | 70 | No |
| `shadowpacer` (quota) | `agentx` | Yes | 4 | 7,703 | 1,926 | 389 | 98 | Yes |
| `shadowpacer` (cost) | `baseline` | No | 1 | 1,084 | 271 | 246 | 62 | No |
| `shadowpacer` (cost) | `agentx` | No | 6 | 9,372 | 2,343 | 355 | 89 | Yes |
| `quickstart_release_gate` | `baseline` | Yes | 2 | 526 | 132 | 672 | 168 | No |
| `quickstart_release_gate` | `agentx` | Yes | 5 | 5,415 | 1,354 | 781 | 196 | Yes |

## Interpretation & Methodological Limits

1. **Nested GraphQL savings vs. flat tasks:** On `demo_game_advisor`, the AgentX scenario example skipped four sequential `graphql_introspect` probes, reducing total tool calls from `5` to `4` (even including feedback). On single-call flat tasks, discovery and feedback overhead increased both call count and byte volume.
2. **Sequential detail probing in `shadowpacer` (cost):** The cost task issued three sequential `agentx_scenario_detail` calls because `benchmarks/s0_harness.py` pins the pre-selector protocol surface (`ProtocolSurface` without `mode="compact"` or direct `scenario_id` lookup). Targeted `agentx_discover({"scenario_id": "..."})` projections reduce this overhead in v2 clients.
3. **Why both arms scored `5/6`:** The exact-dollar cost task requires accounting records that do not exist in the fixture. Both arms returned `UNKNOWN` rather than fabricating a dollar amount, which is the correct boundary behavior even though it does not satisfy an exact-USD criterion.
4. **Why S0 does not measure model value:** The deterministic selector knows protocol conventions, both arms share identical RFC 9457 error envelopes (so `1/1` recovery cannot be attributed to AgentX discovery), and feedback receipts reflect scripted submission rather than user satisfaction. For live model evaluation methodology, see [Paired Cold-Start Protocol](../PAIRED-E2E.md) and [Dogfood Findings](../DOGFOOD-FINDINGS.md).

## Reproduction

- **Harness:** [`benchmarks/s0_harness.py`](../../benchmarks/s0_harness.py)
- **Committed dataset:** [`benchmarks/s0-deterministic-results.json`](../../benchmarks/s0-deterministic-results.json)
- **Deterministic reproduction command:**

```sh
python benchmarks/s0_harness.py --mode deterministic
```

- **Live runner (disabled by default):** Requires an OpenAI-compatible HTTPS endpoint (`S0_CHAT_URL`), credentials (`S0_KEY`), pinned model identifiers (`S0_LOW`, `S0_MID`, `S0_HIGH`), and explicit opt-in (`S0_ALLOW_PAID=YES`). No live results are committed in this repository.
