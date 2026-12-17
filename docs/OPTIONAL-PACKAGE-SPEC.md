# Спецификация опционального пакета (`OPTIONAL-PACKAGE-SPEC.md`)

Документ описывает Корзину C: крошечный опциональный Python-пакет `sobol-agentx` v0.1.0 (`import sobol_agentx`; рабочее имя, легко переименовывается). В v0.1.0 пакет реализован как installable/importable skeleton; здесь зафиксированы границы, сигнатуры, соответствие схемам 1:1 и объективный критерий полезности. Модельный прогон `S0` не выполнялся: `NOT_RUN` / `NOT_EVALUATED`.

## 1. Жёсткие ограничения пакета

- Python `>= 3.11`.
- **Core-зависимости v0.1.0:** `pydantic>=2.7,<3`, `jsonschema>=4.18,<5`, `graphql-core>=3.2,<4` (готовые wheels без C-компиляции); `mcp>=1.6,<2` — только опциональный extra `[mcp-sdk]`; встроенный `sobol_agentx.mcp` не требует дополнительных зависимостей. Для импорта ядра не требуется сеть или внешние сервисы.
- 0 демонов, 0 сетевых вызовов, 0 фоновых процессов, 0 встроенных HTTP-клиентов.
- 0 промпт-инъекций: пакет не формирует и не инжектирует текст в промпт модели; телеметрия не инжектируется в промпт.
- 0 доменной логики продуктов: никаких ролей доставки профилей, квот, policy packs, игровых или каталожных данных.
- 0 секретов: пакет оперирует только структурными ссылками (`credential_ref`) и не читает значения учётных данных.
- Рабочее имя `sobol_agentx` переименовываемо. Идентификаторы схем `urn:agentx:schema:*` от имени пакета не зависят.

## 2. Состав модулей

| Модуль | Публичные типы/функции | Назначение |
|---|---|---|
| `sobol_agentx.errors` | `ErrorEnvelope`, `ErrorItem`, `PatchOp`, `ErrorDetails` | Конверт ошибок, сортировка, лимит, редэкшн |
| `sobol_agentx.capabilities` | `CapabilityIndex`, `CapabilityEntry`, `ToolMetadata` | Компактный индекс возможностей и семантические метаданные |
| `sobol_agentx.lifecycle` | `LifecycleResult`, `PlanHandle`, `VerifyReport`, `VerifyCheck`, `Artifact`, `BudgetGuard` | Типизированные результаты фаз и конечный бюджет |
| `sobol_agentx.telemetry` | `TelemetryEvent`, `Tokens` | Обезличенное событие прогона, fail-closed проверки |
| `sobol_agentx.schema` | `validate_document` | Тонкий адаптер валидации Draft 2020-12 → `ErrorEnvelope` |
| `sobol_agentx.canon` | `json_pointer`, `canonical_json_sha256` | RFC 6901 pointer и канонический SHA-256 JSON |

Все dataclass-типы используют `slots=True` и предоставляют `to_dict()` / `from_dict()`; сериализация полей строго совпадает с именами в `schemas/*.schema.json`.

### 2.0. Фактический состав v0.1.0 (`src/sobol_agentx/`)

- `app.py` (`AgentXApp`), `scenarios.py` (`Scenario`, `ScenarioRegistry`, динамический статус), `capabilities.py` (`Capability`, `CapabilityRegistry`, `CallerContext`, `AuthPolicy`), `lifecycle.py` (`BudgetGuard`, `PlanHandle`, `VerifyReport`, `LifecycleResult`, `MutationLifecycle`), `graphql.py` (`GraphQLAdapter`, `GraphQLPolicy`), `feedback.py` (`FeedbackRouter`, `JsonlFileFeedbackSink`, `CallbackFeedbackSink`, `InMemoryFeedbackSink`), `metrics.py` (`MetricsCollector`, `TelemetryEvent`, `Tokens`), `errors.py` (`ProblemDetail` RFC 9457 + `ErrorEnvelope`), `schema.py` (`validate_document`, `load_bundled_schema`), `canon.py`, `redact.py`, `mcp/` (`protocol.py`, `server.py`, `client.py`).
- `TelemetryEvent` живёт в `sobol_agentx.metrics` (модуль `sobol_agentx.telemetry` из ранней спецификации переименован без ломки JSON-схемы).
- 6 канонических JSON-схем включены в wheel как package data (`sobol_agentx/schemas/*.schema.json`).
- Offline-проверка v0.1.0: `pytest` (`L1-1..L1-10` — `PASS`, clean wheel install, E2E MCP stdio/in-memory на двух runnable demo, public-safe и coupling-скан); статус `S0` — `NOT_RUN` / `NOT_EVALUATED`.

