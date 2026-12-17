# Публично-безопасные профили интеграции (`INTEGRATION-PATHS.md`)

Документ описывает обезличенные архетипы интеграции `sobol-agentx` на трёх классах LLM-facing продуктов. Все примеры используют нейтральный домен (`example-svc`) и нейтральные идентификаторы `urn:agentx:*`. Конкретные внутренние имена продуктов, приватные URL, персональные пути и учётные данные в документ не переносятся.

Общая рамка для всех профилей:

- сначала используются нативные механизмы и готовые открытые стандарты (Корзина A): MCP 2026-07-28 (`server/discover` с `instructions`, `resources`, `prompts`, `tools/list`, `ToolAnnotations`, `elicitation/create`), JSON Schema, OpenAPI + Arazzo, Agent Skills, AGENTS.md, RFC 9457, Inspect AI / Promptfoo;
- затем применяются стандарты и схемы (Корзина B), включая ценностно-сценарный профиль (`value → scenarios → preconditions → boundaries → verification` и честные статусы `covered`/`unsupported`/`gated`; предпочтительно в нативных `instructions`/`resources`/`prompts` и `tools/list`, без новой схемы по умолчанию);
- пакет `sobol-agentx` v0.1.0 (Корзина C, `import sobol_agentx`) установлен как опциональная зависимость и подключается точечно по профилю продукта;
- доменная логика продукта остаётся в продукте.

Во всех профилях: `Value Catalog` — `CONDITIONAL / PROFILE-FIRST` (0 новых схем по умолчанию); сценарий описывает ценность, предусловия, границы и проверку, но не навязывает жёсткий workflow — свободная композиция инструментов сохраняется. Перенос практик человеческих UI (ценность → сценарии → паттерны → измерение) является инженерной адаптацией, а не новой дисциплиной; для вероятностного LLM-потребителя обязательны машиночитаемые границы, детерминированные контракты и регрессионные evals по грейдам `LOW`/`MID`/`HIGH`.

## 1. Профиль 1 — Read-Only GraphQL/MCP Data Service

### 1.1. Архетип

Продукт предоставляет модельному клиенту только чтение каталога/справочника: GraphQL-бэкенд с интроспекцией + готовый read-only MCP-сервер, который выполняет `introspect`, `search`, `validate`, `execute` при `mutation_mode: none`. Мутации отсутствуют по дизайну.

### 1.2. Что остаётся нативным (Корзина A)

- discovery и выполнение запросов через MCP `tools/list`, `inputSchema` / `outputSchema`, GraphQL introspection и штатный read-only MCP-сервер;
- клиентский lazy search и компакция контекста;
- `structuredContent` и `isError` транспорта;
- нативные `server/discover`/`instructions`/`resources`/`prompts` для компактного описания сценариев ценности и границ (`covered`/`unsupported`/`gated`; `worker_disabled` — причина, а не успешный пустой ответ) без отдельной схемы `Value Catalog` по умолчанию.

Собственный `CapabilityIndex` и `LifecycleResult` в этом профиле **не подключаются**: они дублировали бы нативный discovery и не нужны для read-only сервиса.

### 1.3. Что закрепляется стандартами (Корзина B)

- плоские фильтры и прозрачные счётчики исключений (например, `excludedUnknownLevelCount`, `excludedUnknownRequiredLevelCount`);
- явное покрытие ответа: `coverage` со значениями `covered` / `unsupported` / `join_blocked`;
- честный `null` + машинный признак `UNSUPPORTED` (и причина вида `worker_disabled`) вместо домысливания;
- неизменённое доменное поле `provenance[]` как контракт продукта;
- ошибки в форме `ErrorEnvelope` с сортировкой `(field_path, code)`, лимитом 20 и запретом эха входных значений.

### 1.4. Точечное подключение Корзины C (если пакет одобрен)

| Модуль | Использование | Ограничение |
|---|---|---|
| `sobol_agentx.canon.json_pointer` | Замена локального построителя RFC 6901 путей | Только формирование путей ошибок |
| `sobol_agentx.errors.ErrorItem` / `ErrorEnvelope` | Унификация структуры `issue()`: `code`, `field_path`, `message`, `retryable`, `recovery_hint`, ограниченный `details` | Доменные поля (`sourceId`, `bundleId`, `reference`, `candidateIds`) остаются в `details.refs`/`details.kind` либо в доменной части ответа |
| `sobol_agentx.telemetry.TelemetryEvent` | Только offline/dev тестовые прогоны | В runtime-ответы GraphQL не попадает |

`LifecycleResult` и `CapabilityIndex` не импортируются.

### 1.5. Вывод по профилю

