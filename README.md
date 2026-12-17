# sobol-agentx

**Статус:** design-only / pre-implementation (0 боевого runtime-кода).
**Лицензия:** MIT (см. `LICENSE`).
**Позиционирование:** **Sobol AgentX — a UI framework for LLMs** (**UI-фреймворк для LLM**). Новые маркетинговые названия и ребрендинги не вводятся.
**Рабочее имя:** `sobol-agentx` — легко переименовывается без ломки JSON Schema и идентификаторов `urn:agentx:*`; переименование затрагивает только README, имя каталога/пакета и упоминания рабочего имени.

`sobol-agentx` — минимальный internal-first набор стандартов проектирования, JSON Schema (Draft 2020-12) и спецификации крошечного опционального stdlib-only Python-пакета для LLM-facing поверхностей внутренних продуктов. Это не коммерческий продукт и не платформа: нет маркетинга, красивого onboarding, мультиязычных SDK, SaaS, демонов, встроенного model router и абстрактных интеграций ради внешней аудитории.

## Подход

- **Value-First (`L0: Value & Scenario`):** единица проектирования и измерения — end-to-end сценарий доставки человеческой ценности связкой `Product + Inference`, а не отдельный tool call или число инструментов. Трассировка: `человеческая потребность → ценность/исход и критерии приёмки → сценарии → возможности → композиция инструментов и контракты → траектория инференса → наблюдаемый результат + стоимость/время/токены/ошибки/человеческие вмешательства`.
- **Value Discoverability (`P0 / Discoverability`):** кандидат на фундаментальное свойство — в cold-start режиме LLM обнаруживает подтверждённые сценарии ценности, условия применимости, границы (`covered` / `unsupported` / `gated`) и способ проверки результата, не обещая недоступное. Приоритет — компактный профиль поверх нативных MCP `instructions`/`resources`/`prompts` и `tools/list`; отдельный `Value Catalog` как новая схема — **`CONDITIONAL / PROFILE-FIRST`**, **0 новых схем по умолчанию**.
- **Zero-patch и Reuse-First:** сначала используются штатные механизмы протоколов, клиентов и готовых открытых стандартов — MCP 2026-07-28 (`server/discover` с `instructions`, `resources`, `prompts`, `tools/list`, `ToolAnnotations`, `outputSchema`/`structuredContent`, `elicitation`), JSON Schema Draft 2020-12, OpenAPI 3.2 + Arazzo 1.1, Agent Skills (`SKILL.md`), AGENTS.md, RFC 9457 Problem Details, Inspect AI / Promptfoo, AgentReady. Новый слой допускается только по правилу остаточного пробела (`docs/DESIGN.md`).
- **Internal-first:** ценность измеряется доставкой сценария и измеримыми метриками (`IAR`, `CpAO`, `p50`/`p95`, доля провалов, человеческие вмешательства), а не объёмом абстракций.
- **Стандарты без исполняемого кода:** Корзина B закрывается контрактами, JSON Schema и чек-листами. Исполняемый код (Корзина C) — отдельное, опциональное решение владельца после объективного гейта полезности.
- **Fail-closed:** отсутствие результата (`NOT_RUN`) никогда не превращается в успех (`PASS`); отсутствие данных не превращается в «тихий ноль».

## Карта репозитория

### Документы

| Путь | Назначение |
|---|---|
| [`docs/DESIGN.md`](docs/DESIGN.md) | Архитектурная рамка: `L0` Value & Scenario, `P0`/Value Discoverability, принципы `P1`–`P5`, механизмы `M1`–`M6` с честной ревизией reuse-first, 4-корзинная классификация `A/B/C/D`, правило остаточного пробела, non-goals, карантин legacy-эвристик |
| [`docs/STANDARDS.md`](docs/STANDARDS.md) | Нормативные стандарты проектирования и шаблоны (Корзина B, 0 runtime-кода), включая сценарное описание ценности и честные границы |
| [`docs/OPTIONAL-PACKAGE-SPEC.md`](docs/OPTIONAL-PACKAGE-SPEC.md) | Спецификация опционального stdlib-only Python-пакета (Корзина C) и объективный критерий полезности |
| [`docs/INTEGRATION-PATHS.md`](docs/INTEGRATION-PATHS.md) | Обезличенные публично-безопасные профили интеграции на 3 классах продуктов |
| [`docs/MINIMAL-BENCHMARK.md`](docs/MINIMAL-BENCHMARK.md) | Бесплатный offline deterministic suite (`$0`), предрегистрационный 3-грейдовый протокол и First-Use Discovery Check (`S0`) |