### 2.1. Соотношение с reuse-first и Value-First (без нового runtime)

- **Корзина C не заменяет готовые OSS-средства:** eval-прогоны и телеметрия переиспользуют существующие harness (Inspect AI / Promptfoo) и стенд; `telemetry-event` — опциональный offline/dev конверт для воспроизводимости и fail-closed `NOT_RUN -> NOT_EVALUATED`, а не eval-движок и не промпт-инъекция.
- **`errors` — профиль поверх RFC 9457 Problem Details:** `ErrorEnvelope` выравнивается по семантике с problem details и добавляет компактные поля `field_path`/`recovery_hint`/`retryable`/`next_step`; он не изобретает второй транспортный протокол ошибок.
- **`capabilities` / `tool-metadata` — декларативный профиль:** при наличии нативного MCP `server/discover`/`tools/list`/`ToolAnnotations` и lazy search клиента они не дублируют discovery; дополнительные поля метаданных (`risk_class`/`preconditions`) вводятся только если потребляются детерминированной проверкой.
- **`lifecycle` — условный контур:** для мутирующих/высокорисковых сценариев; для read-only сценариев не обязателен. Бюджеты — калибровка, а не универсальная норма.
- **`elicitation`:** приоритет — нативный MCP `elicitation/create`; `elicitation-request.schema.json` (вне минимального ядра) применяется только там, где нативного механизма нет.
- **`Value Catalog` не является модулем пакета:** по вердикту `CONDITIONAL / PROFILE-FIRST` профиль ценности/сценариев/границ размещается в нативных `instructions`/`resources`/`prompts` и `tools/list`; новая схема не добавляется по умолчанию (максимум 1 схема Draft 2020-12 только при доказанном остаточном пробеле в `S0`).

## 3. `sobol_agentx.errors`

### 3.1. Сигнатуры

```python
from dataclasses import dataclass, field
from typing import Any, Literal, NotRequired, Required, TypedDict

NextStep = Literal["retry", "correct_input", "request_clarification", "escalate", "none"]

PatchOp = TypedDict(
    "PatchOp",
    {
        "op": Required[Literal["add", "remove", "replace", "move", "copy", "test"]],
        "path": Required[str],
        "from": NotRequired[str],
        "value": NotRequired[Any],
    },
)

class ErrorDetails(TypedDict, total=False):
    kind: str
    refs: list[str]

@dataclass(slots=True)
class ErrorItem:
    code: str
    field_path: str
    message: str
    retryable: bool
    recovery_hint: str | None = None
    next_step: NextStep | None = None
    suggested_patch: list[PatchOp] | None = None
    docs_ref: str | None = None
    details: ErrorDetails | None = None

    def to_dict(self) -> dict[str, Any]: ...

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ErrorItem": ...

@dataclass(slots=True)
class ErrorEnvelope:
    code: str
    message: str
    retryable: bool
    errors: list[ErrorItem]
    total: int
    truncated: bool = False
    version: int = 1
    docs_ref: str | None = None

    @classmethod
    def from_items(
        cls,
        items: list[ErrorItem],
        *,
        code: str,
        message: str,
        retryable: bool = False,
        docs_ref: str | None = None,
        limit: int = 20,
    ) -> "ErrorEnvelope": ...

    def to_dict(self) -> dict[str, Any]: ...
```

### 3.2. Инварианты

