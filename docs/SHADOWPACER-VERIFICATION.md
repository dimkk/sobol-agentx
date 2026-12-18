# Shadow Pacer paired verification

**Status — NOT_RUN.** The offline sandbox exercises the contract. No paired observations, savings or release approval follow from its results. Review the [component and cutover gates](SHADOWPACER-CORE-GAPS.md) before live trials.

## Reproduce the contract checks

Run `python -m pytest -q tests/test_shadowpacer_adapter.py` from a development install. Discover the product with `agentx_discover`, resolve each ID with `agentx_scenario_detail` and inspect the examples and counterexamples. A fresh reader sees eight supported scenarios, two gated writes and four unsupported boundaries. Only a trusted sandbox identity with `control:write` or `economics:write` may exercise the corresponding lifecycle. In the static replay, gated examples stop at discovery.

The synthetic week has 10,080 one-minute request observations. For work unit `paired`, two attempts consume 11,000 input tokens (10,780 cached) and 350 output tokens. Rates of 10, 1 and 20 USD per million uncached input, cached input and output tokens yield 0.01998 API USD for one accepted result. Try `pending`, `partial` or a stale tariff to see when the answer must be withheld.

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
