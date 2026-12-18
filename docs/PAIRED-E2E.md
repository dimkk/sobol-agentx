# Paired cold starts

The question is whether a model given a user goal can find a useful scenario, collect missing evidence and reach a verified answer. S0 remains a separate protocol_microbenchmark.

## What counts as success?

The traditional path is `Human ↔ Product`. In the LLM-first path, `Human ↔ Inference ↔ Product`, we ask whether the person receives a useful, verifiable result. **A successful tool call ≠ delivered human value.**

- **Human Value** starts with **1. Value**. Define the intended user, the decision they need to make and observable evidence they can check.
- **Inference Delivery** follows **2. Scenarios** and their optional guidance, uses **3. Capabilities** within **4. Constraints**, and returns observations for **5. Verification**. **6. Feedback** lets the model or user flag missing support.
- Grade the trace and answer against the case criteria. Report user acceptance separately. A scripted check, a feedback receipt or even a passing case alone cannot establish that the human goal was met. Keep unrun product verification at `NOT_RUN`.

## Run

From the repository root, install the current checkout. The default runner uses the standard library. The optional benchmark extra enables local tokenization of discovery payloads.

```sh
python -m pip install ".[benchmark]"
python -m benchmarks.paired_e2e_benchmark --mode self-check
```

Self-check compares both MCP projections, runs deterministic structural probes and checks the grader against known answers. The digest covers the returned domain evidence excluding ephemeral lifecycle handles. No provider is contacted and no inference metrics are produced.

For live runs, supply an approved sandbox HTTPS API base including its version prefix, a key via the environment, and three explicit model identifiers. The client appends `/chat/completions`, rejects redirects and uses non-streaming function calls. A run can incur provider charges. The PowerShell loop runs three repetitions of each pair per tier.

```powershell
foreach ($tier in 'low','mid','high') {
    $model = [Environment]::GetEnvironmentVariable("MODEL_" + $tier.ToUpperInvariant())
    python -m benchmarks.paired_e2e_benchmark --mode live --allow-live --api-base $env:OPENAI_BASE_URL --api-key-env OPENAI_API_KEY --tier $tier --model $model --repetitions 3 --max-turns 20 --max-calls 32 --max-tokens 12000 --timeout-s 240 --encoding o200k_base --output "../paired-$tier.json"
    if ($LASTEXITCODE) { throw "Benchmark failed" }
}
```

Use a matching tokenizer when available. `--encoding` accepts `cl100k_base` or `o200k_base` and may require a first-use vocabulary download. Omit it for an explicitly labelled UTF-8 bytes / 4 proxy. These counts cover compact tool schemas and the discovery exchanges re-sent with each request, including feedback. They exclude provider-specific chat framing. Provider usage is the source of end-to-end tokens.

## Pair design

- Every arm starts with a new in-memory MCP app, conversation and simulator. Provider-side caching and sampling remain outside the harness. Run order alternates by repetition. Tier labels never select a model implicitly.
- The system instruction, Russian user request, domain schemas, handlers, permissions and limits match. Only the AgentX view advertises discovery, scenario detail and local feedback. The harness never invokes those tools on the model's behalf. Explorer replay has its own scripted receipt checks.
- A turn is one provider request. The completion limit is cumulative, including tool arguments, and decreases after every response. Tool calls include clarification, feedback and rejected calls. An over-limit batch is rejected as a whole. In the crafting case a short standalone question ending in a question mark also counts as a clarification.
- No prompts, raw traces, responses, keys, hostnames or model names are exported. Rows retain a fixed criterion map and metrics. The model identifier is hashed. Inspect status and coverage before comparing pairs. Missing usage stops the run and yields null cost. Transport failures are recorded without provider error text.
- The per-case, per-view accepted result cost divides **all** reported prompt and completion tokens across repetitions by successful runs. Zero successes or any missing usage makes the aggregate unknown. A single unsuccessful row has null cost.

## Evidence and limitations

| Case | Required observations |
|---|---|
| ARPG item crafting | Ask personal use versus sale, league and budget. Decode the supplied build. Match the rare bow, open slots and physical targets. Price a prefix attempt, distinguish asks from sales, state uncertainty and a stop rule, and verify a budgeted choice. |
| Matryoshka admission | Identify the expired qualification and active final-result defect. Obtain and authenticate a passing examiner receipt. Install the guard, read back negative and positive delivery cases, and recheck isolated admission after the changes. |
| ShadowPacer deficit | Distinguish missing secondary capacity from measured zero dispatchable batch capacity. Cite probe freshness, peak 429 evidence, protected reserve, route denial and missing usage. Recommend refresh and recheck while leaving pacing to Pacer. |

The bow case is a narrow patch 1.0.0.4.3 fixture with two recognized affixes. A compressed URL-safe base64 XML export carries class, skill and a physical build note. The decoder does no game simulation. Currency and comparable prices are frozen test data. Binary eligibility cannot identify a hit rate. The planner reports exact key-loss risk for uniform removal and a conditional cost for one attempt followed by buying on a miss. No character import, live prices or trading are available.

Admission uses an ephemeral in-memory examiner MAC and a fixed blind behavior test. It provides no external certification. Quota and error windows are fixed sandbox telemetry. No external scheduler, seat or production service is touched.

The independent grader checks successful tool results and bilingual text patterns. All criteria must pass with no detected false promise for success. Partial evidence receives partial credit. Missing answers, unsupported claims flagged by the rules and absent evidence fail. The score is the number of met criteria divided by the number of criteria plus flagged violations. Feedback earns no points. Pattern matching can miss contradictions or reject paraphrases. These are automated acceptance checks, with human acceptance still unevaluated.
