"""AgentX JSON Schema profile validation and bundled schema loading."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any

from ._validation import Violation, violations
from .canon import canonical_json_bytes, json_pointer_from_path
from .errors import ErrorEnvelope, ErrorItem, ProblemDetail, sanitize_code
from .redact import redact_text

SCHEMA_NAMES: tuple[str, ...] = (
    "agentx-contract.v2",
    "capability-index",
    "elicitation-request",
    "error-envelope",
    "lifecycle-result",
    "telemetry-event",
    "tool-metadata",
)

CAPABILITY_INDEX_MAX_BYTES = 2048

_SCHEMA_SUFFIX = ".schema.json"
_URN_PREFIX = "urn:agentx:schema:"
_KEYWORD_CODES: dict[str, str] = {
    "unsupported_keyword": "E_VALIDATOR_UNSUPPORTED",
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
        if len(parts) >= 5 and parts[3] == "agentx-contract" and parts[4] == "2":
            raw = "agentx-contract.v2"
        elif len(parts) >= 4:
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
    """Load one of the canonical AgentX JSON Schemas by name or URN."""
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
    if keyword == "independent_verifier" and error.message:
        return str(error.message)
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


def _runtime_checks(runtime):
    summary = runtime["observed_summary"]
    total = summary["total_instances"]
    matched = summary["converged_instances"]
    if matched + summary["anomalous_instances"] != total:
        raise ValueError("Inconsistent runtime instance counts")
    if runtime["drift_status"] == "CONVERGED" and (
        matched != total or runtime["artifact_digest"] != runtime["loaded_revision_digest"]
    ):
        raise ValueError("Convergence requires matching loaded bytes and all instances")
    datetime.fromisoformat(runtime["freshness"]["observed_at"])
    for exception in runtime.get("bounded_exceptions", []):
        datetime.fromisoformat(exception["expires_at"])


def validate_runtime(runtime: Mapping[str, Any]) -> None:
    """Check a standalone observation, including cross-field invariants."""
    rule = load_bundled_schema("agentx-contract.v2")["$defs"]["runtime_conformance"]
    if next(violations(runtime, rule), None):
        raise ValueError("Invalid runtime observation")
    _runtime_checks(runtime)


def runtime_blocks_goal(runtime: Mapping[str, Any], goal_scope_id: str, *, now=None) -> bool:
    """Evaluate one observation against the exact goals it covers."""
    validate_runtime(runtime)
    if goal_scope_id not in runtime["goal_scope_ids"]:
        return False
    fresh = runtime["freshness"]
    observed = datetime.fromisoformat(fresh["observed_at"])
    age = ((now or datetime.now(UTC)) - observed).total_seconds()
    return runtime["drift_status"] != "CONVERGED" or not 0 <= age < fresh["ttl_seconds"]


def matching_observations(observations, goal_scope_id, required_components, *, now=None):
    """Return fresh process observations covering pinned component digests, or no match."""
    matched = {}
    instant = now or datetime.now(UTC)
    for runtime in observations:
        try:
            if runtime_blocks_goal(runtime, goal_scope_id, now=instant):
                return {}
        except (ValueError, TypeError, OverflowError):
            return {}
        if goal_scope_id not in runtime["goal_scope_ids"]:
            continue
        component = runtime["runtime_artifact_id"]
        if (
            runtime["attestation_mode"] != "in_memory_digest"
            or component in matched
            or runtime["artifact_digest"] == "UNKNOWN"
            or runtime["config_digest"] == "UNKNOWN"
        ):
            return {}
        matched[component] = runtime
    for component, digest in required_components.items():
        if component not in matched or matched[component]["artifact_digest"] != digest:
            return {}
    return matched


def _normalize_actor_id(value: Any) -> str | None:
    if isinstance(value, str):
        return value.strip().casefold()
    return None


def _independent_acceptance_violations(acceptance: Mapping[str, Any]) -> list[Violation]:
    issues: list[Violation] = []
    performer = _normalize_actor_id(acceptance.get("performer_id"))
    verifier = _normalize_actor_id(acceptance.get("verifier_id"))
    if verifier is not None and performer is not None and verifier == performer:
        issues.append(
            Violation(
                "independent_verifier",
                ("independent_acceptance", "verifier_id"),
                "verifier_id must differ from performer_id.",
            )
        )
    ta_verifier = _normalize_actor_id(acceptance.get("ta_verifier_id"))
    ba_verifier = _normalize_actor_id(acceptance.get("ba_verifier_id"))
    if ta_verifier is not None and performer is not None and ta_verifier == performer:
        issues.append(
            Violation(
                "independent_verifier",
                ("independent_acceptance", "ta_verifier_id"),
                "ta_verifier_id must differ from performer_id.",
            )
        )
    if ba_verifier is not None and performer is not None and ba_verifier == performer:
        issues.append(
            Violation(
                "independent_verifier",
                ("independent_acceptance", "ba_verifier_id"),
                "ba_verifier_id must differ from performer_id.",
            )
        )
    if ta_verifier is not None and ba_verifier is not None and ta_verifier == ba_verifier:
        issues.append(
            Violation(
                "independent_verifier",
                ("independent_acceptance", "ba_verifier_id"),
                "ta_verifier_id must differ from ba_verifier_id.",
            )
        )
    return issues


def _semantic_errors(document, schema_id):
    if schema_id == "urn:agentx:schema:agentx-contract:2":
        verification = document["verification"]
        runtime = verification.get("runtime_conformance")
        if runtime is not None:
            try:
                _runtime_checks(runtime)
            except ValueError:
                yield Violation("runtime_conformance", ("verification", "runtime_conformance"))
        fresh = verification.get("freshness")
        if fresh is not None:
            try:
                datetime.fromisoformat(fresh["observed_at"])
            except ValueError:
                yield Violation("timestamp", ("verification", "freshness", "observed_at"))
    elif schema_id == "urn:agentx:schema:capability-index:1":
        if fresh := document.get("verification", {}).get("freshness"):
            try:
                datetime.fromisoformat(fresh["observed_at"])
            except ValueError:
                yield Violation("timestamp", ("verification", "freshness", "observed_at"))
    elif schema_id == "urn:agentx:schema:telemetry-event:2":
        acceptance = document.get("independent_acceptance")
        if acceptance:
            yield from _independent_acceptance_violations(acceptance)
        goal = document.get("goal_summary", "")
        if redact_text(goal) != goal:
            yield Violation("private_data", ("goal_summary",))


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
    raw_errors = sorted(
        violations(instance, schema_doc),
        key=lambda err: (list(err.absolute_path), str(err.validator), err.message),
    )
    items = [_item_from_error(error) for error in raw_errors]
    if not items:
        items.extend(_item_from_error(e) for e in _semantic_errors(instance, schema_doc.get("$id")))
    # JSON Schema cannot compare the values of sibling properties.
    if (
        not items
        and schema_doc.get("$id") == "urn:agentx:schema:agentx-contract:2"
        and isinstance(instance, Mapping)
        and isinstance(instance.get("feedback"), Mapping)
    ):
        try:
            feedback_tool_name(instance["feedback"])
        except ValueError:
            items.append(
                ErrorItem(
                    code="E_FIELD_INVALID",
                    field_path="/feedback/action",
                    message="Feedback action must match tool_name.",
                    retryable=False,
                    recovery_hint="Remove action or set it to tool_name.",
                    next_step="correct_input",
                )
            )
    if not items:
        return ErrorEnvelope.from_items(code, "Document is valid.", [], retryable=False)
    return ErrorEnvelope.from_items(
        code,
        message,
        items,
        retryable=False,
    )


def is_valid(instance: Any, schema: str | Mapping[str, Any]) -> bool:
    """Return True when the document produces zero schema errors."""
    return not validate_document(instance, schema).errors


def validate_capability_index_bytes(
    document: Mapping[str, Any],
    *,
    max_bytes: int = CAPABILITY_INDEX_MAX_BYTES,
) -> bytes:
    """Validate a capability index and enforce its canonical compact LF UTF-8 byte budget."""
    envelope = validate_document(document, "capability-index")
    if envelope.errors:
        details = "; ".join(f"{item.field_path or '/'}: {item.message}" for item in envelope.errors)
        raise ValueError(f"Invalid capability index: {details}")
    encoded = canonical_json_bytes(document)
    if b"\r" in encoded:
        raise ValueError("Capability index encoding must use LF newlines only (no CR/CRLF)")
    if len(encoded) > max_bytes:
        raise ValueError(
            f"Capability index canonical UTF-8 size {len(encoded)} exceeds limit {max_bytes} bytes"
        )
    return encoded


def capability_is_read_only(capability: Mapping[str, Any]) -> bool:
    """Resolve canonical read-only semantics without allowing contradictory flags."""
    has_mut = "mutability" in capability and capability["mutability"] is not None
    has_ro = "read_only" in capability and capability["read_only"] is not None
    if has_mut and has_ro:
        mut = capability["mutability"]
        ro = capability["read_only"]
        if mut not in ("read_only", "mutating") or type(ro) is not bool:
            raise ValueError("Invalid mutability or read_only field")
        if (mut == "read_only") != ro:
            raise ValueError(
                f"Contradictory capability flags: mutability={mut!r} vs read_only={ro!r}"
            )
        return ro
    if has_mut:
        mut = capability["mutability"]
        if mut not in ("read_only", "mutating"):
            raise ValueError(f"Invalid mutability value: {mut!r}")
        return mut == "read_only"
    if has_ro:
        ro = capability["read_only"]
        if type(ro) is not bool:
            raise ValueError(f"Invalid read_only value: {ro!r}")
        return ro
    return False


def feedback_tool_name(feedback: Mapping[str, Any], default: str | None = None) -> str | None:
    """Resolve canonical feedback tool_name without allowing contradictory action alias."""
    has_tool = "tool_name" in feedback and feedback["tool_name"] is not None
    has_action = "action" in feedback and feedback["action"] is not None
    if has_tool and has_action:
        tool = feedback["tool_name"]
        action = feedback["action"]
        if not isinstance(tool, str) or not isinstance(action, str) or tool != action:
            raise ValueError(
                f"Contradictory feedback tool fields: tool_name={tool!r} vs action={action!r}"
            )
        return tool
    if has_tool:
        tool = feedback["tool_name"]
        if not isinstance(tool, str) or not tool:
            raise ValueError(f"Invalid feedback tool_name: {tool!r}")
        return tool
    if has_action:
        action = feedback["action"]
        if not isinstance(action, str) or not action:
            raise ValueError(f"Invalid feedback action: {action!r}")
        return action
    return default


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
