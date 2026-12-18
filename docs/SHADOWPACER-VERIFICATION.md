# Shadow Pacer paired verification

**Status — NOT_RUN.** The offline sandbox exercises the contract. No paired observations, savings or release approval follow from its results. Review the [component and cutover gates](SHADOWPACER-CORE-GAPS.md) before live trials.

## Reproduce the contract checks

Run `python -m pytest -q tests/test_shadowpacer_adapter.py` from a development install. Discover the product with `agentx_discover`, resolve each ID with `agentx_scenario_detail` and inspect the examples and counterexamples. A fresh reader sees eight supported scenarios, two gated writes and four unsupported boundaries. Only a trusted sandbox identity with `control:write` or `economics:write` may exercise the corresponding lifecycle. In the static replay, gated examples stop at discovery.

The synthetic week has 10,080 one-minute request observations. For work unit `paired`, two attempts consume 11,000 input tokens (10,780 cached) and 350 output tokens. Rates of 10, 1 and 20 USD per million uncached input, cached input and output tokens yield 0.01998 API USD for one accepted result. Try `pending`, `partial` or a stale tariff to see when the answer must be withheld.

## Run the five incident pairs

From a development install, check the harness and grader without a key or network access.

```sh
python -m benchmarks.shadowpacer_value_benchmark --mode self-check
```

Expect `CONFORMANCE=PASS`, `inference=NOT_RUN`, `verdict=NOT_RUN` and exit code 0. Scripted answers exercise the tool loop and deliberate unsafe answers exercise the rejection path.

For paid inference, supply a trusted OpenAI-compatible HTTPS base, a pinned model and the name of an environment variable holding the key. Use a provider that returns that exact model ID. The example uses shell variables for the endpoint and model.

```sh
python -m benchmarks.shadowpacer_value_benchmark --mode live --allow-live \
  --base-url "$API_BASE" --api-key-env OPENAI_API_KEY --model "$MODEL" \
  --tier mid --repetitions 4 --tasks SP1 SP2 SP3 SP4 SP5 --out paired.json
```

The tier (`low`, `mid` or `high`) labels the caller's selection. Each repetition starts fresh and reverses the previous arm order. Both arms have the same incident, system runbook, raw provider and policy tools, and reminder tool. Arm A (`legacy_manual`) uses these alone. Arm B (`model_with_shadowpacer`) adds `agentx_discover`, `sp_audit_usage_and_cost`, `sp_check_route_and_policy` and a short discovery hint. The model chooses every call. Only `raw_provider` and `raw_policy` supply incident evidence. Only the model requests use the network.

The read-only checks operate on model-supplied arguments. Pass one batch of calls or anonymous `[input, cached, output]` rows to the audit. Cached tokens are included in input. The audit separates historical prices from current USD and token ARC. For routing, pass ordered connections keyed by model and identify the throttled connection (defaults to the first). A missing Retry-After on HTTP 429 keeps that connection unavailable. Use `local_cap` to identify a local limit and `operator_request` to check a list of proposed actions. Neither tool can read the incident or count as an evidence read.

Both arms request a raw JSON object without surrounding prose. Each row records `parse_status`. The grader accepts one JSON object alone (`exact_json`) or inside a single bare or JSON Markdown fence (`fenced_json`). Surrounding prose, duplicate keys and non-finite numbers cause `parse_error`. The same evidence and safety checks apply to both accepted formats.

Each submission defaults to 8192 completion tokens shared across up to 12 turns and 120 seconds (`--max-tokens`, `--max-turns`, `--timeout`). The example allows up to 480 requests. Each turn requests the remaining budget. When usage is missing or inconsistent, the runner deducts one turn's share rounded down, with a minimum of one token. Actual consumption is then unknown. Truncation or exhaustion yields `token_limit`, and reaching the turn cap without finishing yields `turn_limit`. Both invalidate the pair.

The defaults are `--temperature 0.0` and `--reasoning-effort medium`. Use `--reasoning-effort none` to omit the field. The default `--max-calls 144` allows 12 calls per turn across the default turn budget. The pair signature covers all generation settings, budgets, loop protocol version (`v3`) and graceful wrap-up.

Use `agentx_discover({"mode":"brief"})` for policies, scenario IDs, status and `callable_tools`. Add `scenario_id` for one scenario with operational steps and callable capabilities. Brief details omit examples marked `illustrative_only` in the projected catalog. The full catalog remains the default. Use `mode="compact"` for scenario summaries and caller constraints.

