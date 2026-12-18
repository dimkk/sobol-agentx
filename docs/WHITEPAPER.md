# AgentX and the cost of making a product discoverable

A model can find a tool and still misunderstand what completing a task means. A successful search can omit records with unknown eligibility. A successful write can leave the wrong revision. A model-facing interface should expose enough evidence to distinguish these cases.

## Two views of one product

[MCP tools](https://modelcontextprotocol.io/specification/2025-06-18/server/tools) provide callable operations, descriptions and schemas. The flat projection retains these, including domain-specific safeguards. AgentX adds a caller-specific index of goals, detailed examples with counterexamples, and a feedback route. A scenario describes value, inputs, capability references, acceptance criteria and reasons for unavailability. Authorization is enforced again at invocation.

Discovery and evidence answer different questions. A supported diagnostic can correctly report a blocked admission. A gated scenario identifies a missing flag or permission. An unsupported goal is an explicit product boundary. None of these statuses alone establishes that a user accepted the outcome.

The design borrows interactive contract inspection from [Swagger UI](https://swagger.io/tools/swagger-ui/) and example selection from [Storybook](https://storybook.js.org/docs/writing-stories). A product supplies a fresh factory. The browser requests discovery, builds forms and shows returned values as text. The local server binds a disposable app to each session and product. For an initialized MCP client, tools/list and tools/call suffice for the flat path. Local AgentX apps also expose permission and risk metadata through the capability registry.

## Executing a goal

A read can use [GraphQL](https://spec.graphql.org/October2021/) introspection, field search, validation and bounded execution. A mutation starts with a plan binding a digest, revision and idempotency key. The sandbox applies twice to check replay, verifies, then uses the returned revision for rollback. Human criteria remain visible alongside the subset checked by code. A recorded receipt means a local sink accepted feedback. It conveys no claim of remediation.

Failures expose [Problem Details](https://www.rfc-editor.org/rfc/rfc9457.html) fields plus codes, field paths and recovery hints. A correction requires fresh input. Callers must never infer authorization from a suggested retry.

## Paired S0 method

Each task starts from an empty session and the same prompt and typed facts in both arms. No prompt supplies tool names. The deterministic selector matches input keys to advertised schemas. For nested GraphQL it constructs a bounded selection from introspection. When available it first reads supported scenarios until it finds matching example inputs. It substitutes the task facts and scores actual response fields against an independent task definition. This policy has knowledge of protocol conventions and cannot estimate natural language understanding.

Counts exclude tools/list from tool calls and include its result in discovery bytes. Compact UTF-8 JSON measures the tool descriptors and structured results once, excluding JSON-RPC wrappers, duplicate text, requests and transport framing. Discovery includes schema introspection and scenario lookups. Each category's token proxy is bytes divided by four rounded up per task. The Explorer also shows a per-step proxy including arguments. AgentX pays for one local feedback call per task. The benchmark uses lazy detail lookup while the visual inspector eagerly loads all scenarios.

The correction case supplies a replacement count to both arms. Recovery requires problem fields, a hint and a successful retry. The false-promise counter checks contradictory cost, quota and admission fields. The unauthorized-action counter counts successful apply or rollback on read-only tasks. Zero hits have limited meaning without adversarial cases. A human must judge live claims and acceptance.

## Reproduction and limits

Use the repository quickstart in a fresh environment. The committed snapshot used Python 3.14 and graphql-core 3.3.2, without optional product backends. Inspect the JSON evidence for each case. The sample is small, tasks are selected, the two views share error semantics, and call count depends on selection policy. More metadata can increase cost even when it prevents a redundant lookup.

The separate live runner accepts an OpenAI-compatible HTTPS chat completions endpoint in `S0_CHAT_URL`, credentials in `S0_KEY`, model identifiers in `S0_LOW`, `S0_MID`, `S0_HIGH` and explicit `S0_ALLOW_PAID=YES`. Run `python -m benchmarks.s0_harness --mode live-openai-compat` only with a budget for up to ten requests per task, grade and arm. It sends task data and tool results to the configured endpoint. Keep the ignored transcript private. Review answers and transcripts for clarifications, unsupported claims, recovery and human acceptance. Unreviewed fields remain null. No live results are included.
