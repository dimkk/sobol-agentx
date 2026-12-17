# sobol-agentx

**Sobol AgentX — a UI framework for LLMs** (**UI-фреймворк для LLM**). Новые маркетинговые названия и ребрендинги не вводятся.
**Статус:** installable/importable Python-пакет `v0.1.0` (MIT) + нормативные стандарты и 6 JSON-схем. Модельный прогон `S0` не выполнялся: **`S0: NOT_RUN` / `NOT_EVALUATED`** (0 платных вызовов, 0 сетевых вызовов).
**Лицензия:** MIT (см. [`LICENSE`](LICENSE)).
**Пакет:** PyPI/uv-имя `sobol-agentx`, importable-имя `sobol_agentx`, Python `>= 3.11`.
**Рабочее имя:** `sobol-agentx` — легко переименовывается без ломки JSON Schema и идентификаторов `urn:agentx:*`.

`sobol-agentx` — точечная библиотека-зависимость для LLM-facing поверхностей (MCP, CLI, HTTP, библиотечные адаптеры), которую продукт ставит как обычный пакет и использует только для стандартного LLM-facing слоя: discovery сценариев ценности, динамические границы `supported` / `gated` / `unsupported`, валидация и ошибки RFC 9457, мутационный lifecycle `plan` / `apply` / `verify` / `rollback`, GraphQL-адаптер (read-only по умолчанию), канал обратной связи с pre-write редакцией и локальные opt-in метрики. Это не платформа и не сервис: 0 демонов, 0 сетевых вызовов, 0 скрытой телеметрии, 0 model router, 0 LLM-as-a-Judge, 0 доменной логики продуктов внутри `src/sobol_agentx/`.

## Установка

```bash
pip install sobol-agentx
# или
uv add sobol-agentx
```

Опциональные extras:

```bash
pip install "sobol-agentx[mcp-sdk]"   # тонкий адаптер к официальному MCP Python SDK
pip install -e ".[dev]"               # pytest, ruff, mypy, build для разработки
```

Зависимости core-пакета: `pydantic>=2.7,<3`, `jsonschema>=4.18,<5`, `graphql-core>=3.2,<4`.
Встроенный транспорт `sobol_agentx.mcp` (JSON-RPC 2.0 MCP: stdio и in-memory) не требует дополнительных зависимостей. 6 канонических JSON-схем включены в wheel как package data (`sobol_agentx.schema.load_bundled_schema("error-envelope")`).

## Минимальный пример подключения (~15 строк)

```python
from sobol_agentx import AgentXApp, GraphQLAdapter, JsonlFileFeedbackSink, Scenario

app = AgentXApp(
    name="product-advisor",
    version="0.1.0",
    summary="Read-only product reference advisor.",
    feedback_sink=JsonlFileFeedbackSink("./feedback.jsonl"),
)
app.attach_graphql(GraphQLAdapter(SDL_SCHEMA, resolvers=RESOLVERS))  # read-only by default
app.scenarios.register(
    Scenario(
        id="lookup_entries",
        title="Lookup entries by category",
        human_value="Find valid entries with explicit coverage and exclusions.",
        capability_refs=["graphql_introspect", "graphql_validate", "graphql_execute"],
        acceptance_criteria=["Result includes explicit coverage and provenance."],
    )
)

app.serve_stdio()  # MCP JSON-RPC 2.0 server: discovery, resources, prompts, feedback
```

Продукт задаёт только сценарии ценности, доменные handlers/GraphQL-схему, политику прав `AuthPolicy` и sink обратной связи; стандартный LLM-facing интерфейс даёт пакет.

## Два runnable demo-продукта (`examples/`)

Оба demo полностью обезличены (публичные архетипы, 0 приватных данных) и импортируют `sobol_agentx` как внешнюю зависимость. Запуск как реального MCP stdio-сервера — из корня репозитория:

```bash
python -m examples.demo_game_advisor.server
python -m examples.demo_editorial_assistant.server
```