### Машиночитаемые контракты (`schemas/`)

Все 6 схем — JSON Schema Draft 2020-12, с `additionalProperties: false` на объектах. Новая схема `Value Catalog` в этом репозитории **не добавлена**: по вердикту `CONDITIONAL / PROFILE-FIRST` сначала используется профиль поверх нативных MCP-примитивов; максимум 1 схема Draft 2020-12 может быть добавлена только при доказанном остаточном пробеле в `S0`.

| Путь | Назначение |
|---|---|
| [`schemas/error-envelope.schema.json`](schemas/error-envelope.schema.json) | Структурированный конверт ошибок: стабильные коды, RFC 6901 пути, лимит 20 + `truncated`/`total` |
| [`schemas/capability-index.schema.json`](schemas/capability-index.schema.json) | Компактный индекс возможностей (цель ≤ 1.5–2 KB) для поверхностей без нативного lazy search |
| [`schemas/tool-metadata.schema.json`](schemas/tool-metadata.schema.json) | Семантические метаданные инструмента сверх транспортных аннотаций: `mutability`, `idempotency`, `risk_class`, `preconditions`, `side_effects` |
| [`schemas/lifecycle-result.schema.json`](schemas/lifecycle-result.schema.json) | Контракты фаз `validate` / `plan` / `apply` / `rollback` / `verify` / `doctor` + конечный бюджет |
| [`schemas/telemetry-event.schema.json`](schemas/telemetry-event.schema.json) | Обезличенное событие трассировки + fail-closed `NOT_RUN -> NOT_EVALUATED` |
| [`schemas/elicitation-request.schema.json`](schemas/elicitation-request.schema.json) | Опциональный формальный запрос уточнения для поверхностей без нативного протокольного elicitation |

## Быстрый ориентир по корзинам

- **A — уже решено нативно или готовым OSS** (MCP `server/discover` с `instructions`/`resources`/`prompts`, `tools/list`, `inputSchema`/`outputSchema`, `ToolAnnotations`, `structuredContent`, `elicitation/create`, клиентский lazy search, штатная доставка контекста; JSON Schema, OpenAPI + Arazzo, Agent Skills, AGENTS.md, RFC 9457, Inspect AI/Promptfoo): не дублировать и не переизобретать.
- **B — обязательные стандарты** (сценарное описание ценности `value → scenarios → preconditions → boundaries → verification` и честные статусы `covered`/`unsupported`/`gated`; плоские типизированные аргументы; fail-closed коды; `validate -> plan -> apply -> rollback -> verify/doctor`; структурное исключение секретов; честность покрытия; конечные бюджеты; 5 ортогональных измерений и `CpAO`/`p50`/`p95`): этот репозиторий.
- **C — опциональный общий код** (крошечный stdlib-only пакет `sobol_agentx`): спецификация в `docs/OPTIONAL-PACKAGE-SPEC.md`, реализация только после решения владельца.
- **D — не нужно вообще** (демоны, прокси, model router, LLM-судьи, тяжёлые зависимости, мультиязычные SDK, доменная логика продуктов, новые схемы без доказанного остаточного пробела, legacy-эвристики): явные отказы.

## Лицензия

MIT. Весь текст и схемы репозитория — оригинальный артефакт с чистым авторским правом; сторонний код и бинарные файлы не включены.
