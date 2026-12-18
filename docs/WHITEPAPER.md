# AgentX and the cost of making a product discoverable

A model can find a tool and still misunderstand what completing a task means. A successful search can omit records with unknown eligibility. A successful write can leave the wrong revision. A model-facing interface should expose enough evidence to distinguish these cases.

## From the human goal to a verified result

AgentX is a framework for delivering human value through AI inference. It defines a standard contract for how products expose their value, scenarios and capabilities to language models, and how the resulting value is delivered and verified for the end user.

Traditional interfaces connect `Human ↔ Product`. An LLM-first interface connects `Human ↔ Inference ↔ Product`. The user may never see a tool description. The product must explain enough for a model to pursue the right outcome and for a human to check the result.

**Human Value** begins with **1. Value**. A product names the audience, intended outcome, reason and exclusions. **Inference Delivery** maps that promise to **2. Scenarios** with optional step guidance, **3. Capabilities** with callable schemas and **4. Constraints** with caller-specific reasons and responsibilities. **5. Verification** connects both sides through a method, acceptance criteria and evidence. **6. Feedback** lets either a person or a model report a gap and inspect a receipt.

**A successful tool call ≠ delivered human value.** An operator can successfully retrieve a quota record that is too old to justify reopening a route. The useful answer identifies the stale observation, names the missing evidence and leaves the decision with the scheduler. Human acceptance requires a separate assessment.

## Discovery and compatibility

`AgentXApp.contract_summary()` supplies the six parts. `agentx_discover` and `agentx://scenarios` expose that projection with `contract_version: 2` independent of the product version. The short technical `summary` is separate from product `value` and each task's `human_value`. Legacy factories may omit either declaration. Missing `value` or `verification` appears as null.

Join scenario IDs to `agentx_scenario_detail` for examples, counterexamples and acceptance criteria. Join capability names to `tools/list` for input and declared output schemas, including lifecycle phase tools for mutations. Constraints list resolved roles, permissions, feature flags and public product policies. Each unavailable scenario or capability carries its own reason. Policy descriptions are informational. Authorization still runs on each call.

The [index schema](../schemas/capability-index.schema.json) retains its bundled schema identifier and discriminates documents by `version`. Compact v1 remains embedded in discovery so existing readers can validate it and the product fields travel once. Standalone `app.build_capability_index()` emits v2 when either declaration exists, otherwise v1. Use `compact=True` for v1. Both use a 2,048-byte target. Optional `ProductVerification.comparisons` and scenario reference data are available through full discovery and stay outside the index. The v2 builder counts declarations before selecting entries and raises if even one entry cannot fit.

`ProductVerification` defaults to `NOT_RUN` with no evidence. A declared `PASSED` or `FAILED` requires nonempty evidence. These are product assertions whose quality the reader must assess. Sandbox execution, recorded replay, protocol checks and feedback receipts cannot promote that status.

## Two views of one product

[MCP tools](https://modelcontextprotocol.io/specification/2025-06-18/server/tools) provide callable operations, descriptions and schemas. The flat projection retains these, including domain-specific safeguards. AgentX adds a caller-specific index of goals, detailed examples with counterexamples, and a feedback route. A scenario describes value, inputs, capability references, acceptance criteria and reasons for unavailability. Authorization is enforced again at invocation.

Discovery and evidence answer different questions. A supported diagnostic can correctly report a blocked admission. A gated scenario identifies a missing flag or permission. An unsupported goal is an explicit product boundary. None of these statuses alone establishes that a user accepted the outcome.

**AgentX Explorer** is like **Swagger + Storybook for MCP / AI-native products**. It borrows interactive contract inspection from [Swagger UI](https://swagger.io/tools/swagger-ui/) and example selection from [Storybook](https://storybook.js.org/docs/writing-stories). A product supplies a fresh factory. The browser requests discovery, builds forms and shows returned values as text. The local server binds a disposable app to each session and product. For an initialized MCP client, tools/list and tools/call suffice for the flat path. The Explorer reads the same permission and risk metadata over MCP without inspecting local app internals.

## Executing a goal

A read can use [GraphQL](https://spec.graphql.org/October2021/) introspection, field search, validation and bounded execution. A mutation starts with a plan binding a digest, revision and idempotency key. The sandbox applies twice to check replay, verifies, then uses the returned revision for rollback. Human criteria remain visible alongside the subset checked by code. A recorded receipt means a local sink accepted feedback. It conveys no claim of remediation.

Failures expose [Problem Details](https://www.rfc-editor.org/rfc/rfc9457.html) fields plus codes, field paths and recovery hints. A correction requires fresh input. Callers must never infer authorization from a suggested retry.

## Paired S0 method

Each task starts from an empty session and the same prompt and typed facts in both arms. No prompt supplies tool names. The deterministic selector matches input keys to advertised schemas. For nested GraphQL it constructs a bounded selection from introspection. When available it first reads supported scenarios until it finds matching example inputs. It substitutes the task facts and scores actual response fields against an independent task definition. This policy has knowledge of protocol conventions and cannot estimate natural language understanding.

Counts exclude tools/list from tool calls and include its result in discovery bytes. Compact UTF-8 JSON measures the tool descriptors and structured results once, excluding JSON-RPC wrappers, duplicate text, requests and transport framing. Discovery includes schema introspection and scenario lookups. Each category's token proxy is bytes divided by four rounded up per task. The Explorer also shows a per-step proxy including arguments. AgentX pays for one local feedback call per task. The benchmark uses lazy detail lookup while the visual inspector eagerly loads all scenarios.

The correction case supplies a replacement count to both arms. Recovery requires problem fields, a hint and a successful retry. The false-promise counter checks contradictory cost, quota and admission fields. The unauthorized-action counter counts successful apply or rollback on read-only tasks. Zero hits have limited meaning without adversarial cases. A human must judge live claims and acceptance.

## Reproduction and limits

Use the repository quickstart in a fresh environment. The committed snapshot used Python 3.12 and graphql-core 3.3.2, without optional product backends. Inspect the JSON evidence for each case. The sample is small, tasks are selected, the two views share error semantics, and call count depends on selection policy. More metadata can increase cost even when it prevents a redundant lookup.

The separate live runner accepts an OpenAI-compatible HTTPS chat completions endpoint in `S0_CHAT_URL`, credentials in `S0_KEY`, model identifiers in `S0_LOW`, `S0_MID`, `S0_HIGH` and explicit `S0_ALLOW_PAID=YES`. Run `python -m benchmarks.s0_harness --mode live-openai-compat` only with a budget for up to ten requests per task, grade and arm. It sends task data and tool results to the configured endpoint. Keep the ignored transcript private. Review answers and transcripts for clarifications, unsupported claims, recovery and human acceptance. Unreviewed fields remain null. No live results are included.