- [`examples/demo_game_advisor/`](examples/demo_game_advisor/server.py) — обезличенный read-only ARPG gear/build advisor поверх `GraphQLAdapter` (`introspect` / `search` / `validate` / `execute`, `allow_mutations=False`, `max_depth=5`). Сценарии: `item_lookup` (`supported`), `build_dps_estimate` (`supported`), `league_economy_prices` (`gated` по feature flag `live_economy_feed`), `auto_trade_execution` (`unsupported`). Показывает прозрачное покрытие (`coverage: "covered"`, `excludedUnknownLevelCount`, `provenance[]`) и отказ до исполнения на мутацию и превышение глубины.
- [`examples/demo_editorial_assistant/`](examples/demo_editorial_assistant/server.py) — обезличенный редакционный каталог поверх `CapabilityRegistry` + `MutationLifecycle` + `AuthPolicy` (`reader` / `editor` / `admin`). Сценарии: `catalog_search` (`supported` для всех), `draft_publish_update` (`supported` для `editor`, `gated` для `reader`), `bulk_archive_delete` (`gated` без `catalog:admin`), `external_ad_bidding` (`unsupported`). Показывает идемпотентность `apply`, fail-closed конфликт `expected_revision` (409 RFC 9457), `verify_report` и `rollback`.

## Что реализовано в `src/sobol_agentx/` (v0.1.0)

| Модуль | Назначение |
|---|---|
| [`src/sobol_agentx/app.py`](src/sobol_agentx/app.py) | `AgentXApp` — единая точка сборки продукта: сценарии, capabilities, GraphQL, lifecycle, feedback, MCP |
| [`src/sobol_agentx/scenarios.py`](src/sobol_agentx/scenarios.py) | `Scenario`, `ScenarioRegistry`, динамический статус `supported` / `gated` / `unsupported` и генерация `instructions` / каталога / карточек |
| [`src/sobol_agentx/capabilities.py`](src/sobol_agentx/capabilities.py) | `Capability`, `CapabilityRegistry`, `CallerContext`, `AuthPolicy`, `CapabilityIndex` и `ToolMetadata` 1:1 со схемами |
| [`src/sobol_agentx/lifecycle.py`](src/sobol_agentx/lifecycle.py) | `BudgetGuard`, `PlanHandle`, `VerifyReport`, `LifecycleResult`, `MutationLifecycle` (`plan` / `apply` / `verify` / `rollback`) |
| [`src/sobol_agentx/graphql.py`](src/sobol_agentx/graphql.py) | `GraphQLAdapter`: `introspect` / `search` / `validate` / `execute`, read-only default, лимит глубины и алиасов, allowlist |
| [`src/sobol_agentx/feedback.py`](src/sobol_agentx/feedback.py) | `FeedbackRouter`: редакция до записи, лимиты, dedup, rate-limit, `JsonlFileFeedbackSink` (`fsync`, `0o600` на POSIX), `CallbackFeedbackSink`, `InMemoryFeedbackSink` |
| [`src/sobol_agentx/errors.py`](src/sobol_agentx/errors.py) | `ProblemDetail` (RFC 9457) и `ErrorEnvelope` / `ErrorItem` / `PatchOp` 1:1 со схемой `error-envelope` |
| [`src/sobol_agentx/schema.py`](src/sobol_agentx/schema.py) | `validate_document` (Draft 2020-12) и `load_bundled_schema` для 6 встроенных схем |
| [`src/sobol_agentx/canon.py`](src/sobol_agentx/canon.py), [`src/sobol_agentx/redact.py`](src/sobol_agentx/redact.py) | RFC 6901 pointer, канонический SHA-256 JSON, pre-write редакция секретов и PII |
| [`src/sobol_agentx/metrics.py`](src/sobol_agentx/metrics.py) | `MetricsCollector` (`CpAO`, `p50`/`p95`, fail-closed `NOT_RUN -> NOT_EVALUATED`) и `TelemetryEvent` 1:1 со схемой |
| [`src/sobol_agentx/mcp/`](src/sobol_agentx/mcp/server.py) | JSON-RPC 2.0 MCP-сервер (`stdio` + in-memory), `tools/*`, `resources/*`, `prompts/*`, `ToolAnnotations`, `structuredContent`, `isError`; клиенты `InMemoryMcpClient` и `StdioMcpClient` |

MCP-инструменты, доступные модели: discovery (`agentx_discover`, `agentx_scenario_detail`, ресурсы `agentx://scenarios*`, `agentx://examples/*`, prompts `agentx_scenario_<id>`), штатный `agentx_report_feedback`, а также capabilities продукта (для мутирующих capabilities — фазовые инструменты `plan_*` / `apply_*` / `verify_*` / `rollback_*`). Ошибки инструментов возвращаются с `isError: true` и RFC 9457 `structuredContent` (`type` / `title` / `status` / `detail` / `code` / `retryable` / `recovery_hints` / `correlation_id`, при валидации — `errors[]`).

## Статус проверки (честно)

