# Нормативные стандарты (`STANDARDS.md`)

Документ описывает обязательные стандарты проектирования LLM-facing поверхностей (Корзина B). Здесь **0 исполняемого runtime-кода**: стандарты закрываются контрактами, JSON Schema и чек-листами. Ключевые слова `MUST`, `SHOULD`, `MAY` используются в нормативном смысле.

## 1. Область действия

Стандарты применяются к CLI-командам, MCP-инструментам, HTTP-эндпоинтам и библиотечным адаптерам, которые вызываются моделью или агентом. Схемы-контракты находятся в `schemas/`:

- `error-envelope.schema.json`
- `capability-index.schema.json`
- `tool-metadata.schema.json`
- `lifecycle-result.schema.json`
- `telemetry-event.schema.json`
- `elicitation-request.schema.json`

Стандарты не дублируют нативные механизмы протоколов и клиентов: `tools/list`, `inputSchema` / `outputSchema`, `ToolAnnotations`, `structuredContent`, `isError`, нативный `elicitation/create`, клиентский lazy search, компакцию, песочницы и HITL-подтверждения. Всё, что уже покрыто нативно, остаётся в Корзине A.

## 2. S1 — Плоские типизированные аргументы и строгие схемы

1. Все входные и выходные документы `MUST` описываться JSON Schema Draft 2020-12 с `"$schema": "https://json-schema.org/draft/2020-12/schema"`.
2. Каждый объект в схеме `MUST` иметь `"additionalProperties": false`.
3. Аргументы инструмента `MUST` быть плоскими и типизированными. Запрещены вложенные `--json`-полотна и передача сырого JSON-блоба строкой вместо типизированных полей (`P1`).
4. Свободный текст `SHOULD` заменяться `enum`, ограниченными `pattern` и явными лимитами длины/количества. Текстовые поля `MUST` иметь `maxLength`.
5. Числовые и строковые параметры `MUST` иметь явные границы (`minimum`, `maximum`, `minLength`, `maxLength`) там, где граница материальна для безопасности или стоимости.
6. Схема `MUST` проходить `jsonschema.Draft202012Validator.check_schema` и проверяться на позитивной и негативной фикстурах.
7. Read-only и mutating инструменты `MUST` быть разделены явно: либо отдельными именами, либо полем `mutability` метаданных; смешение режимов в одном инструменте запрещено.

## 3. S2 — Нейминг и намерения

1. Имена инструментов и команд `MUST` соответствовать `^[a-z][a-z0-9_]{1,47}$` и группироваться по задачам пользователя, а не по внутренней реализации.
2. Базовый глагол `MUST` отражать намерение: `query_*` / `list_*` / `get_*` (read-only), `validate_*`, `plan_*`, `apply_*`, `rollback_*`, `verify_*`, `doctor_*` (mutating или проверка).
3. Поле `intent` (строка ≤ 120 символов) `MUST` описывать результат намерения, а не механику реализации.
4. Метаданные инструмента `SHOULD` соответствовать `schemas/tool-metadata.schema.json`. Поля `mutability`, `idempotency`, `risk_class`, `preconditions`, `side_effects` дополняют нативные транспортные аннотации и не заменяют их.
5. Если фактическое побочное действие включает `destructive`, `risk_class` `MUST` быть `high`, а `requires_confirmation` `SHOULD` быть `true`.
6. Если `mutability` равна `read_only`, `side_effects` `MUST` содержать только `none`.

## 4. S3 — Fail-closed контракт ошибок

1. Ошибки `MUST` возвращаться в форме, соответствующей `schemas/error-envelope.schema.json` (совместимой с RFC 9457 по смыслу полей и с RFC 6901 по `field_path`).
2. Коды ошибок `MUST` быть стабильными строками `^[A-Z][A-Z0-9_]{1,63}$`. Общие коды используют префикс `E_*`; доменные коды — собственный `UPPER_SNAKE` префикс продукта.
3. Список `errors` `MUST` сортироваться детерминированно по `(field_path, code)`, затем по `message` для стабильности при равенстве ключей.
4. Конверт `MUST` содержать не более 20 элементов `errors`. При усечении `truncated` `MUST` быть `true`, `total` `MUST` быть ≥ 21, а `errors` `MUST` содержать ровно 20 элементов. При `truncated: false` `total` `MUST` быть ≤ 20.
5. `message` `MUST` быть длиной 1–160 символов; `recovery_hint` — 1–200 символов. Свободный текст ошибки `MUST NOT` повторять (эхо) входные значения, секреты, персональные данные или содержимое окружения.
6. `suggested_patch`, если присутствует, `MUST` быть массивом операций RFC 6902 (`add`, `remove`, `replace`, `move`, `copy`, `test`) с валидными RFC 6901 путями и лимитом ≤ 8 операций.
7. `next_step`, если присутствует, `MUST` быть одним из `retry`, `correct_input`, `request_clarification`, `escalate`, `none`.
8. `docs_ref`, если присутствует, `MUST` иметь вид `urn:agentx:docs:<path>` и указывать на документацию, доступную владельцу контракта.
9. `retryable` `MUST` быть `false`, если повтор того же запроса без изменений заведомо приведёт к той же ошибке.

