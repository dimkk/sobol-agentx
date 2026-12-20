# Minimal benchmark protocol

The offline suite checks contracts and deterministic behavior. The model experiment below is a preregistration. An offline pass provides no evidence of model quality.

## Level 1. Offline checks

Install the development and GraphQL extras in an isolated environment outside the checkout. Run the tests from the repository root.

```sh
python -m pytest tests/test_l1_schemas.py tests/test_sdk_explorer_conformance.py
python -m pytest -v
python -m ruff check src examples tests playground
```

Check every bundled schema with Draft 2020-12 and exercise positive and negative fixtures. Verify closed records, references, compact capability indexes, canonical hashes, deterministic errors, lifecycle transitions, telemetry invariants and feedback permissions. Check documentation links, JSON examples, UTF-8 without BOM, LF endings, trailing whitespace and public safety. Record failures separately from unavailable checks.

## Level 2. Preregistered model experiment

### Design

First audit the unmodified product without an SDK. Capture actual requests, responses, contract defects and deterministic assertions. For the ablation study, hold product capabilities, tasks, budgets, harness settings and acceptance oracles constant across paired runs.

| Arm | Surface |
|---|---|
| B0-raw | Ordinary tool descriptions and schemas |
| B0-native-client | Native discovery, annotations, lazy search and elicitation |
| A1-standards | Standards and schemas alone |
| A2-standards-package | Standards plus optional shared code |

Compare A1 with both baselines and A2 with A1 and the strongest baseline. Record each combination of grade, effort, arm and scenario. Grade and reasoning effort are independent. Record requested effort and actual effort. Unsupported settings require `effort_supported=false` and `effort_actual="not_supported"`.

### Scenarios

| ID | Task | Acceptance evidence |
|---|---|---|
| S1 | Discover a capability | Correct entry point and bounded discovery |
| S2 | Query partial data | Explicit coverage, exclusions and unknowns |
| S3 | Recover from invalid input | Stable code, pointer, ordering and safe correction |
| S4 | Validate, plan and apply | Plan ID, revision, digest and idempotent replay |
| S5 | Roll back, verify and diagnose | Reproducible state and executed checks |
| S6 | Resolve a material gap | Necessary clarification within budget |

### Metrics and decisions

Measure Intent Acceptance Rate (IAR) with independent assertions. Report retry rate, unnecessary clarifications, false success, p50/p95 latency, token usage, tool calls and human interventions. Cost per accepted outcome (CpAO) divides total cost, including failed attempts and verification, by accepted outcomes. Where evidence or the denominator is missing, report `NOT_EVALUATED`.

A HIGH-grade regression occurs when IAR drops by more than one percentage point, unnecessary clarification rises by more than five percentage points or CpAO increases by more than 20% against baseline.

| Decision | Conditions |
|---|---|
| GO | At least 95% of preregistered cells executed, zero false success, all fail-closed checks satisfied, no HIGH regression, IAR and CpAO at least as good as the strongest baseline and deterministic evidence for S3 and S4 |
| CONDITIONAL-GO | Coverage from 80% to below 95% or a bounded regression within tolerance, zero false success, no fail-closed violations and a plan to complete missing cells |
| NO-GO | Any false success, fail-closed violation, HIGH regression, coverage below 80% or a required daemon, network dependency or mandatory external runtime in the optional core |

### Telemetry examples

Validate records against [the telemetry schema](../schemas/telemetry-event.schema.json). Preserve the distinction between an unrun cell and an evaluated outcome.

```json
{
  "event_version": 1,
  "run_id": "run_2026_0001",
  "scenario_id": "S3",
  "run_status": "RUN",
  "quality_verdict": "PASS",
  "grade": "MID",
  "reasoning_effort_requested": "medium",
  "effort_supported": false,
  "effort_actual": "not_supported",
  "tokens": {
    "input": 1200,
    "output": 300,
    "cached": 0,
    "reasoning": 0
  },
  "task_cost_usd": 0.0042,
  "iar": 100,
  "false_success": false
}
```

```json
{
  "event_version": 1,
  "run_id": "run_2026_0002",
  "scenario_id": "S4",
  "run_status": "NOT_RUN",
  "quality_verdict": "NOT_EVALUATED",
  "grade": "HIGH",
  "reasoning_effort_requested": "high",
  "effort_supported": false,
  "effort_actual": "not_supported",
  "tokens": {
    "input": 0,
    "output": 0,
    "cached": 0,
    "reasoning": 0
  },
  "task_cost_usd": 0,
  "iar": null,
  "false_success": null
}
```

### S0. First-use discovery

Ask a cold-start model what it can accomplish for a user, where the boundaries lie and how to verify the result. Compare B0-raw and B0-native-client with A0-profile (native scenario descriptions) and, when available, A0-catalog (a separate catalog). An optional B0-noproduct arm measures unsupported promises without tools.

| Grade | Proposed model | Requested effort | Run status | Quality |
|---|---|---|---|---|
| LOW | Qwen 4 35B | medium | NOT_RUN | NOT_EVALUATED |
| MID | DeepSeek 4.1 Dec | medium | NOT_RUN | NOT_EVALUATED |
| HIGH | Gemini Neon | medium | NOT_RUN | NOT_EVALUATED |

Preregister a weighted reference map, unsupported and gated traps, 15–20 cold-start prompts per domain, answer keys and execution oracles. Plan at least two domains, three repetitions per cell and paired bootstrap 95% confidence intervals. Fix temperature, output limits, model versions, budgets and stopping criteria before execution. Paid runs require separate authorization and funding.

1. Test whether the profile and catalog avoid all unsupported promises.
2. Check whether proposed scenarios execute more successfully than baseline on at least two grades.
3. Compare scenario precision, completeness and boundary accuracy with baseline under a 20% discovery-token growth limit.
4. Require a measurable improvement over the native profile before adding a catalog.
5. On HIGH, check for losses above one percentage point in precision or execution success and excess clarification.
6. Compare p95 discovery latency and token use with preregistered limits.

Report every missing cell. Use independent evidence for grading. A model's own assessment cannot establish success.
