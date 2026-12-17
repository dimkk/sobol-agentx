# sobol-agentx

**Статус:** design-only / pre-implementation (0 боевого runtime-кода).
**Лицензия:** MIT (см. `LICENSE`).
**Рабочее имя:** `sobol-agentx` — легко переименовывается без ломки JSON Schema и идентификаторов `urn:agentx:*`; переименование затрагивает только README, имя каталога/пакета и упоминания рабочего имени.

`sobol-agentx` — минимальный internal-first набор стандартов проектирования, JSON Schema (Draft 2020-12) и спецификации крошечного опционального stdlib-only Python-пакета для LLM-facing поверхностей внутренних продуктов. Это не коммерческий продукт и не платформа: нет маркетинга, красивого onboarding, мультиязычных SDK, SaaS, демонов, встроенного model router и абстрактных интеграций ради внешней аудитории.

## Подход

- **Zero-patch:** сначала используются штатные механизмы протоколов, клиентов и профилей; новый слой допускается только по правилу остаточного пробела (`docs/DESIGN.md`).
- **Internal-first:** ценность измеряется снижением расхождений контрактов и измеримыми метриками, а не объёмом абстракций.
- **Стандарты без исполняемого кода:** Корзина B закрывается контрактами, JSON Schema и чек-листами. Исполняемый код (Корзина C) — отдельное, опциональное решение владельца после объективного гейта полезности.
- **Fail-closed:** отсутствие результата (`NOT_RUN`) никогда не превращается в успех (`PASS`); отсутствие данных не превращается в «тихий ноль».

## Карта репозитория

### Документы

| Путь | Назначение |
|---|---|
| [`docs/DESIGN.md`](docs/DESIGN.md) | Архитектурная рамка: 3 оси, принципы `P1`–`P5`, 4-корзинная классификация `A/B/C/D`, правило остаточного пробела, non-goals, карантин legacy-эвристик |
| [`docs/STANDARDS.md`](docs/STANDARDS.md) | Нормативные стандарты проектирования и шаблоны (Корзина B, 0 runtime-кода) |
| [`docs/OPTIONAL-PACKAGE-SPEC.md`](docs/OPTIONAL-PACKAGE-SPEC.md) | Спецификация опционального stdlib-only Python-пакета (Корзина C) и объективный критерий полезности |
| [`docs/INTEGRATION-PATHS.md`](docs/INTEGRATION-PATHS.md) | Обезличенные публично-безопасные профили интеграции на 3 классах продуктов |
| [`docs/MINIMAL-BENCHMARK.md`](docs/MINIMAL-BENCHMARK.md) | Бесплатный offline deterministic suite (`$0`) и предрегистрационный 3-грейдовый протокол проверки |

### Машиночитаемые контракты (`schemas/`)

Все схемы — JSON Schema Draft 2020-12, с `additionalProperties: false` на объектах.

| Путь | Назначение |
|---|---|
| [`schemas/error-envelope.schema.json`](schemas/error-envelope.schema.json) | Структурированный конверт ошибок: стабильные коды, RFC 6901 пути, лимит 20 + `truncated`/`total` |
| [`schemas/capability-index.schema.json`](schemas/capability-index.schema.json) | Компактный индекс возможностей (цель ≤ 1.5–2 KB) для поверхностей без нативного lazy search |
| [`schemas/tool-metadata.schema.json`](schemas/tool-metadata.schema.json) | Семантические метаданные инструмента сверх транспортных аннотаций: `mutability`, `idempotency`, `risk_class`, `preconditions`, `side_effects` |
| [`schemas/lifecycle-result.schema.json`](schemas/lifecycle-result.schema.json) | Контракты фаз `validate` / `plan` / `apply` / `rollback` / `verify` / `doctor` + конечный бюджет |
| [`schemas/telemetry-event.schema.json`](schemas/telemetry-event.schema.json) | Обезличенное событие трассировки + fail-closed `NOT_RUN -> NOT_EVALUATED` |
| [`schemas/elicitation-request.schema.json`](schemas/elicitation-request.schema.json) | Опциональный формальный запрос уточнения для поверхностей без нативного протокольного elicitation |

## Быстрый ориентир по корзинам

- **A — уже решено нативно** (MCP discovery/schema/annotations, elicitation, lazy search клиентов, штатная доставка контекста): не дублировать.
- **B — обязательные стандарты** (плоские типизированные аргументы, fail-closed коды, `validate -> plan -> apply -> rollback -> verify/doctor`, структурное исключение секретов, честность покрытия, конечные бюджеты): этот репозиторий.
- **C — опциональный общий код** (крошечный stdlib-only пакет `sobol_agentx`): спецификация в `docs/OPTIONAL-PACKAGE-SPEC.md`, реализация только после решения владельца.
- **D — не нужно вообще** (демоны, прокси, model router, LLM-судьи, тяжёлые зависимости, мультиязычные SDK, доменная логика продуктов, legacy-эвристики): явные отказы.

## Лицензия

MIT. Весь текст и схемы репозитория — оригинальный артефакт с чистым авторским правом; сторонний код и бинарные файлы не включены.
