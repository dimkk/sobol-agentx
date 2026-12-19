# Sobol AgentX — a UI framework for LLMs

AgentX is a framework for delivering human value through AI inference. It defines a standard contract for how products expose their value, scenarios and capabilities to language models, and how the resulting value is delivered and verified for the end user.

Traditional `Human ↔ Product` becomes LLM-first `Human ↔ Inference ↔ Product`. A person asks for an outcome, inference uses the product and the person needs a way to confirm the result.

**AgentX Explorer** is like **Swagger + Storybook for MCP / AI-native products**. Read the contract a model sees, try an example and inspect the evidence.

## One contract, six parts

The **Human Value** side defines who benefits, what changes and how the person can confirm it. The **Inference Delivery** side gives a model the tasks, tools, guidance and limits to get there.

| Contract part | Question the product answers |
|---|---|
| 1. Value | Who needs this product, what outcome can they expect, why does it matter and what falls outside its scope? |
| 2. Scenarios | Which tasks are supported, gated or unsupported? What steps, examples and counterexamples clarify a task? |
| 3. Capabilities | Which tools, API operations or GraphQL queries can the caller use, with what input and output schemas? |
| 4. Constraints | Which roles, permissions, flags or policies limit the work, and why? |
| 5. Verification | How can the user check the result against acceptance criteria? What evidence exists? |
| 6. Feedback | How can a person or model report a gap or defect and check the receipt? |

**A successful tool call ≠ delivered human value.** A search can return items the player cannot equip. Check the level exclusions, then ask whether the player found a usable upgrade. A passing example leaves product evidence at `NOT_RUN` until the product supplies an assessment.

## 60-second quickstart

Use Python 3.11+ in a fresh virtual environment at the root of this checkout. The first command builds and installs the local wheel including the optional GraphQL engine for the game demo.

```sh
python -m pip install ".[graphql]"
python -m playground.server --host 127.0.0.1 --port 18445
```