- `from_items` сортирует по `(field_path, code, message)`, ограничивает список `limit` (по умолчанию 20), ставит `truncated = len(items) > limit` и `total = len(items)` до усечения.
- `message <= 160`, `recovery_hint <= 200`, `suggested_patch <= 8`.
- `code` соответствует `^[A-Z][A-Z0-9_]{1,63}$`; `field_path` — валидный RFC 6901 pointer.
- Редэкшн: значения секретов/учётных данных не допускаются в `message`, `recovery_hint`, `docs_ref`, `details`; ошибка конструктора при обнаружении секретоподобного материала либо при попытке передать секрет как отдельное поле.
- Соответствие схеме: `schemas/error-envelope.schema.json` (включая вложенный `ErrorItem`, `PatchOp`, `ErrorDetails`).

## 4. `sobol_agentx.capabilities`

### 4.1. Сигнатуры

```python
from dataclasses import dataclass
from typing import Any, Literal

Mutability = Literal["read_only", "mutating"]
CapabilityKind = Literal[
    "validate", "plan", "apply", "rollback", "verify", "doctor",
    "probe", "query", "discover", "other",
]
Surface = Literal["cli", "mcp", "http", "library"]
RiskClass = Literal["low", "medium", "high"]
Idempotency = Literal["idempotent", "non_idempotent", "unknown"]
SideEffect = Literal["none", "local_write", "remote_write", "credential_use", "destructive"]

@dataclass(slots=True)
class CapabilityEntry:
    name: str
    intent: str
    mutability: Mutability
    kind: CapabilityKind
    input_schema_ref: str | None = None
    requires_confirmation: bool | None = None
    aliases: list[str] | None = None

    def to_dict(self) -> dict[str, Any]: ...

@dataclass(slots=True)
class CapabilityIndex:
    product: str
    surface: Surface
    capabilities: list[CapabilityEntry]
    total: int
    truncated: bool = False
    version: int = 1

    def to_json(self, *, max_bytes: int = 2048) -> str: ...
    def to_dict(self) -> dict[str, Any]: ...

@dataclass(slots=True)
class ToolMetadata:
    name: str
    intent: str
    mutability: Mutability
    idempotency: Idempotency
    risk_class: RiskClass
    preconditions: list[str]
    side_effects: list[SideEffect]
    requires_confirmation: bool
    capability_name: str | None = None
    docs_ref: str | None = None
    metadata_version: int = 1

    def to_dict(self) -> dict[str, Any]: ...
```

### 4.2. Инварианты

- `CapabilityIndex.to_json` сортирует `capabilities` по `name`, кодирует компактный детерминированный JSON и гарантирует размер `<= max_bytes` (цель 1.5–2 KB, по умолчанию 2048 байт).
- Если полный индекс не помещается в `max_bytes`, `to_json` детерминированно усекает хвост отсортированного списка, выставляет `truncated: true` и сохраняет исходный `total` (число возможностей до усечения). Если даже одна запись не помещается, поднимается `ValueError` (fail-closed, без молчаливой потери полей).
- `CapabilityIndex` — только для поверхностей без нативного lazy search (`cli`, `http`, `library`, либо `mcp` без клиентского deferred-механизма); при наличии нативного discovery он не является заменой `tools/list`.
- `ToolMetadata` дополняет нативные `ToolAnnotations`: при `mutability == "read_only"` допустим только `side_effects == ["none"]`; наличие `"destructive"` требует `risk_class == "high"`.
- Соответствие схемам: `schemas/capability-index.schema.json` и `schemas/tool-metadata.schema.json`.

## 5. `sobol_agentx.lifecycle`

### 5.1. Сигнатуры

