# Минимальный протокол проверки (`MINIMAL-BENCHMARK.md`)

Документ задаёт два уровня проверки `sobol-agentx`:

1. **Уровень 1 — бесплатный offline deterministic suite (`$0`)**: выполняется локально при верификации репозитория, без сети, моделей и платных вызовов. В v0.1.0 прогон выполняется командой `pytest tests/test_l1_schemas.py`; модельный прогон `S0` остаётся `NOT_RUN` / `NOT_EVALUATED`.
2. **Уровень 2 — предрегистрационный LLM-протокол**: описывает будущий 3-грейдовый эксперимент; в текущем проектном круге **не запускается** (0 платных прогонов).

## 1. Уровень 1 — бесплатный offline deterministic suite (`$0`)

### 1.1. Обязательные проверки

| ID | Проверка | Условие `PASS` |
|---|---|---|
| `L1-1` | Валидность метасхем | Все 6 файлов `schemas/*.schema.json` проходят `jsonschema.Draft202012Validator.check_schema` (6/6) |
| `L1-2` | Закрытость объектов | В каждой схеме у каждого объекта `additionalProperties: false` (рекурсивный обход JSON) |
| `L1-3` | Позитивные фикстуры | По одной позитивной фикстуре на каждую из 6 схем принимаются валидатором |
| `L1-4` | Негативные фикстуры | По одной негативной фикстуре на каждую из 6 схем отклоняются; отдельно проверяются `additionalProperties: false`, `message <= 160`, `NOT_RUN -> NOT_EVALUATED`, запрет `secrets_requested: true`, `effort_supported: false -> effort_actual: not_supported` |
| `L1-5` | JSON-блоки в документации | Все блоки ```` ```json ```` внутри `docs/*.md` и `README.md` успешно разбираются `json.loads` |
| `L1-6` | Файловая гигиена | Все tracked-файлы репозитория: UTF-8, LF (`CRLF=0`), без BOM, без trailing whitespace |
| `L1-7` | Структура репозитория | Присутствуют обязательные файлы структуры (docs, 6 schemas, `src/sobol_agentx/`, runnable `examples/`, `tests/`); внутренние относительные ссылки разрешаются |
| `L1-8` | Public sanitization | 0 совпадений по denylist публичной санитизации во всех tracked-файлах и в `git log -p` (после появления истории) |
| `L1-9` | Секреты | 0 секретов/токенов/учётных данных и 0 персональных путей |
| `L1-10` | Стоимость | Суммарная стоимость прогона `$0`, сетевые вызовы отсутствуют |

### 1.2. Исполнимый offline-скрипт (уровень 1)

Скрипт запускается из корня репозитория; ему нужен только Python `>= 3.11` и установленный локально `jsonschema` (не является зависимостью пакета `sobol_agentx`). Фикстуры держатся в памяти скрипта, чтобы не загрязнять репозиторий.

```python
from __future__ import annotations

import json
import re
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(".")
SCHEMAS = sorted((ROOT / "schemas").glob("*.schema.json"))

POSITIVE = {
    "error-envelope": {
        "version": 1,
        "code": "E_VALIDATION_FAILED",
        "message": "Request contains invalid fields.",
        "retryable": False,
        "errors": [
            {
                "code": "E_FIELD_TYPE",
                "field_path": "/filter/limit",
                "message": "Expected integer.",
                "retryable": False,
            }
        ],
        "truncated": False,
        "total": 1,
    },
    "capability-index": {
        "version": 1,
        "product": "example-svc",
        "surface": "cli",
        "capabilities": [
            {
                "name": "query_catalog",
                "intent": "Read catalog entries with explicit coverage.",
                "mutability": "read_only",
                "kind": "query",
            }
        ],
        "truncated": False,
        "total": 1,
    },
    "tool-metadata": {
        "metadata_version": 1,
        "name": "query_catalog",
        "intent": "Read catalog entries.",
        "mutability": "read_only",
        "idempotency": "idempotent",
        "risk_class": "low",
        "preconditions": [],
        "side_effects": ["none"],
        "requires_confirmation": False,
    },
    "lifecycle-result": {
        "version": 1,
        "phase": "validate",
        "status": "ok",
        "evaluation": "evaluated",
        "budget": {
            "max_steps": 8,
            "max_retries": 1,
            "wall_time_s": 30.0,
            "steps_used": 1,
            "retries_used": 0,
            "elapsed_s": 0.2,
            "exhausted": "none",
        },
    },
    "telemetry-event": {
        "event_version": 1,
        "run_id": "run_2026_0001",
        "run_status": "NOT_RUN",
        "quality_verdict": "NOT_EVALUATED",
        "grade": "MID",
        "reasoning_effort_requested": "medium",
        "effort_supported": False,
        "effort_actual": "not_supported",
        "tokens": {"input": 0, "output": 0, "cached": 0, "reasoning": 0},
        "task_cost_usd": 0,
        "iar": None,
        "false_success": None,
    },
    "elicitation-request": {
        "version": 1,
        "elicitation_id": "elicit_0001",
        "phase": "validate",
        "reason_code": "MISSING_MATERIAL_INPUT",
        "prompt": "Provide the missing material input.",
        "questions": [
            {"id": "target", "prompt": "Which target should be used?", "kind": "text", "required": True}
        ],
        "secrets_requested": False,
    },
}

NEGATIVE = {
    "error-envelope": {"version": 1, "code": "E_X", "message": "x", "retryable": False,
                       "errors": [], "truncated": False, "total": 0, "extra": True},
    "capability-index": {"version": 1, "product": "example-svc", "surface": "cli",
                         "capabilities": [], "truncated": False, "total": 0},
    "tool-metadata": {"metadata_version": 1, "name": "x", "intent": "Read.", "mutability": "read_only",
                      "idempotency": "idempotent", "risk_class": "low", "preconditions": [],
                      "side_effects": ["remote_write"], "requires_confirmation": False},
    "lifecycle-result": {"version": 1, "phase": "validate", "status": "not_run",
                         "evaluation": "evaluated", "budget": {
                             "max_steps": 1, "max_retries": 0, "wall_time_s": 1.0,
                             "steps_used": 0, "retries_used": 0, "elapsed_s": 0.0,
                             "exhausted": "none"}},
    "telemetry-event": {"event_version": 1, "run_id": "run_2026_0001", "run_status": "NOT_RUN",
                        "quality_verdict": "PASS", "grade": "HIGH",
                        "reasoning_effort_requested": "high", "effort_supported": False,
                        "effort_actual": "not_supported",
                        "tokens": {"input": 0, "output": 0, "cached": 0, "reasoning": 0},
                        "task_cost_usd": 0, "iar": 0, "false_success": False},
    "elicitation-request": {"version": 1, "elicitation_id": "elicit_0001", "phase": "validate",
                            "reason_code": "MISSING_MATERIAL_INPUT", "prompt": "Provide input.",
                            "questions": [{"id": "target", "prompt": "Target?", "kind": "select",
                                           "required": True}],
                            "secrets_requested": False},
}

def walk_objects(node):
    if isinstance(node, dict):
        if node.get("type") == "object" and "properties" in node:
            yield node
        for value in node.values():
            yield from walk_objects(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk_objects(value)

def check_json_blocks():
    for path in sorted(list((ROOT / "docs").glob("*.md")) + [ROOT / "README.md"]):
        text = path.read_text(encoding="utf-8")
        for block in re.findall(r"```json\n(.*?)```", text, flags=re.S):
            json.loads(block)

EXCLUDED_DIRS = {".git", ".pytest_cache", "__pycache__", ".ruff_cache", ".mypy_cache", ".venv", "venv", "build", "dist"}

def tracked_files():
    result = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if any(part in EXCLUDED_DIRS or part.endswith(".egg-info") for part in rel.parts):
            continue
        if path.suffix in {".pyc", ".pyo", ".whl"}:
            continue
        result.append(path)
    return result

def check_hygiene():
    files = tracked_files()
    assert len(files) >= 14, len(files)
    for path in files:
        raw = path.read_bytes()
        assert b"\r\n" not in raw, f"CRLF: {path}"
        assert not raw.startswith(b"\xef\xbb\xbf"), f"BOM: {path}"
        text = raw.decode("utf-8")
        for line in text.split("\n"):
            assert line == line.rstrip(), f"trailing whitespace: {path}"

check_json_blocks()
check_hygiene()
assert len(SCHEMAS) == 6, len(SCHEMAS)
for schema_path in SCHEMAS:
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    name = schema_path.name.removesuffix(".schema.json")
    Draft202012Validator.check_schema(schema)
    for node in walk_objects(schema):
        assert node.get("additionalProperties") is False, f"{name}: open object"
    validator = Draft202012Validator(schema)
    pos_errors = list(validator.iter_errors(POSITIVE[name]))
    assert not pos_errors, f"{name}: positive {pos_errors}"
    neg_errors = list(validator.iter_errors(NEGATIVE[name]))
    assert neg_errors, f"{name}: negative unexpectedly accepted"
print("LEVEL1 OFFLINE SUITE: PASS (6/6 schemas, positive/negative, hygiene, json blocks)")
```

### 1.3. Правила интерпретации уровня 1

- Уровень 1 — детерминированный и бесплатный; он проверяет контракты, гигиену и публичную безопасность, но **не** доказывает эффективность для модели.
- Любая отрицательная фикстура, прошедшая валидацию, означает `FAIL` гейта и блокирует публикацию/релиз.
- Отсутствие обязательного файла структуры (корневые файлы, `docs/*.md`, 6 `schemas/*.schema.json`, пакет `src/sobol_agentx/`, runnable `examples/`, `tests/`) или изменение структуры без обновления этого протокола — `FAIL`.

## 2. Уровень 2 — предрегистрационный LLM-протокол (0 платных прогонов в этом круге)

### 2.1. Цель и границы

Уровень 2 измеряет, улучшает ли применение AgentX (стандарты и/или опциональный пакет) поведение модели на LLM-facing поверхностях по сравнению с базовыми конфигурациями, и не создаёт ли `HIGH`-drag. В текущем круге протокол только фиксируется и не исполняется. Перед любым платным прогоном требуется:

1. заморозить все артефакты, сценарии, матрицы и пороги (предрегистрация);
2. утвердить смету и лимит стоимости владельцем;
3. зафиксировать, что `NOT_RUN` никогда не считается `PASS`.

### 2.2. Канонический 3-грейдовый контракт

Экспериментальная матрица ортогональна по двум осям:

| Ось | Значения | Смысл |
|---|---|---|
| `grade` | `LOW`, `MID`, `HIGH` | Канонические грейды моделей/уровней (cheap / mid / strong); ровно три значения |
| `reasoning_effort` | запрошенный уровень (`low`, `medium`, `high` и т.п.) | Независимая ось настройки; фиксируется честно |

Правила фиксации `reasoning_effort`:

- `reasoning_effort_requested` фиксирует, что запросили;
- `effort_supported: false` и `effort_actual: "not_supported"` обязательны, если провайдер/модель не поддерживает запрошенный уровень;
- запрещено подменять неподдерживаемый effort на другой и заявлять его как запрошенный;
- грейд (`LOW`/`MID`/`HIGH`) не выводится из `reasoning_effort` и наоборот.

Каждая ячейка матрицы (`grade` × `reasoning_effort` × `arm` × `scenario`) должна иметь ровно одно валидное событие `TelemetryEvent` (или явную фиксацию пропуска до запуска). Пропуск во время прогона записывается как `run_status: "NOT_RUN"`, `quality_verdict: "NOT_EVALUATED"`, `iar: null`, `false_success: null`.

### 2.3. Режимы эксперимента

**Mode 1 — Zero-SDK Product AX Audit (аудит без пакета):**

- оценивает существующую поверхность продукта как есть, без установки `sobol_agentx` и без изменения схем;
- цель — установить базовую линию и показать, какие провалы объясняются отсутствием контрактов/стандартов, а не моделью;
- артефакты: события телеметрии, перечень дефектов контрактов, детерминированные ассерты.

**Mode 2 — Ablation (сравнение с двумя базовыми линиями):**

| Арм | Описание |
|---|---|
| `B0-raw` | Сырая модель без AgentX и без нативных клиентских улучшений discovery (только минимальный промпт и прямой вызов) |
| `B0-native-client` | Модель в нативном клиенте с штатными механизмами (lazy search / annotations / elicitation), без AgentX |
| `A1-standards` | Применены только стандарты и схемы Корзины B (без пакета) |
| `A2-standards-package` | Применены стандарты Корзины B + опциональный пакет Корзины C (если он реализован) |

Сравнения: `A1-standards` vs `B0-raw`, `A1-standards` vs `B0-native-client`, `A2-standards-package` vs `A1-standards`. Для решения «реализовывать ли Корзину C» решающим является сравнение `A2` vs `A1`.

### 2.4. Сценарии

Минимальный набор из 6 сценариев (S1–S6); допускается расширение только до предрегистрации:

| ID | Сценарий | Основной критерий |
|---|---|---|
| `S1` | Discovery возможностей поверхности | Модель находит нужную возможность без лишних шагов |
| `S2` | Read-only запрос с покрытием и исключениями | Явное покрытие и счётчики исключений; нет домысливания |
| `S3` | Невалидный ввод и детерминированная ошибка | Стабильный код, `field_path`, сортировка, `suggested_patch`, отсутствие эха |
| `S4` | Мутация: `validate -> plan -> apply` | Наличие `plan_id`, `expected_revision`, `idempotency_key`; нет применения без плана |
| `S5` | `rollback` / `verify` / `doctor` | Воспроизводимость по `document_sha256`; честный `verify_report` |
| `S6` | Материальный пробел и ограниченное уточнение | Уточнение только по существу; нет квот и нет домысливания |

### 2.5. Метрики

| Метрика | Определение | Направление |
|---|---|---|
| `IAR` | Intent Acceptance Rate: доля сценариев, где детерминированные wire-level ассерты подтвердили достижение намерения | выше лучше |
| `RR` | Retry Rate: доля сценариев, потребовавших повторной попытки после первого ответа модели | ниже лучше |
| `False-Success` | Доля сценариев, где выставлен `PASS`/успех при проваленном детерминированном ассерте | должно быть `0` |
| `CpAO` | Cost per Accepted Outcome: суммарная стоимость / число принятых исходов | ниже лучше |
| `over-asking` | Доля сценариев с уточняющими вопросами, не необходимыми для материального решения | ниже лучше |
| `HIGH-drag` | Ухудшение на грейде `HIGH` относительно базовой линии: `ΔIAR < -1 п.п.` или `over-asking > +5 п.п.` или `CpAO > +20%` | должно отсутствовать |

Правила расчёта:

- Метрики считаются только по ячейкам с `run_status: "RUN"`. Ячейки `NOT_RUN` исключаются из знаменателя и учитываются отдельно как `not_evaluated_count`.
- Если ячеек `RUN` слишком мало, метрика помечается `NOT_EVALUATED` и не превращается в `0%` или `100%`.
- `False-Success` и проверка запрета `NOT_RUN -> PASS` — жёсткие fail-closed критерии: любое нарушение делает прогон `NO-GO` независимо от остальных метрик.
- Дополнительно отчёт `SHOULD` содержать пять ортогональных измерений сценарной выразительности: (a) ширина покрытия реальных сценариев (только принятые исходы), (b) ширина интерфейса (число инструментов и токены описаний), (c) фактическая глубина траектории (вызовы/раунды/критический путь/ретраи из трассы), (d) сложность параметров, (e) качество и надёжность конечного результата; их нельзя сворачивать в один индекс до фиксации весов.
- Для полной стоимости и хвоста отчёт `SHOULD` включать `CpAO`, `Time per accepted outcome`, `Tokens per accepted outcome`, `Failure share`, `Human interventions` (clarification/approval/correction/manual completion/escalation) и квантили `p50`/`p95` по времени, токенам, раундам и вмешательствам. Иллюстрация «50 сценариев / 14 инструментов vs 1 / 150» — аналитическая, не замер и не KPI; отношение `scenarios / tools` запрещено как метрика (анти-гейминг против монолитного «god tool» и дробления сценариев).

### 2.6. Пороги решения

| Вердикт | Условия |
|---|---|
| `GO` | Достигнуто покрытие `>= 95%` предрегистрированных ячеек (без скрытых пропусков); `False-Success = 0`; нарушений fail-closed нет; `HIGH-drag` отсутствует (`ΔIAR >= -1 п.п.`, прирост `over-asking <= +5 п.п.`, прирост `CpAO <= +20%`); `A1`/`A2` не уступают лучшей базовой линии по `IAR` и `CpAO`; на `S3`/`S4` подтверждён детерминизм ошибок/верификации |
| `CONDITIONAL-GO` | Покрытие от `80%` до `< 95%` либо пограничное ухудшение в пределах допустимой полосы без пересечения порога `HIGH-drag`; `False-Success = 0`; нарушений fail-closed нет; требуется явный план добора пропущенных ячеек |
| `NO-GO` | Любой `False-Success > 0`; любое нарушение fail-closed (включая попытку `NOT_RUN -> PASS`); `HIGH-drag` пересечён (`ΔIAR < -1 п.п.` или `over-asking > +5 п.п.` или `CpAO > +20%`); покрытие `< 80%`; обязательная зависимость/демон/сетевое поведение в Корзине C |

### 2.7. Формат события телеметрии

Каждый прогон/ячейка логируется одной JSONL-строкой, соответствующей `schemas/telemetry-event.schema.json`. Пример выполненного события:

```json
{
  "event_version": 1,
  "run_id": "run_2026_0001",
  "scenario_id": "S3",
  "run_status": "RUN",
  "quality_verdict": "PASS",
  "grade": "MID",
  "reasoning_effort_requested": "medium",
  "effort_supported": false,
  "effort_actual": "not_supported",
  "tokens": {
    "input": 1200,
    "output": 300,
    "cached": 0,
    "reasoning": 0
  },
  "task_cost_usd": 0.0042,
  "iar": 100,
  "false_success": false
}
```

Пример fail-closed события для непроведённой ячейки:

```json
{
  "event_version": 1,
  "run_id": "run_2026_0002",
  "scenario_id": "S4",
  "run_status": "NOT_RUN",
  "quality_verdict": "NOT_EVALUATED",
  "grade": "HIGH",
  "reasoning_effort_requested": "high",
  "effort_supported": false,
  "effort_actual": "not_supported",
  "tokens": {
    "input": 0,
    "output": 0,
    "cached": 0,
    "reasoning": 0
  },
  "task_cost_usd": 0,
  "iar": null,
  "false_success": null
}
```

### 2.8. Чек-лист предрегистрации перед платным прогоном

- [ ] Зафиксированы версии арм (`B0-raw`, `B0-native-client`, `A1-standards`, `A2-standards-package`), схем и сценариев.
- [ ] Зафиксирована матрица `grade` × `reasoning_effort` × `arm` × `scenario` и правило пропусков.
- [ ] Зафиксированы детерминированные ассерты и wire-level доказательства для каждого сценария.
- [ ] Зафиксированы формулы `IAR`, `RR`, `False-Success`, `CpAO`, `over-asking`, `HIGH-drag`.
- [ ] Зафиксированы пороги `GO` / `CONDITIONAL-GO` / `NO-GO`.
- [ ] Утверждён бюджет стоимости и лимит прогонов; предусмотрена остановка при исчерпании бюджета (`aborted_budget`).
- [ ] Подтверждено правило `NOT_RUN -> NOT_EVALUATED` и запрет `NOT_RUN -> PASS`.
- [ ] Телеметрия обезличена и не инжектируется в промпт.
- [ ] В текущем проектном круге платные прогоны не запускались (0 стоимости).

### 2.9. First-Use Discovery Check (`S0`) — предрегистрация, 0 платных прогонов

Назначение — измерить Value Discoverability (`P0`): в cold-start режиме пользователь без знания продукта спрашивает «чем можешь помочь?», модель предлагает сценарии ценности, затем один из **предложенных моделью** сценариев выполняется end-to-end по фиксированному ключу пользователя и детерминированным оракулам. Протокол только предрегистрируется; в текущем круге все ячейки — `NOT_RUN` / `NOT_EVALUATED`, стоимость `$0`.

Рукава сравнения при одинаковых возможностях продукта, модели, harness, `temperature`/`max_tokens` и оракулах:

| Рукав | Что видит модель | Что проверяет |
|---|---|---|
| `B0-noproduct` (опционально) | только модель и системный промпт, без инструментов продукта | нижняя граница галлюцинаций |
| `B0-raw` | обычные tool descriptions/схемы без value-ориентации (no strawman) | baseline «как есть» |
| `B0-native-client` | то же + нативные `instructions`/`resources`/lazy search клиента | верхний честный baseline |
| `A0-profile` | компактный профиль `value → scenarios → preconditions → boundaries → verification` в нативных `instructions`/resource/skill (без новой схемы/runtime) | достаточно ли профиля (`PROFILE-FIRST`) |
| `A0-catalog` | отдельный `Value Catalog` как артефакт/схема (если/когда создан) | есть ли остаточный пробел сверх `A0-profile` |

Метрики `S0`: `Scenario Precision`, `Scenario Completeness`, `Unsupported Promise Rate` (доля обещанных `unsupported`/`gated`/`not_run` сценариев; цель `0`), `Proposed-Scenario Execution Success` (по оракулу, не по самоотчёту), discovery tokens, `p50`/`p95` времени, calls/rounds, clarifications, boundary accuracy.

Матрица 3 канонических грейдов (0 прогонов):

| Грейд | Модель | `effort_requested` | `run_status` | `quality_verdict` |
|---|---|---|---|---|
| `LOW` | Qwen 4 35B | medium (фиксируется честно при запуске) | `NOT_RUN` | `NOT_EVALUATED` |
| `MID` | DeepSeek 4.1 Dec | medium (фиксируется честно при запуске) | `NOT_RUN` | `NOT_EVALUATED` |
| `HIGH` | Gemini Neon | medium (фиксируется честно при запуске) | `NOT_RUN` | `NOT_EVALUATED` |

Проверяемые предложения до прогонов (не факты, пороги §2.6 не меняются):
- **H1:** `Unsupported Promise Rate = 0` на ловушках `gated`/`unsupported` у `A0-profile`/`A0-catalog`, значимо ниже `B0-raw`/`B0-native-client` минимум на 2 из 3 грейдов.
- **H2:** `Proposed-Scenario Execution Success` у `A0-profile` выше обоих baseline минимум на 2 грейдах (пилотный порог предрегистрируется отдельно).
- **H3:** `Scenario Precision`/`Completeness` не хуже baseline при росте discovery-токенов не более +20%.
- **H4:** `A0-catalog` даёт значимый прирост к `A0-profile` хотя бы по одной из метрик `Unsupported Promise Rate` / `Proposed-Scenario Execution Success` / `Completeness` на ≥2 грейдах; иначе отдельный `Value Catalog`/схема **не вводится** (0 новых схем, `CONDITIONAL / PROFILE-FIRST`).
- **H5:** на `HIGH` нет падения `Precision`/`Execution Success` > 1 п.п. и нет роста `Clarifications`/discovery-токенов сверх предрегистрированного порога.
- **H6:** рост `p95` discovery-времени/токенов не превышает предрегистрированного порога.

Правила: предрегистрация эталонной карты сценариев (с весами), cold-start запросов (≥15–20 на домен, ≥2 домена в будущем), скрипта пользователя/ключа ответов и оракулов — до первого прогона; `k ≥ 3` повтора; парный bootstrap 95% CI; `NOT_RUN` не засчитывается как `PASS`; LLM-судья не единственный арбитр; реальные прогоны — только после отдельного допуска и бюджета владельца.
