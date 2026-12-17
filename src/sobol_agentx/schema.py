"""JSON Schema Draft 2020-12 validation and bundled schema loading."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from importlib import resources
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from .canon import json_pointer_from_path
from .errors import ErrorEnvelope, ErrorItem, ProblemDetail, sanitize_code

SCHEMA_NAMES: tuple[str, ...] = (
    "capability-index",
    "elicitation-request",
    "error-envelope",
    "lifecycle-result",
    "telemetry-event",
    "tool-metadata",
)

_SCHEMA_SUFFIX = ".schema.json"
_URN_PREFIX = "urn:agentx:schema:"
_KEYWORD_CODES: dict[str, str] = {
    "required": "E_REQUIRED_FIELD",
    "additionalProperties": "E_ADDITIONAL_PROPERTY",
    "type": "E_FIELD_TYPE",
    "enum": "E_FIELD_ENUM",
    "const": "E_FIELD_CONST",
    "pattern": "E_FIELD_PATTERN",
    "minLength": "E_FIELD_LENGTH",
    "maxLength": "E_FIELD_LENGTH",
    "minimum": "E_FIELD_RANGE",
    "maximum": "E_FIELD_RANGE",
    "exclusiveMinimum": "E_FIELD_RANGE",
    "exclusiveMaximum": "E_FIELD_RANGE",
    "minItems": "E_FIELD_COUNT",
    "maxItems": "E_FIELD_COUNT",
    "minProperties": "E_FIELD_COUNT",
    "maxProperties": "E_FIELD_COUNT",
    "uniqueItems": "E_FIELD_UNIQUE",
    "anyOf": "E_FIELD_INVALID",
    "oneOf": "E_FIELD_INVALID",
    "allOf": "E_FIELD_INVALID",
    "not": "E_FIELD_INVALID",
    "contains": "E_FIELD_INVALID",
    "if": "E_FIELD_INVALID",
}
_KEYWORD_HINTS: dict[str, str] = {
    "required": "Provide the missing required field.",
    "additionalProperties": "Remove fields that are not allowed by the schema.",
    "type": "Use the schema-declared JSON type.",
    "enum": "Use one of the allowed enum values.",
    "const": "Use the required constant value.",
    "pattern": "Match the schema-declared pattern.",
    "minLength": "Provide a longer string.",
    "maxLength": "Shorten the string to the schema limit.",
    "minimum": "Use a value at or above the minimum.",
    "maximum": "Use a value at or below the maximum.",
    "exclusiveMinimum": "Use a value above the exclusive minimum.",
    "exclusiveMaximum": "Use a value below the exclusive maximum.",
    "minItems": "Provide more items.",
    "maxItems": "Provide fewer items.",
    "uniqueItems": "Remove duplicate items.",
    "minProperties": "Provide more properties.",
    "maxProperties": "Provide fewer properties.",
}

_SCHEMA_CACHE: dict[str, dict[str, Any]] = {}


def _normalize_schema_name(name: str) -> str:
    raw = str(name).strip()
    if raw.startswith(_URN_PREFIX):
        parts = raw.split(":")
        if len(parts) >= 4:
            raw = parts[3]
    if raw.endswith(_SCHEMA_SUFFIX):
        raw = raw[: -len(_SCHEMA_SUFFIX)]
    elif raw.endswith(".json"):
        raw = raw[: -len(".json")]
    if raw not in SCHEMA_NAMES:
        raise FileNotFoundError(
            f"Unknown bundled schema {name!r}. Available: {', '.join(SCHEMA_NAMES)}"
        )
    return raw


def _bundled_schema_paths(base: str) -> list[Any]:
    filename = f"{base}{_SCHEMA_SUFFIX}"
    candidates: list[Any] = []
    try:
        package_dir = resources.files("sobol_agentx")
        bundled = package_dir / "schemas" / filename
        if bundled.is_file():
            return [bundled]
        candidates.append(bundled)
    except (ModuleNotFoundError, FileNotFoundError, AttributeError):
        pass
    repo_schema = Path(__file__).resolve().parents[2] / "schemas" / filename
    candidates.append(repo_schema)
    return candidates


def load_bundled_schema(name: str) -> dict[str, Any]:
    """Load one of the six canonical AgentX JSON Schemas by name or URN."""
    base = _normalize_schema_name(name)
    if base in _SCHEMA_CACHE:
        return json.loads(json.dumps(_SCHEMA_CACHE[base]))
    last_error: Exception | None = None
    for candidate in _bundled_schema_paths(base):
        try:
            if hasattr(candidate, "read_text"):
                try:
                    text = candidate.read_text(encoding="utf-8")
                except TypeError:
                    text = candidate.read_text()
            else:
                text = Path(candidate).read_text(encoding="utf-8")
            schema = json.loads(text)
            if not isinstance(schema, dict):
                raise ValueError(f"Bundled schema {base!r} is not a JSON object")
            _SCHEMA_CACHE[base] = schema
            return json.loads(json.dumps(schema))
        except Exception as exc:  # pragma: no cover - diagnostic path
            last_error = exc
            continue
    raise FileNotFoundError(f"Bundled schema {base!r} not found: {last_error}")


def _code_for_keyword(keyword: str) -> str:
    if keyword in _KEYWORD_CODES:
        return _KEYWORD_CODES[keyword]
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", keyword).upper().strip("_")
    return sanitize_code(f"E_SCHEMA_{cleaned}", fallback="E_FIELD_INVALID")


def _message_for_error(error: Any) -> str:
    keyword = str(error.validator)
    if keyword == "required":
        match = re.search(r"'([^']+)' is a required property", error.message)
        prop = match.group(1) if match else "field"
        return f"Missing required field: {prop}."
    if keyword == "additionalProperties":
        return "Unexpected additional field is not allowed."
    if keyword == "enum":
        return "Value is not one of the allowed enum values."
    if keyword == "const":
        return "Value does not match the required constant."
    if keyword == "type":
        return "Value has an unexpected JSON type."
    if keyword in {"minLength", "maxLength"}:
        return "String length violates the schema constraint."
    if keyword in {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"}:
        return "Numeric value violates the schema range."
    if keyword in {"minItems", "maxItems"}:
        return "Array length violates the schema constraint."
    if keyword == "uniqueItems":
        return "Array items must be unique."
    if keyword == "pattern":
        return "String does not match the required pattern."
    return f"Document violates schema keyword '{keyword}'."


def _item_from_error(error: Any) -> ErrorItem:
    keyword = str(error.validator)
    field_path = json_pointer_from_path(list(error.absolute_path))
    code = _code_for_keyword(keyword)
    hint = _KEYWORD_HINTS.get(keyword, "Correct the field to satisfy the schema.")
    return ErrorItem(
        code=code,
        field_path=field_path,
        message=_message_for_error(error),
        retryable=False,
        recovery_hint=hint,
        next_step="correct_input",
        details=None,
    )


def validate_document(
    instance: Any,
    schema: str | Mapping[str, Any],
    *,
    code: str = "E_VALIDATION_FAILED",
    message: str = "Document validation failed.",
) -> ErrorEnvelope:
    """Validate a document against a bundled schema name or an inline schema.

    Returns a deterministic ``ErrorEnvelope``; ``envelope.errors`` is empty when
    the document is valid.
    """
    schema_doc: dict[str, Any]
    if isinstance(schema, str):
        schema_doc = load_bundled_schema(schema)
    elif isinstance(schema, Mapping):
        schema_doc = dict(schema)
    else:
        raise TypeError("schema must be a bundled schema name or a mapping")
    validator = Draft202012Validator(schema_doc)
    raw_errors = sorted(
        validator.iter_errors(instance),
        key=lambda err: (list(err.absolute_path), str(err.validator), err.message),
    )
    if not raw_errors:
        return ErrorEnvelope.from_items(code, "Document is valid.", [], retryable=False)
    items = [_item_from_error(error) for error in raw_errors]
    return ErrorEnvelope.from_items(
        code,
        message,
        items,
        retryable=False,
    )


def is_valid(instance: Any, schema: str | Mapping[str, Any]) -> bool:
    """Return True when the document produces zero schema errors."""
    return not validate_document(instance, schema).errors


def validation_problem_from_envelope(
    envelope: ErrorEnvelope,
    *,
    correlation_id: str | None = None,
    instance: str | None = None,
) -> ProblemDetail:
    """Create an RFC 9457 422 problem for a failed validation envelope."""
    return ProblemDetail.from_envelope(
        envelope,
        status=422,
        correlation_id=correlation_id,
        instance=instance,
        title="Request validation failed",
        recovery_hints=["Inspect errors[].field_path and correct the request."],
    )