Для read-only GraphQL/MCP сервиса около 80% ценности дают стандарты Корзины B. Пакет Корзины C даёт умеренную унификацию `ErrorItem` и `json_pointer` и не оправдан ради одного такого продукта.

## 2. Профиль 2 — Stateful LLM-First Control Plane

### 2.1. Архетип

Продукт управляет состоянием через три проекции (CLI, MCP, HTTP), имеет набор версионируемых Draft 2020-12 схем, конверт ошибок, цикл мутаций и провайдерские policy packs вне ядра. Состояние хранится в локальном журнале/БД с ревизиями; мутации идемпотентны; учётные данные передаются только ссылками `credential_ref`.

### 2.2. Что остаётся нативным (Корзина A)

- MCP `inputSchema` / `outputSchema`, `isError`, `structuredContent`, stateless handles;
- клиентский lazy search и компакция;
- нативные HITL-подтверждения и песочницы;
- нативный `elicitation/create` на MCP-поверхности.

### 2.3. Что закрепляется стандартами (Корзина B)

- Schema Pack с `additionalProperties: false` и явными `enum`;
- полный цикл `capabilities -> schema/examples -> validate -> plan(plan_id) -> apply(expected_revision, idempotency_key) -> verify/doctor -> rollback`;
- структурное исключение секретов (`credential_ref`-only, auth-overlay вне ядра);
- версионируемые policy packs вне ядра;
- запрет эха входных значений в ошибках;
- 3-грейдовая матрица приёмки (`LOW` / `MID` / `HIGH`) с ортогональным `reasoning_effort`.

### 2.4. Точечное подключение Корзины C (если пакет одобрен)

Этот профиль задействует все 6 модулей Корзины C:

| Модуль | Подключение |
|---|---|
| `sobol_agentx.errors.ErrorEnvelope` | Ядро конверта ошибок: сортировка `(field_path, code)`, лимит 20, `truncated`/`total`, `suggested_patch` (RFC 6902), `docs_ref`, редэкшн секретов |
| `sobol_agentx.schema.validate_document` | Единый валидатор для CLI/MCP/HTTP, возвращающий `ErrorEnvelope` |
| `sobol_agentx.capabilities.CapabilityIndex` | Компактный детерминированный ответ `capabilities` (≤ 1.5–2 KB, по умолчанию 2048 байт) для поверхностей без lazy search |
| `sobol_agentx.lifecycle.LifecycleResult`, `PlanHandle`, `VerifyReport`, `BudgetGuard` | Единые типизированные конверты `validate` / `plan` / `apply` / `rollback` / `verify` / `doctor` и конечный бюджет |
| `sobol_agentx.canon.canonical_json_sha256` | `document_sha256` для воспроизводимости `plan`/`rollback` |
| `sobol_agentx.telemetry.TelemetryEvent` | Запись 3-грейдовой матрицы приёмки с fail-closed `NOT_RUN -> NOT_EVALUATED` |

### 2.5. Пример компактного индекса возможностей

```json
{
  "version": 1,
  "product": "example-svc",
  "surface": "cli",
  "capabilities": [
    {
      "name": "query_state",
      "intent": "Read current control-plane state with revision and coverage.",
      "mutability": "read_only",
      "kind": "query",
      "input_schema_ref": "urn:agentx:schema:query-state:1"
    },
    {
      "name": "plan_change",
      "intent": "Produce a deterministic plan handle without mutating state.",
      "mutability": "mutating",
      "kind": "plan",
      "input_schema_ref": "urn:agentx:schema:plan-change:1",
      "requires_confirmation": true
    }
  ],
  "truncated": false,
  "total": 2
}
```

### 2.6. Вывод по профилю

Stateful LLM-first control plane получает реальное снижение шаблонного кода и риска рассинхронизации контрактов; это основной кандидат, оправдывающий Корзину C при выполнении объективного гейта.

## 3. Профиль 3 — Zero-Patch Layer-Delivery / Profile Materializer

### 3.1. Архетип

Продукт доставляет системный/ролевой контекст в штатные профили клиентов (например, через профильные каталоги, `--append-system-prompt-file`, конфигурационные файлы клиента или идентификатор профиля провайдера в оркестраторе) без собственного демона, sidecar и прокси. Доставка слоёв идемпотентна, проверяема по хешам и fail-closed при любой неоднозначности пути, роли или привязки.

### 3.2. Что остаётся нативным (Корзина A)

- штатная доставка системного контекста и изоляция ролей через профили клиентов и параметры провайдера;
- нативные механизмы конфигурации и перезагрузки клиентов;
- HITL-подтверждения и песочницы.

Обвязка доставки в общий слой AgentX не встраивается: AgentX не заменяет профильные механизмы клиентов.