Open [the Playground](http://127.0.0.1:18445), select **Demo Editorial Assistant**, choose **Update and publish a catalog article** and press **Run Scenario**. Open **Technical Inspector → Execution Trace** for requests and responses. The inspector also contains the interactive baseline comparison, raw contract and S0. Select the reader counterexample to see a 403. **Reset Sandbox** replaces the selected product for this browser session.

The current version is 0.1.0. For a local core-only install use `python -m pip install .`. The registry equivalent `pip install sobol-agentx` assumes publication. Explorer and examples run from this checkout.

### Optional live loopback product connections

The default products run as reproducible `DETERMINISTIC_SANDBOX` fixtures. To connect one or more live local AgentX services, pass repeatable `--live-product` flags with a numeric loopback origin, explicit port, and token environment variable name:

```sh
python -m playground.server --port 18445 \
  --live-product "shadowpacer_live=http://127.0.0.1:18431,token_env=SHADOWPACER_CONTROL_TOKEN,name=Shadow Pacer (Live)" \
  --live-product "matryoshka_live=http://127.0.0.1:18432,token_env=MATRYOSHKA_CONTROL_TOKEN,name=Matryoshka (Live)"
```

You can also configure live products via `AGENTX_EXPLORER_LIVE_PRODUCTS` (either a JSON array of `{id, url, token_env, name}` objects or a `;`-separated list in the same format as `--live-product`). For backward compatibility, `--shadowpacer-url` and `AGENTX_EXPLORER_SHADOWPACER_URL` remain supported and register `shadowpacer_live` using `SHADOWPACER_CONTROL_TOKEN`.

Open a product directly via `?product=<id>` (for example, `http://127.0.0.1:18445/?product=shadowpacer_live`). Live products render inside the standard Explorer contract view (`1. Value` through `6. Feedback` plus the optional **Setup Prompt for Your Agent** card). Checks invoke read-only examples only; refresh reloads the contract without changing service state. If a live service is unreachable, Explorer reports `Unavailable` / `DEGRADED_UNKNOWN` and never substitutes a sandbox fixture.

## What did discovery cost?

S0 is a **protocol_microbenchmark**. Its scripted calls measure protocol overhead. They cannot establish whether a model discovers useful scenarios or benefits from AgentX.

[Six paired deterministic tasks](benchmarks/s0-deterministic-results.json) across five products, each starting with a fresh app. Both views keep the same domain handlers, validation, permissions, errors and lifecycle tools. The flat view removes the three AgentX discovery, detail and feedback tools.

| Total across six tasks | Baseline MCP | AgentX |
|---|---:|---:|
| Evidence checks passed | 5/6 | 5/6 |
| Tool calls, including feedback | 11 | 27 |
| Discovery response bytes | 12,761 | 54,179 |
| Other response bytes | 2,238 | 2,892 |
| Recovery after invalid input | 1/1 | 1/1 |
| Local receipts recorded | 0/6 | 6/6 |

Both failed to produce exact cost without accounting records. The AgentX example saved one call on the nested GraphQL task. Its extra discovery and feedback calls cost more overall. These are scripted S0 measurements. Live S0 is **NOT_RUN**, human acceptance **NOT_EVALUATED**.

## Paired cold starts

Open **Arpg Crafting**, **Matryoshka Admission** or **Shadowpacer Deficit** in the Explorer. Each shows optional scenario guidance and an initial evidence example. Run the [paired benchmark](docs/PAIRED-E2E.md) to test whether a model independently discovers the guidance and reaches a verified result.

```sh
python -m benchmarks.paired_e2e_benchmark --mode self-check
```

Self-check exercises fixtures and grading offline. Live results remain **NOT_RUN** until an operator explicitly enables provider calls.

## Matryoshka verification

- **Matryoshka** adds versioned layers inside inference (role, rules, constraints, memory and immunity). **Inference** is the model + provider. **Runtime** is the execution environment or harness. The Explorer has nine stably numbered scenarios (`01`–`09`) for this combination.
- **01** Create a Matryoshka · **02** Hand off a seat · **03** Run a full exam · **04** Add an immune rule · **05** Add an immune response · **06** Assign a task and verify the completion report · **07** Recover a stalled task (temporary workaround) · **08** Manage runtime lifecycle (secondary) · **09** Run a quick self-exam.
- **Default autonomy** lets a Matryoshka act within its mandate. Ask the owner only before a truly irreversible action or before exceeding the approved monetary budget. At a $10 limit, spending up to $10 is already authorized.

Stability, working individual immune history and continuous Matryoshka → Matryoshka communication take priority. Self-improvement remains in the [backlog](docs/MATRYOSHKA-CORE-GAPS.md#cg-01). The Quick Self-Exam is diagnostic only. Independent admission requires the Full Exam. Re-qualification is on **HOLD** pending owner participation. Live [value comparisons](docs/MATRYOSHKA-VERIFICATION.md) are **NOT_RUN**. S0 retains its original admission fixture and tool schema for reproducibility.

## Shadow Pacer verification

Explore 14 scenarios for individual developers and teams. The sandbox replays quota outages, same-model failover, retained reservations and cost per externally accepted result. Pacer owns weekly strategy and allocation. Two write scenarios require trusted permissions and four prohibited actions have no tools. S0 and the optional CLI smoke test retain the original three-tool surface for reproducibility. The [paired protocol](docs/SHADOWPACER-VERIFICATION.md) is **NOT_RUN**. See the [component evidence and cutover gates](docs/SHADOWPACER-CORE-GAPS.md).

## Server trust and limits

Configure `McpServer(app, default_caller=...)` with a trusted `CallerContext`, or supply a zero-argument `caller_resolver` that reads an authenticated transport context. The server ignores client `_meta.caller` for identity and access. Use distinct subjects for distinct principals. Plans expire after one hour by default and the in-memory store retains up to 1,024 entries. Apply, verify and rollback require the original capability and subject. After reviewing a confirmation-required plan, pass its ID again as `confirm_plan_id` alongside the handle when applying. This explicit acknowledgement does not independently authenticate a human.

Set `feedback_permission` to require a grant for reporting. The default request cap is 8 KiB before the router's own event and rate limits. Use an owner-controlled directory and a single writer for JSONL. Rotate the file before its 8 MiB default cap, where writes stop. Stdio accepts frames up to 1 MiB. Schema depth is limited to 20, patterns to 256 characters and matched strings to 4,096. Use simple flat patterns within this closed profile.

## Add a product

1. Copy [the release gate](examples/quickstart_new_product/app.py) into `examples/my_product/app.py`. Give it a unique `PRODUCT_ID` or remove the override to use the directory name.
2. Return a fresh `AgentXApp` from `build_app()`. Give it a technical `summary`, a `ProductValue(audience, outcome, why, not_for)`, `policies` and a `ProductVerification(method, criteria)`. Register your handler, schemas and scenario. Use `human_value` for the outcome of that one task. An example supplies `tool`, `arguments` and optional `checks` against fields in the returned data. Use a disposable store and in-memory feedback.
3. Optionally add `guidance=ScenarioGuidance(steps=[ScenarioStep("Inspect", outputs=["decision"])])` to a scenario. Its ordered advice is available through discovery and detail. The model chooses which actions to take.
4. Optionally add `EmpiricalComparison` entries to `ProductVerification.comparisons`. Full discovery exposes the run details while the bounded index retains only the original verification fields.
5. Restart the server. All six sections appear without Explorer edits. Try a counterexample and inspect the local receipt. To expose the example over stdio run `python -m examples.quickstart_new_product.app`.

## Discover one scenario

Call `agentx_discover({"mode":"compact"})` for product value, caller constraints, verification status and short scenario summaries. Pass a listed ID to `agentx_discover({"scenario_id":"create_matryoshka"})` to get one detailed entry in `scenarios`, its referenced capabilities, product constraints and verification with matching comparisons. The ID takes precedence over `mode`. Both projections respect `tag` and `include_unavailable`. An unknown or filtered ID returns `UNKNOWN_SCENARIO` with `available_scenario_ids` for the current filters.

`agentx_discover({})`, `mode="full"` and the legacy `view="full"` still return the complete catalog.

## Architecture and verification

- The stdlib core owns discovery, authorization, a bounded JSON Schema profile, structured errors, lifecycle and local feedback. The optional GraphQL package uses graphql-core.
- Trusted factories under `examples/` load the existing game and editorial demos, two isolated adapters, three complex scenarios and the release gate. The [introspector](playground/discovery.py) reads MCP tools and AgentX scenarios. The [runner](playground/runner.py) executes discovered examples. No product catalog lives in the SPA.
- The [sandbox results](benchmarks/native-smoke.json) use an installed Matryoshka package and a local ShadowPacer CLI. Public S0 and replay use their explicitly labelled fixtures. See [dogfood findings](docs/DOGFOOD-FINDINGS.md).
- `DETERMINISTIC_SANDBOX` executes local code. `RECORDED_REPLAY` displays saved responses. `LIVE_INFERENCE` requires explicit opt-in in the separate harness.

```sh
python -m pip install ".[dev]"
python -m pytest -q
python benchmarks/s0_harness.py --mode deterministic
python -m playground.export_static
python -m http.server 8000 --bind 127.0.0.1 --directory docs/site
```

Serve [the static export](docs/site/index.html) with its adjacent bundle over HTTP or publish that directory to Pages. Recorded durations are omitted and opaque identifiers normalized. The source server requires no JS build.

### Non-goals

No hosted control plane, production credentials, model routing, traffic scheduling, independent certification, or proof of LLM superiority. The local server trusts the installed factories. Its session isolation is for disposable data only.

Read the [whitepaper](docs/WHITEPAPER.md), [references](docs/REFERENCES.md), [experimental protocol](docs/MINIMAL-BENCHMARK.md) and [MIT license](LICENSE).

## По-русски

AgentX помогает человеку получить и проверить результат через ИИ. В Explorer сначала прочитайте, кому полезен продукт, затем выберите задачу и сравните результат с критериями. Успешный вызов инструмента сам по себе не подтверждает пользу для человека. Запустите Playground командами выше, выберите сценарий и проверьте JSON каждого шага. В S0 заскриптованные проверки прошли в 5 случаях из 6 в обоих режимах. S0 измеряет расходы протокола и не оценивает пользу сценариев для модели. Точная стоимость осталась неизвестной, а на обнаружение сценариев AgentX потратил больше байтов. Платных вызовов не было.
