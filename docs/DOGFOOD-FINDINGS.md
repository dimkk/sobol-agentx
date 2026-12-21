# What the adapters exposed

## Evidence from separate runs

S0 is a **protocol_microbenchmark**. Its scripted calls measure protocol overhead. They cannot establish whether a model discovers useful scenarios or benefits from AgentX.

The committed S0 and Pages recordings use the installed AgentX wheel, the optional GraphQL engine and isolated fixtures. A separate native smoke run used the installed Matryoshka package and an isolated ShadowPacer binary with a disposable profile. To repeat that run, install the optional package in the sandbox environment, set `AGENTX_SANDBOX_CLI` to a trusted local executable and run `python -m benchmarks.native_smoke`. The command refuses fixture results. The native evidence is in `benchmarks/native-smoke.json`.

| Exercise | Observation | Consequence for AgentX |
|---|---|---|
| Matryoshka immunity | The G01_FINAL_RESULT replay qualified. With no validated ledger, derive_status returned BLOCKED and admission stayed false. | Separate capability availability, diagnostic results and independent evidence. A single green state would mislead. |
| Role change | The in-memory stand verified a revision change and restored the observer. The real package handled immunity and status only. | Rollback needs the current revision. AgentX returns product-specific revision fields in data. Standardize a post-apply handle and a restoration check. |
| ShadowPacer quota | The CLI forecast returned NOT_RUN with no ledger. The advice harness was disabled. | Carry unknown values, units, coverage and reasons through discovery. An unknown reserve is null. Pacer retains pacing authority. |
| Route | validate-config succeeded. explain-route selected the sole local source for LOW with zero model calls. Policy pack evaluation was NOT_RUN. | Keep route explanation separate from execution and policy verification. |
| Accepted-result cost | The CLI returned E_INVALID_CONFIG without an economics store. Usage, reconciliation and accepted units were unavailable. | Preserve source errors. A successful adapter read does not establish exact ARC. |
| Release gate | Both views rejected a negative count and accepted a corrected count of two. Both reported hold. | The baseline inherits the same problem details. This test cannot attribute recovery to the AgentX index. |

The CLI was used for forecast, harness pacing advice and accepted-result cost. The HTTP equivalents for the latter two are `/v1/control/harness/pacing-advice` and `/v1/control/accepted-result-cost`. A standalone HTTP `/forecast` route was not confirmed. No live service was contacted, no reservation made, and no paid usage reconciled.

## Failures and costs

<!-- BEGIN S0-AUTO-GENERATED: dogfood-s0-summary -->
Both deterministic arms failed the exact-dollar task, each scoring 5/6. Returning UNKNOWN was the correct boundary response but did not satisfy the exact-value criterion. A separate sandbox story passes when it preserves that unknown. The GraphQL task took 5 calls in flat mode and 4 with AgentX including feedback. Across 6 tasks, AgentX used 27 calls versus 11 and 60,867 discovery bytes versus 12,841. 6 of its calls were feedback submissions. Human acceptance and model behavior remain unmeasured.
<!-- END S0-AUTO-GENERATED: dogfood-s0-summary -->

## Changes worth testing next

1. Let callers request a small scenario summary keyed by required input shape. The cost story required three detail lookups. The full inspector eagerly loads every detail.
2. Define machine-checkable examples alongside prose. The Explorer currently uses a local convention for dotted field checks. Editing an example changes its inputs but retains its original expectations. Prose about stale revisions and permissions needs independent tests.
3. Add a portable permissions and lifecycle descriptor. A remote tools list omits denied tools. Only the local registry supplies complete policy metadata. Generic clients cannot safely infer which identity to assume.
4. Distinguish receipt delivery from human acceptance. Receipt coverage rose to six because this script explicitly submits feedback. No claim about user satisfaction follows.
5. The stdlib validator supports the schema vocabulary used by the demos and bundled contracts. Schemas using other assertions need a separate validator. The optional GraphQL engine is required to run the game demo.