```python
from dataclasses import dataclass
from typing import Any, Literal

Phase = Literal["validate", "plan", "apply", "rollback", "verify", "doctor"]
Status = Literal["ok", "error", "rejected", "needs_confirmation", "aborted_budget", "not_run"]
Evaluation = Literal["evaluated", "not_evaluated"]
Exhausted = Literal["none", "steps", "retries", "wall_time"]
CheckStatus = Literal["pass", "fail", "skipped", "not_run"]
ArtifactKind = Literal["schema", "document", "diff", "report", "plan"]

@dataclass(slots=True)
class BudgetGuard:
    max_steps: int
    max_retries: int
    wall_time_s: float
    steps_used: int = 0
    retries_used: int = 0
    elapsed_s: float = 0.0
    exhausted: Exhausted = "none"

    def step(self) -> bool: ...
    def retry(self) -> bool: ...
    def tick(self, delta_s: float) -> bool: ...
    @property
    def aborted(self) -> bool: ...
    def to_dict(self) -> dict[str, Any]: ...

@dataclass(slots=True)
class PlanHandle:
    plan_id: str
    document_sha256: str
    expected_revision: int
    idempotency_key: str

    def to_dict(self) -> dict[str, Any]: ...

@dataclass(slots=True)
class VerifyCheck:
    id: str
    status: CheckStatus
    detail: str | None = None

    def to_dict(self) -> dict[str, Any]: ...

@dataclass(slots=True)
class VerifyReport:
    passed: bool
    checks: list[VerifyCheck]
    not_run: int

    def to_dict(self) -> dict[str, Any]: ...

@dataclass(slots=True)
class Artifact:
    kind: ArtifactKind
    sha256: str
    uri: str

    def to_dict(self) -> dict[str, Any]: ...

@dataclass(slots=True)
class LifecycleResult:
    phase: Phase
    status: Status
    evaluation: Evaluation
    budget: BudgetGuard
    plan_handle: PlanHandle | None = None
    verify_report: VerifyReport | None = None
    error: "ErrorEnvelope | None" = None
    artifacts: list[Artifact] | None = None
    version: int = 1

    def to_dict(self) -> dict[str, Any]: ...
```

### 5.2. Инварианты

- `BudgetGuard.step()` увеличивает `steps_used`; при превышении `max_steps` фиксирует `exhausted = "steps"` и возвращает `False`. `retry()` аналогично для `max_retries` (`exhausted = "retries"`). `tick(delta_s)` увеличивает `elapsed_s`; при превышении `wall_time_s` фиксирует `exhausted = "wall_time"` и возвращает `False`. Все проверки fail-closed.
- `LifecycleResult` с `status == "aborted_budget"` требует `error` и `budget.exhausted != "none"`.
- `status == "not_run"` требует `evaluation == "not_evaluated"`; `not_evaluated` никогда не трактуется как успех.
- `phase == "plan"` и `status == "ok"` требуют `plan_handle`.
- `phase in {"verify", "doctor"}` и `status == "ok"` требуют `verify_report`.
- `VerifyReport.passed == True` требует `not_run == 0` и отсутствия проверок со статусами `fail` / `not_run`.
- `PlanHandle.document_sha256` — 64 hex-символа канонического JSON плана (`canonical_json_sha256`).
- Соответствие схеме: `schemas/lifecycle-result.schema.json`.

## 6. `sobol_agentx.telemetry`

### 6.1. Сигнатуры

```python
from dataclasses import dataclass
from typing import Any, Literal

RunStatus = Literal["RUN", "NOT_RUN"]
QualityVerdict = Literal["PASS", "FAIL", "NOT_EVALUATED"]
Grade = Literal["LOW", "MID", "HIGH"]

@dataclass(slots=True)
class Tokens:
    input: int
    output: int
    cached: int
    reasoning: int

    def to_dict(self) -> dict[str, Any]: ...

@dataclass(slots=True)
class TelemetryEvent:
    run_id: str
    run_status: RunStatus
    quality_verdict: QualityVerdict
    grade: Grade
    reasoning_effort_requested: str
    effort_supported: bool
    effort_actual: str
    tokens: Tokens
    task_cost_usd: float
    iar: float | None
    false_success: bool | None
    scenario_id: str | None = None
    event_version: int = 1

    def validate(self) -> None: ...
    def to_dict(self) -> dict[str, Any]: ...
    def to_jsonl(self) -> str: ...
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TelemetryEvent": ...
```

### 6.2. Инварианты (fail-closed)