### 3.3. Что закрепляется стандартами (Корзина B)

- fail-closed коды профилей и привязок: семейства `PROFILE_*`, `BINDING_*`, `HARNESS_*` (например, `PROFILE_PATH_SYMLINK`, `PROFILE_HASH_MISMATCH`, `BINDING_ROLE_MISMATCH`);
- запрет symlink/traversal при материализации профилей;
- явная семантика перезагрузки (`reload_semantics`: требуется ли перезапуск клиента или достаточно нового чтения профиля);
- манифест контекста с детерминированным хешем стабильного префикса и проверяемой привязкой ролей;
- проверяемый end-to-end ассерт доставки контекста (вместо самоотчёта модели).

Пример обезличенного манифеста контекста:

```json
{
  "manifest_version": 1,
  "profile_id": "example-profile",
  "roles": [
    {
      "role": "system",
      "layer": "stable-prefix",
      "sha256": "0000000000000000000000000000000000000000000000000000000000000000"
    }
  ],
  "stable_prefix_sha256": "0000000000000000000000000000000000000000000000000000000000000000",
  "reload_semantics": "restart_required",
  "fail_closed": true
}
```

(Значения хешей в примере — плейсхолдеры; реальные значения вычисляются `canonical_json_sha256`.)

### 3.4. Точечное подключение Корзины C (если пакет одобрен)

| Модуль | Использование |
|---|---|
| `sobol_agentx.errors.ErrorEnvelope` | Единый конверт для кодов `PROFILE_*` / `BINDING_*` / `HARNESS_*` |
| `sobol_agentx.canon.canonical_json_sha256` | `stable_prefix_sha256` и хеши манифеста; `json_pointer` для путей ошибок |
| `sobol_agentx.lifecycle.BudgetGuard` | Конечные лимиты шагов/ретраев/времени материализации |

`TelemetryEvent` при необходимости используется только в offline/dev проверках матрицы приёмки; `CapabilityIndex` и `LifecycleResult` не являются обязательными для этого профиля.

### 3.5. Вывод по профилю

Zero-patch доставка слоёв подтверждает границу: основная сложность — нативные профили клиентов и fail-closed проверки путей/хешей/ролей. Стандарты дают полную ценность; из Корзины C востребованы три модуля (ошибки, канонический SHA/pointer, бюджет).

## 4. Сводка по трём профилям

| Профиль | Корзина A (нативно) | Корзина B (стандарты) | Потенциал Корзины C |
|---|---|---|---|
| Read-Only GraphQL/MCP Data Service | discovery, introspection, read-only MCP, lazy search | плоские фильтры, счётчики исключений, покрытие, provenance, ошибки | `errors`, `canon`, offline `telemetry` |
| Stateful LLM-First Control Plane | MCP schemas, handles, lazy search, HITL, elicitation | Schema Pack, lifecycle, `credential_ref`, policy packs, 3-грейдовая матрица | все 6 модулей |
| Zero-Patch Layer-Delivery / Profile Materializer | профили клиентов, доставка контекста, изоляция ролей | fail-closed `PROFILE_*`/`BINDING_*`/`HARNESS_*`, symlink/traversal, `reload_semantics`, манифест и E2E-ассерт | `errors`, `canon`, `BudgetGuard` |

## 5. Правила подключения без нарушения границ

1. Не дублировать нативные механизмы и готовые OSS: если клиент или протокол уже даёт discovery (`instructions`/`resources`/`prompts`/`tools/list`/`ToolAnnotations`), elicitation или доставку контекста, а открытые стандарты закрывают схемы/ошибки/workflow/eval (JSON Schema, OpenAPI/Arazzo, Agent Skills, AGENTS.md, RFC 9457, Inspect AI/Promptfoo), использовать их.
2. Начинать с Корзины B: схемы и стандарты, включая ценностно-сценарный профиль и честные границы, внедряются независимо от пакета и без новых схем `Value Catalog` по умолчанию.
3. Корзину C подключать только после выполнения объективного критерия полезности (`docs/OPTIONAL-PACKAGE-SPEC.md`, §10) и независимых приёмок.
4. Доменные поля сохранять: общий конверт ошибок не должен поглощать или переименовывать доменные `provenance[]` / `issues[]`.
5. Любые примеры в публичном репозитории использовать только на нейтральном домене `example-svc` и `urn:agentx:*`; реальные имена продуктов, приватные URL и учётные данные не переносить.
6. Не обещать неподтверждённые/выключенные возможности: при смене прав, версий или флагов сценарное описание ценности пересчитывается из фактического состояния возможностей; `NOT_RUN` не засчитывается как `PASS`.