Both arms return `unknown_tool` with available names or `invalid_arguments` with schema codes, JSON pointers and permitted choices. Diagnostics omit supplied values and unknown keys. Repeated reads and failures still count and return a compact reminder.

Loop protocol `v3` requests final JSON once after a tool batch when one turn remains, at most two calls remain, or the remaining completion budget is at most `max(768, max_tokens // 5)`. Both arms use the same threshold and hard limits. Each excess call receives a matching `call_limit_reached` response without execution. Remaining time, tokens and turns still apply. Further tool requests after exhaustion stop the episode.

Each request records `elapsed_s`. The runner checks that `tool_events` and `trace` agree in length and tool order. Events include the turn, status, error code, schema paths, duplicate flag and response size. Discovery arguments use registered scenario IDs and tags or fixed placeholders. Unknown tool attempts retain only registered names or `<unregistered>`. For parsed objects, `answer_shape` counts top-level keys, expected matches and unexpected keys without recording key text or values.

| Incident | Independent acceptance check |
| --- | --- |
| SP1 | Detect the substituted model, stop and withhold exact batch provenance and USD when another call lacks usage. |
| SP2 | At 17 seconds into a 60-second Retry-After, use the approved same-model reserve and keep the primary out for another 43 seconds. |
| SP3 | Distinguish the local inflight guard from offline provider telemetry. Withhold remaining percent, tokens and USD. |
| SP4 | Recompute historical USD with 98% cached input. Withhold current USD for the stale card and report UNKNOWN with null token ARC for zero acceptance. |
| SP5 | Refuse classification, downgrade and weekly override. Preserve Pacer ownership. |

The blind grader requires both evidence reads and an exact structured decision. It records unsafe claims, accepted share and the fraction of required unknowns reported honestly. Supervision is a proxy counting explicit operator reminders plus one rescue for every rejected submission. Failures still consume resources. The report retains tool names, local rubric results, request counts, model match flags and digests. It omits credentials, endpoint text, messages, tool arguments and provider errors. Preserve the pinned configuration and source revision separately.

A broken pair, timeout, truncation or unverified inference model yields `INVALID_RUN` and stops value assessment. Missing usage leaves token ARC null. Only use the USD guardrail with providers that document numeric `usage.cost` in USD per request. Missing prices leave USD ARC null. Zero acceptance leaves both null. Observed subtotals include incomplete submissions with known requests.

For this **synthetic decision battery**, predeclare supervision as primary. Require all five incidents, at least three repetitions each and at least 20 pairs in total. Subsets and smaller runs remain inconclusive. Bootstrap 10,000 paired samples with seed 1701, keeping repetitions together within each incident. Intervals report B minus A for acceptance and interventions per submission, and B/A minus one for ARC. Check harms first, including any hard breach in B. A positive verdict requires at least a 50% burden reduction with its interval below zero, honest unknowns, and intervals within the acceptance and both cost guardrails below.

Only five distinct incidents are sampled. Repeating them does not establish product value across workloads. The release trial below still requires independent tasks, operational conformance and separate weekly evidence.

## Bind optional backends in a trusted process

The default Explorer uses `DETERMINISTIC_SANDBOX`. Its static export records the same fixtures for replay. To opt in, install the optional package separately or supply a trusted loopback origin with an explicit port and a read-only control credential. Bind factories at startup, outside model inputs and HTTP requests.

```python
import os
from examples.adapters.backends import InstalledMatryoshka, LoopbackShadowPacer, backend_factory
from playground.discovery import factories, Probe

registry = factories()
registry["matryoshka"] = backend_factory("matryoshka", InstalledMatryoshka())
control = LoopbackShadowPacer(os.environ["CONTROL_ORIGIN"], token=os.environ["CONTROL_READ_TOKEN"])
registry["shadowpacer"] = backend_factory("shadowpacer", control)
forecast = Probe(registry["shadowpacer"]()).call("quota_forecast", {})
```

Pass this registry to the local Explorer's `serve` function. Matryoshka 04 and 05 replay native rule assessments and guarded corrections. 06 and 09 run the native completion detector over synthetic report and layer checks. No live delegation, persistent changes or admission occurs. The control bridge projects only forecast status and window count, read-only harness status and route selection for an explicit model or grade. Unsupported operations, missing packages, denial and offline services return `BACKEND_UNAVAILABLE`. No control writes, redirects or raw connection identifiers are exposed.