- `run_status == "NOT_RUN"` требует `quality_verdict == "NOT_EVALUATED"`. Превращение `NOT_RUN` в `PASS` или `FAIL` невозможно: `validate()`/`from_dict()` поднимают `TelemetryInvariantError` (наследник `ValueError`).
- `run_status == "RUN"` требует `quality_verdict in {"PASS", "FAIL"}`.
- `quality_verdict == "NOT_EVALUATED"` требует `iar is None` и `false_success is None` (никаких «тихих нулей» и `false`).
- `quality_verdict in {"PASS", "FAIL"}` требует `iar: float` в диапазоне `0..100` и `false_success: bool`.
- Если `effort_supported is False`, то `effort_actual == "not_supported"`. Если `effort_supported is True`, `effort_actual != "not_supported"` и соответствует `^[a-z][a-z0-9_-]{0,31}$`.
- `reasoning_effort_requested` ортогонален грейду `LOW` / `MID` / `HIGH` и соответствует `^[a-z][a-z0-9_-]{0,31}$`.
- `tokens.input/output/cached/reasoning >= 0`, `task_cost_usd >= 0`.
- `to_jsonl()` возвращает одну строку без перевода строки в конце (перевод строки добавляет вызывающая сторона при записи JSONL).
- Телеметрия обезличена: `run_id` — opaque-идентификатор `^[A-Za-z0-9._:-]{8,64}$`; никаких персональных данных и секретов. События не инжектируются в промпт.
- Соответствие схеме: `schemas/telemetry-event.schema.json`.

## 7. `sobol_agentx.schema`

### 7.1. Сигнатура

```python
from collections.abc import Mapping
from typing import Any, Literal

def validate_document(
    document: object,
    schema: Mapping[str, Any],
    *,
    prefer_backend: Literal["auto", "stdlib", "jsonschema"] = "auto",
) -> ErrorEnvelope: ...
```

### 7.2. Поведение

- Возвращает `ErrorEnvelope` из `sobol_agentx.errors`: пустой `errors` (`total: 0`, `truncated: false`) означает успех; непустой — нарушения схемы.
- Порядок ошибок детерминирован: сортировка по `(field_path, code, message)`, лимит 20, корректные `truncated`/`total`.
- `prefer_backend="auto"`: при установленном необязательном пакете `jsonschema` используется `Draft202012Validator`; иначе — встроенный stdlib-валидатор, поддерживающий ключевые слова Draft 2020-12, необходимые для схем репозитория (`type`, `enum`, `const`, `pattern`, `required`, `properties`, `additionalProperties`, `items`, `minItems`, `maxItems`, `uniqueItems`, `minLength`, `maxLength`, `minimum`, `maximum`, `exclusiveMinimum`, `$ref` внутри документа, `allOf`, `anyOf`, `oneOf`, `not`, `if`/`then`/`else`, `contains`, `$defs`).
- Если выбранный backend не поддерживает встретившееся ключевое слово схемы, функция `MUST` завершаться fail-closed ошибкой `E_VALIDATOR_UNSUPPORTED`, а не молчаливым `PASS`.
- Необязательная зависимость `jsonschema` не импортируется на верхнем уровне модуля и не требуется для работы `errors`, `capabilities`, `lifecycle`, `telemetry`, `canon`.
- Нарушения схемы отображаются в коды семейства `E_SCHEMA_*`; путь формируется как RFC 6901 pointer.
- Соответствие схеме: результат соответствует `schemas/error-envelope.schema.json`.

## 8. `sobol_agentx.canon`

### 8.1. Сигнатуры

```python
from typing import Any

def json_pointer(*parts: str | int) -> str: ...
def canonical_json_sha256(value: object) -> str: ...
```

### 8.2. Поведение

- `json_pointer(*parts)` строит RFC 6901 pointer: пустой вызов возвращает `""`; части приводятся к строке; `~` экранируется как `~0`, `/` — как `~1`; каждая часть добавляется через `/`. Отрицательные индексы и недопустимые типы (кроме `str` и `int`) отклоняются `TypeError`/`ValueError`.
- `canonical_json_sha256(value)` детерминированно сериализует JSON-значение (объекты — по отсортированным ключам, компактные разделители без пробелов, UTF-8, `ensure_ascii=False`, без `NaN`/`Infinity`), кодирует в UTF-8 и возвращает 64 hex-символа SHA-256.
- Функция отклоняет не-JSON-типы и нестроковые ключи объектов fail-closed.
- Используется для `document_sha256` плана, `stable_prefix_sha256` манифестов доставки слоёв и `artifact.sha256`.
- Соответствие схеме: строковые значения `sha256` в `schemas/lifecycle-result.schema.json` (`^[0-9a-f]{64}$`).

## 9. Соответствие схемам 1:1