Пример валидного конверта ошибок:

```json
{
  "version": 1,
  "code": "E_VALIDATION_FAILED",
  "message": "Request contains invalid fields.",
  "retryable": false,
  "errors": [
    {
      "code": "E_FIELD_RANGE",
      "field_path": "/filter/limit",
      "message": "Expected an integer within the allowed range.",
      "retryable": false,
      "recovery_hint": "Pass an integer between 1 and 100.",
      "next_step": "correct_input",
      "suggested_patch": [
        {
          "op": "replace",
          "path": "/filter/limit",
          "value": 50
        }
      ],
      "docs_ref": "urn:agentx:docs:standards/limits"
    }
  ],
  "truncated": false,
  "total": 1
}
```

## 5. S4 — Контракт мутаций и жизненного цикла

1. Любая мутирующая операция `MUST` следовать циклу:
   `validate -> plan(plan_handle) -> apply(expected_revision, idempotency_key) -> verify/doctor`, с доступным неразрушающим `rollback`.
2. `plan` `MUST` возвращать `plan_handle` с полями:
   - `plan_id` (`^plan_[A-Za-z0-9._:-]{8,120}$`);
   - `document_sha256` (64 hex-символа канонического JSON плана);
   - `expected_revision` (целое ≥ 0);
   - `idempotency_key` (opaque-идентификатор 8–128 символов).
3. `apply` `MUST NOT` применять изменения, не сославшись на выданный `plan_handle`, и `MUST` проверять совпадение `expected_revision` и `document_sha256`. Конфликт ревизии `MUST` завершаться fail-closed ошибкой, а не перезаписью.
4. `apply` `MUST` быть идемпотентным по `idempotency_key`: повтор с тем же ключом возвращает тот же результат и не выполняет мутацию повторно.
5. `rollback` `MUST` быть неразрушающим и воспроизводимым: он опирается на сохранённый план/снимок и `document_sha256`, а не на импровизацию модели.
6. `verify` и `doctor` `MUST` различаться: `verify` проверяет ожидаемые инварианты после операции; `doctor` диагностирует состояние поверхности/окружения и возвращает проверяемые факты.
7. Результаты всех фаз `MUST` соответствовать `schemas/lifecycle-result.schema.json`.
8. `status: ok` для `phase: verify` или `phase: doctor` `MUST` содержать `verify_report`. Если `passed: true`, то `not_run` `MUST` быть `0`, а среди `checks` `MUST NOT` быть статусов `fail` или `not_run`.
9. `status: aborted_budget` `MUST` содержать `error` и `budget.exhausted` не равный `none`.
10. `status: not_run` `MUST` иметь `evaluation: not_evaluated`; значение `not_evaluated` не может считаться успехом.

## 6. S5 — Структурное исключение секретов

1. Схемы, ошибки, метаданные, манифесты и логи `MUST NOT` содержать секреты, токены, пароли, приватные ключи, cookies и значения переменных окружения с учётными данными.
2. Для ссылки на учётные данные `MUST` использоваться только структурная ссылка вида `credential_ref` / auth-overlay, например `vault://org/key-ref`. Ссылка идентифицирует запись, но не содержит её значение.
3. Аутентификация `MUST` передаваться отдельным auth-overlay-механизмом на уровне транспорта/профиля, а не полем бизнес-аргумента инструмента.
4. Ошибки и телеметрия `MUST NOT` логировать заголовки авторизации, query-строки с токенами и тела учётных записей.
5. Формальный запрос уточнения (`schemas/elicitation-request.schema.json`) `MUST` иметь `secrets_requested: false`; запрашивать секрет у модели запрещено — допустима только ссылка `credential_ref`.

## 7. S6 — Прозрачность покрытия и provenance

1. Ответ `MUST` явно выражать состояние покрытия: `covered`, `unsupported`, `unknown` или `join_blocked`. Отсутствие данных `MUST NOT` маскироваться значением `0`, пустым массивом без пометки или `false`.
2. Если часть входных данных исключена фильтрами или не поддержана, ответ `MUST` содержать явные счётчики исключений (например, `excludedUnknownLevelCount`) или эквивалентное типизированное поле.
3. Неподдерживаемая возможность `MUST` возвращать машинный признак (`coverage: unsupported` и/или код `UNSUPPORTED`) и `null` в значении, если значение неизвестно; домысливание запрещено.
4. Отключённый воркер/провайдер `MUST` отражаться причиной (`reason: worker_disabled` или эквивалент) и не выглядеть как успешный пустой результат.
5. Доменные поля `provenance[]` и `issues[]` (или их аналоги) `MUST` сохраняться без переинтерпретации и без потери источника. Общий конверт ошибок не поглощает доменные поля: они остаются в ограниченном `details` или в доменной части ответа.
6. Самоотчёт модели `MUST NOT` считаться доказательством выполнения: доказательством служат детерминированные ассерты, wire-level факты и проверяемые отчёты `verify`/`doctor`.