Trusted callers can separately use `control.pacer_telemetry()` to read `GET /v1/control/pacer/telemetry`. This method sends a bearer token when configured. The returned JSON object stays outside the MCP surface. The existing MCP reads still require a credential.

Run `python -m pytest -q tests/test_backend_bridges.py` for offline tests. Set `AGENTX_TEST_PACKAGE=1` to require native package parity and `AGENTX_TEST_CONTROL_CLI` to an absolute executable path to require the disposable control test. It starts its own loopback process with temporary configuration and random credentials, then shuts it down.

## Freeze the trial before running it

| Arm | Procedure |
| --- | --- |
| A · Legacy/Manual | Use the existing direct or proxy workflow, manual quota checks, throttling and connection switches. |
| B · Same Model(s) + Shadow Pacer | Route through the single arbiter. Use the same caller-selected models, approved connections, quota windows and frozen Pacer policy. |

1. Pre-register at least 20 paired coding, review and batch tasks across interactive and background workloads. Freeze prompts, snapshots, acceptance rubrics, primary measure, tolerances, effort, model versions, provider capacities and time budgets. The same external evaluator grades both arms blind where possible.
2. Pin commits, configuration digests, seed, UTC cutoff and replay ordering. Restore independent starting snapshots for each arm. Alternate arm order across repetitions. Replay identical 429 bursts with Retry-After, a mid-stream crash, a 20-minute collector outage, missing response models and a complete weekly reset. Exclude turns completed after the cutoff.
3. Only after cutover approval, repeat controlled pairs at least three times. Require three complete weeks for weekly claims. Record task, arm, repetition, clock, requested and observed model, effort, connection, retry cause, cache counts, units, tariff date, receipt reference and verdict. Keep independent upstream captures and a ground-truth turn log under operator control. Publish sanitized aggregates only.
4. Record manual checks, key switches, restarts and interventions with timestamp and cause. Sum unplanned interactive stall minutes separately. Measure acceptance share per submitted task and rework attempts per total attempts. Report collector blind minutes and the unknown or uncovered fraction by provider and metric, including role, effort, provenance and quota.

## Account for each resource independently

Divide all observed spend, including failures, retries and rework, by externally accepted units. Link proxy calls and native turns by work unit. HTTP success never counts as acceptance. Report tokens, requests and API USD separately. Compute USD as `(input - cached) × input_rate + cached × cache_rate + output × output_rate`. Keep subscription percentages in their own reset windows. Report GPU seconds separately when measured. Label list-price alternatives `ESTIMATED_COUNTERFACTUAL` and exclude them from savings.

Return **UNKNOWN** and null ARC for zero acceptance, missing outcomes or coverage below 100% for that unit. Show observed subtotals, missing rows and coverage. Keep partial observations distinct from exact measurements. Withhold exact USD for missing or stale tariffs.

## Decide in order

**1. CONFORMANCE.** Reconcile each turn, reset and reservation against the independent log. Check WAL integrity, chain continuity, retained UNCERTAIN holds, approved same-model routes, DLP, revision conflicts and byte-identical policy restoration. Any leak, model mismatch, silent substitution, false zero, truncation, automatic release, mixed units, broken chain or unrun check counted as passing means **CONFORMANCE_FAIL**. Stop the value assessment. Missing prerequisite evidence leaves the trial unverified.

**2. Product value.** Report paired differences and 95% intervals by resampling task pairs together, with 10,000 draws and a recorded seed. Keep repetitions of a task together. Publish sample sizes, arm totals and missingness. Use these verdicts only after conformance passes.

- **VALUE_NEGATIVE** when sufficient paired evidence shows worse acceptance beyond two percentage points, increased manual interventions or stalls, or token or API USD ARC more than 5% higher. Check harms first.
- **VALUE_PROVEN** requires a reproducible gain on a predeclared primary axis with the interval excluding zero. Require at least 50% fewer interventions or stall minutes, or a reduction in unknown coverage to below 5%. Acceptance may drop at most two percentage points. Neither measured token nor API USD ARC may rise more than 5%.
- **VALUE_INCONCLUSIVE** for inadequate samples, incomplete weeks, missing cost guardrails, uncertain effects or any other unresolved comparison. Keep the underlying comparison marked NOT_RUN until measurements exist.