| Схема | Тип пакета | Обязательные поля (совпадают с `required` схемы) |
|---|---|---|
| `error-envelope.schema.json` | `ErrorEnvelope`, `ErrorItem`, `PatchOp`, `ErrorDetails` | `version`, `code`, `message`, `retryable`, `errors`, `truncated`, `total`; элемент — `code`, `field_path`, `message`, `retryable` |
| `capability-index.schema.json` | `CapabilityIndex`, `CapabilityEntry` | `version`, `product`, `surface`, `capabilities`, `truncated`, `total`; элемент — `name`, `intent`, `mutability`, `kind` |
| `tool-metadata.schema.json` | `ToolMetadata` | `metadata_version`, `name`, `intent`, `mutability`, `idempotency`, `risk_class`, `preconditions`, `side_effects`, `requires_confirmation` |
| `lifecycle-result.schema.json` | `LifecycleResult`, `PlanHandle`, `VerifyReport`, `VerifyCheck`, `Artifact`, `BudgetGuard` | `version`, `phase`, `status`, `evaluation`, `budget`; `BudgetGuard` — `max_steps`, `max_retries`, `wall_time_s`, `steps_used`, `retries_used`, `elapsed_s`, `exhausted`; `PlanHandle` — `plan_id`, `document_sha256`, `expected_revision`, `idempotency_key`; `VerifyReport` — `passed`, `checks`, `not_run` |
| `telemetry-event.schema.json` | `TelemetryEvent`, `Tokens` | `event_version`, `run_id`, `run_status`, `quality_verdict`, `grade`, `reasoning_effort_requested`, `effort_supported`, `effort_actual`, `tokens`, `task_cost_usd`, `iar`, `false_success`; `Tokens` — `input`, `output`, `cached`, `reasoning` |
| `elicitation-request.schema.json` | (вне минимального ядра; см. примечание) | `version`, `elicitation_id`, `phase`, `reason_code`, `prompt`, `questions`, `secrets_requested` |

Примечание: `elicitation-request.schema.json` описывает опциональный формальный запрос уточнения. Если пакет когда-либо получит helper для него, имя типа и поля должны совпадать со схемой 1:1; в минимальное ядро Корзины C он не входит.

## 10. Объективный критерий полезности: пакет или только стандарты

Решение принимает владелец после независимых приёмок. Критерий измерим и не зависит от вкусовых предпочтений.

| Критерий | Оставляем **только стандарты и схемы (Корзина B)** | Реализуем **опциональный пакет `sobol_agentx` (Корзина C)** |
|---|---|---|
| Реальное переиспользование | `< 2` внутренних Python-продукта готовы импортировать `>= 2` модуля из Корзины C | **`>= 2` внутренних Python-продукта** реально импортируют **`>= 2` общих модуля** (`ErrorEnvelope` + `canon` / `lifecycle` / `schema`) |
| Runtime-цена | Любой рост внешних зависимостей, запуск демона или изменение wire-формата | Строго **0 обязательных внешних зависимостей** (stdlib-only Python `>= 3.11`), **0 демонов**, **0 изменений** нативных MCP-транспортов |
| Эффект на `HIGH` / `CpAO` | Есть `HIGH`-drag (`ΔIAR < -1 п.п.` или `over-asking > +5 п.п.` или `CpAO > +20%`) | `HIGH`-drag отсутствует (`ΔIAR >= -1 п.п.`, `CpAO <= +20%`), а на stateful-сценариях (`S3`/`S4`) сохраняется или улучшается детерминизм ошибок и верификации |
| Дрейф контрактов | Продукты написаны на разных языках и не делят валидатор | Единый код `ErrorEnvelope` + `canonical_json_sha256` + `validate_document` устраняет расхождение реализаций между продуктами |

Дополнительно: если хотя бы один продукт требует сетевого/демонного поведения или обязательной тяжёлой зависимости, пакет отклоняется (Корзина D), а соответствующие стандарты остаются в силе.

## 11. Границы поставки

- В этом репозитории нет `pyproject.toml`, исходников пакета и тестов пакета: только спецификация.
- Реализация (если одобрена) поставляется отдельным изменением с тестами на stdlib-only импорт, 1:1 соответствие схемам и негативные проверки fail-closed инвариантов.
- Схемы в `schemas/` самодостаточны и могут использоваться без пакета.