## 8. S7 — Конечные бюджеты

1. Любой цикл инструментов/шагов `MUST` иметь конечные бюджеты: `max_steps`, `max_retries`, `wall_time_s`.
2. Исчерпание бюджета `MUST` завершать выполнение статусом `aborted_budget` с заполненным `budget.exhausted` (`steps`, `retries`, `wall_time`) и ошибкой с кодом семейства `E_BUDGET_*`.
3. Учёт использования (`steps_used`, `retries_used`, `elapsed_s`) `MUST` отражаться в `lifecycle-result` и `SHOULD` попадать в телеметрию.
4. Бесконечные ретраи, неограниченные пагинация и глубина вложенности без явного лимита запрещены.

## 9. S8 — Ограниченное уточнение

1. Уточнение у пользователя/вызывающей стороны `MUST` использоваться только при отсутствии материального решения, которое нельзя получить из доступных данных.
2. На поверхностях с нативным `elicitation/create` `MUST` использоваться нативный механизм; `schemas/elicitation-request.schema.json` применяется только там, где нативного механизма нет.
3. Формальный запрос `MUST` содержать `elicitation_id`, `phase`, `reason_code`, `prompt` (≤ 240), `questions` (1–8) и `secrets_requested: false`.
4. Вопрос типа `select` `MUST` иметь 2–12 уникальных вариантов; типы `confirm` и `text` `MUST NOT` иметь `options`.
5. Квота вопросов и жёсткий запрет уточнений запрещены (см. карантин в `docs/DESIGN.md`). Число вопросов определяется материальностью пробела.

## 10. S9 — Верификация и наблюдаемость

1. Для каждого принимаемого результата `SHOULD` существовать детерминированный ассерт (схема, инвариант, wire-level проверка), а не только субъективная оценка.
2. События прогонов `MUST` соответствовать `schemas/telemetry-event.schema.json` при использовании телеметрии.
3. `NOT_RUN` `MUST` преобразовываться в `NOT_EVALUATED`; `iar` и `false_success` в этом случае `MUST` быть `null`, а не `0`/`false`. Превращение `NOT_RUN` в `PASS` запрещено fail-closed.
4. `reasoning_effort` фиксируется честно: если провайдер/модель не поддерживает запрошенный уровень, `effort_supported` `MUST` быть `false`, а `effort_actual` `MUST` быть `not_supported`. Заявлять неподтверждённый уровень effort запрещено.
5. Телеметрия `MUST` быть обезличена и `MUST NOT` инжектироваться в промпт модели.

## 11. S10 — Версионирование, переименование и совместимость

1. Схемы `MUST` иметь стабильный `$id` вида `urn:agentx:schema:<name>:<version>`; несовместимое изменение полей `MUST` увеличивать версию.
2. Рабочее имя `sobol-agentx` и имя будущего пакета `sobol_agentx` являются переименовываемыми; схемы и идентификаторы `urn:agentx:*` от имени пакета не зависят.
3. Поля, помеченные в схеме как обязательные, `MUST` присутствовать; расширение объектов новыми полями запрещено без версии схемы (`additionalProperties: false`).

## 12. Нормативный чек-лист приёмки

| ID | Проверка | Условие `PASS` |
|---|---|---|
| `B-1` | Схемы | 6/6 файлов `schemas/*.schema.json` проходят `Draft202012Validator.check_schema` |
| `B-2` | Закрытость объектов | Во всех схемах у каждого объекта `additionalProperties: false` |
| `B-3` | Плоские аргументы | Нет вложенных `--json`-полотен; входы типизированы, `enum` и лимиты заданы |
| `B-4` | Ошибки | Сортировка `(field_path, code)`, лимит 20, `truncated`/`total`, запрет эха и секретов |
| `B-5` | Мутации | `validate -> plan -> apply -> rollback -> verify/doctor`, `expected_revision`, `idempotency_key`, `document_sha256` |
| `B-6` | Секреты | Только структурные ссылки `credential_ref`; 0 секретов в схемах, ошибках, манифестах |
| `B-7` | Покрытие | Явные статусы `covered` / `unsupported` / `unknown` / `NOT_RUN`, счётчики исключений, сохранённый provenance |
| `B-8` | Бюджеты | Конечные `max_steps`, `max_retries`, `wall_time_s`; исход `aborted_budget` |
| `B-9` | Fail-closed телеметрия | `NOT_RUN -> NOT_EVALUATED`, `not_evaluated -> iar=null, false_success=null`, честный `effort_actual` |
| `B-10` | Отсутствие дублирования | Нет замены нативных MCP discovery/annotations/elicitation/lazy search |
