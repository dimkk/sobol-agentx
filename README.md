# Sobol AgentX — a UI framework for LLMs

**Swagger + Storybook for AI-native products.** Inspect the contract a model sees, try a user goal, and check the effect of each call. A product team can show what works for the current caller, why a feature is gated, and what the product cannot do.

Try a gear search that excludes unknown levels. Then try publishing an article as an editor and as a reader. The same Explorer displays the returned data, access decision, verification, rollback and feedback receipt.

## 60-second quickstart

Use Python 3.11+ in a fresh virtual environment at the root of this checkout. The first command builds and installs the local wheel including the optional GraphQL engine for the game demo.

```sh
python -m pip install ".[graphql]"
python -m playground.server --host 127.0.0.1 --port 18445
```

Open [the Playground](http://127.0.0.1:18445), select **Demo Editorial Assistant**, choose **Update and publish a catalog article** and press **Run Scenario**. Expand a trace step for raw JSON. Select the reader counterexample to see a 403. **Reset Sandbox** replaces the selected product for this browser session.

The current version is 0.1.0. For a local core-only install use `python -m pip install .`. The registry equivalent `pip install sobol-agentx` assumes publication. Explorer and examples run from this checkout.

## What did discovery cost?

S0 is a **protocol_microbenchmark**. Its scripted calls measure protocol overhead. They cannot establish whether a model discovers useful scenarios or benefits from AgentX.

[Six paired deterministic tasks](benchmarks/s0-deterministic-results.json) across five products, each starting with a fresh app. Both views keep the same domain handlers, validation, permissions, errors and lifecycle tools. The flat view removes the three AgentX discovery, detail and feedback tools.

| Total across six tasks | Baseline MCP | AgentX |
|---|---:|---:|
| Evidence checks passed | 5/6 | 5/6 |
| Tool calls, including feedback | 11 | 27 |
| Discovery response bytes | 12,582 | 40,933 |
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

## Add a product

1. Copy [the release gate](examples/quickstart_new_product/app.py) into `examples/my_product/app.py`. Give it a unique `PRODUCT_ID` or remove the override to use the directory name.
2. Return a fresh `AgentXApp` from `build_app()`. Register your handler, input schema and scenario. An example supplies `tool`, `arguments` and optional `checks` against fields in the returned data. Use a disposable store and in-memory feedback.
3. Optionally add `guidance=ScenarioGuidance(steps=[ScenarioStep("Inspect", outputs=["decision"])])` to a scenario. Its ordered advice is available through discovery and detail. The model chooses which actions to take.
4. Restart the server. Compare both views and try a counterexample. To expose the example over stdio run `python -m examples.quickstart_new_product.app`.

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

AgentX показывает доступные цели, ограничения и результат действий глазами модели. Запустите Playground командами выше, выберите сценарий и проверьте JSON каждого шага. В S0 заскриптованные проверки прошли в 5 случаях из 6 в обоих режимах. S0 измеряет расходы протокола и не оценивает пользу сценариев для модели. Точная стоимость осталась неизвестной, а на обнаружение сценариев AgentX потратил больше байтов. Платных вызовов не было.