- **Offline deterministic suite (`$0`):** `pytest` (включая `L1-1..L1-10`, clean wheel install в изолированном venv, E2E MCP in-memory и stdio на обоих demo, GraphQL depth/mutation denial, RBAC + lifecycle, RFC 9457, feedback sink с редакцией/dedup/rate-limit, public-safe и coupling-скан). Стоимость: `$0`, сетевые вызовы отсутствуют.
- **Clean install:** `python -m build --wheel` + установка `.whl` в чистый venv + `import sobol_agentx` (`__version__ == "0.1.0"`) + smoke на обоих demo.
- **Модельный прогон `S0` (First-Use Discovery Check):** **`NOT_RUN` / `NOT_EVALUATED`**. Офлайн-тесты не выдаются за модельный прогон; платные прогоны не запускались.

## Подход и документы

- **Value-First (`L0: Value & Scenario`):** единица проектирования и измерения — end-to-end сценарий доставки человеческой ценности связкой `Product + Inference`, а не отдельный tool call.
- **Value Discoverability (`P0`):** в cold-start режиме LLM обнаруживает подтверждённые сценарии ценности, условия применимости, границы (`supported` / `gated` / `unsupported`) и способ проверки результата, не обещая недоступное; приоритет — нативные MCP `instructions` / `resources` / `prompts` и `tools/list`, без новой схемы `Value Catalog` по умолчанию.
- **Reuse-First и Zero-patch:** сначала штатные механизмы MCP 2026-07-28, JSON Schema Draft 2020-12, OpenAPI 3.2 + Arazzo 1.1, Agent Skills (`SKILL.md`), AGENTS.md, RFC 9457, Inspect AI / Promptfoo, AgentReady.
- **Fail-closed:** `NOT_RUN` никогда не превращается в `PASS`; отсутствие данных не превращается в «тихий ноль»; auth проверяется до любого handler / `plan` / `apply` / `verify` / `rollback`.

| Документ | Назначение |
|---|---|
| [`docs/DESIGN.md`](docs/DESIGN.md) | Архитектурная рамка, `L0`, `P0`, принципы `P1`–`P5`, механизмы `M1`–`M6`, корзины `A/B/C/D`, non-goals |
| [`docs/STANDARDS.md`](docs/STANDARDS.md) | Нормативные стандарты проектирования LLM-facing поверхностей (Корзина B) |
| [`docs/OPTIONAL-PACKAGE-SPEC.md`](docs/OPTIONAL-PACKAGE-SPEC.md) | Границы и состав опционального пакета `sobol-agentx` v0.1.0 (Корзина C) |
| [`docs/INTEGRATION-PATHS.md`](docs/INTEGRATION-PATHS.md) | Обезличенные публично-безопасные профили интеграции на 3 классах продуктов |
| [`docs/MINIMAL-BENCHMARK.md`](docs/MINIMAL-BENCHMARK.md) | Бесплатный offline deterministic suite (`$0`), 3-грейдовый протокол и First-Use Discovery Check (`S0`) |

## Машиночитаемые контракты (`schemas/`)

Все 6 схем — JSON Schema Draft 2020-12 с `additionalProperties: false` на объектах; в v0.1.0 они **не изменены** (0 breaking changes, `L1-1..L1-10` — `PASS`). Новая схема `Value Catalog` не добавлена (`CONDITIONAL / PROFILE-FIRST`).

| Путь | Назначение |
|---|---|
| [`schemas/error-envelope.schema.json`](schemas/error-envelope.schema.json) | Структурированный конверт ошибок: стабильные коды, RFC 6901 пути, лимит 20 + `truncated`/`total` |
| [`schemas/capability-index.schema.json`](schemas/capability-index.schema.json) | Компактный индекс возможностей (цель ≤ 2 KB) |
| [`schemas/tool-metadata.schema.json`](schemas/tool-metadata.schema.json) | Семантические метаданные инструмента: `mutability`, `idempotency`, `risk_class`, `preconditions`, `side_effects` |
| [`schemas/lifecycle-result.schema.json`](schemas/lifecycle-result.schema.json) | Контракты фаз `validate` / `plan` / `apply` / `rollback` / `verify` / `doctor` + конечный бюджет |
| [`schemas/telemetry-event.schema.json`](schemas/telemetry-event.schema.json) | Обезличенное событие трассировки + fail-closed `NOT_RUN -> NOT_EVALUATED` |
| [`schemas/elicitation-request.schema.json`](schemas/elicitation-request.schema.json) | Опциональный формальный запрос уточнения без запроса секретов |

## Лицензия

MIT. Весь текст, схемы и код репозитория — оригинальный артефакт с чистым авторским правом; сторонний код и бинарные файлы не включены.
