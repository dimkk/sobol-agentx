"""Small, closed JSON Schema profile for the bundled and MCP contracts.

Reject unknown assertions instead of silently accepting unvalidated input.
The dev suite independently checks the schemas with Draft202012Validator.
"""

from __future__ import annotations

import math
import operator
import re
from collections.abc import Iterator
from typing import Any, NamedTuple


class Violation(NamedTuple):
    validator: str
    absolute_path: tuple[str | int, ...]
    message: str = ""


KEYWORDS = frozenset(
    """
$schema $id $ref $defs $comment title description default examples deprecated readOnly writeOnly
type enum const properties required additionalProperties minProperties maxProperties
items minItems maxItems uniqueItems contains minimum maximum exclusiveMinimum exclusiveMaximum
minLength maxLength pattern if then else allOf anyOf oneOf not
""".split()
)


def equal(a: Any, b: Any) -> bool:
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(equal(x, y) for x, y in zip(a, b, strict=True))
    return isinstance(a, bool) == isinstance(b, bool) and a == b


# Closed profile: flat atoms with at most two bounded repetitions, or
# one unbounded repetition. Grouped expressions are excluded except for
# two bundled assertions, rewritten without ambiguous repetition.
_POINTER = "^(/(?:[^~]|~[01])*)*$"
_STATUS = "^([a-z][a-z0-9_-]{0,31}|not_supported)$"


def _ecma_end_anchor(pattern: str) -> str:
    """Translate a trailing unescaped ``$`` to Python's strict end-of-string anchor.

    ECMA-262 ``$`` only matches at the end of the input, while Python's ``$``
    also matches immediately before a trailing newline. Use ``\\Z`` so
    Python validation rejects values such as ``"SP-01\\n"``.
    """
    if not pattern.endswith("$"):
        return pattern
    backslashes = len(pattern[:-1]) - len(pattern[:-1].rstrip("\\"))
    if backslashes % 2 == 0:
        return pattern[:-1] + r"\Z"
    return pattern


def safe_pattern(pattern: Any) -> str | None:
    if not isinstance(pattern, str) or len(pattern) > 256:
        return None
    if pattern == _POINTER:
        return _ecma_end_anchor(r"^(?:/(?:[^~]|~[01])*)?$")
    if pattern == _STATUS:
        return _ecma_end_anchor("^[a-z][a-z0-9_-]{0,31}$")
    if any(c in pattern for c in "()|") or re.search(r"\\[0-9]", pattern):
        return None
    counts = re.findall(r"\{(\d{1,4})(?:,(\d{1,4}))?\}", pattern)
    if pattern.count("{") != len(counts) or any(int(n) > 256 for pair in counts for n in pair if n):
        return None
    repeats = sum(pattern.count(c) for c in "*+?")
    if (repeats and repeats + len(counts) > 1) or len(counts) > 2:
        return None
    # Avoid a quadratic search for a start position before variable repetitions.
    if (repeats or len(counts) > 1) and not pattern.startswith("^"):
        return None
    try:
        re.compile(pattern)
    except re.error:
        return None
    return _ecma_end_anchor(pattern)


def supported(rule: Any, depth: int = 0) -> bool:
    if depth > 20:
        return False
    # Preflight every branch. In particular, "not" must never invert an
    # unsupported assertion into a successful validation.
    if isinstance(rule, bool):
        return True
    if not isinstance(rule, dict) or rule.keys() - KEYWORDS:
        return False
    if "pattern" in rule and safe_pattern(rule["pattern"]) is None:
        return False
    if "$ref" in rule and (
        not isinstance(rule["$ref"], str) or not rule["$ref"].startswith("#/$defs/")
    ):
        return False
    for key in ("properties", "$defs"):
        if not isinstance(rule.get(key, {}), dict) or not all(
            supported(sub, depth + 1) for sub in rule.get(key, {}).values()
        ):
            return False
    for key in ("allOf", "anyOf", "oneOf"):
        if not isinstance(rule.get(key, []), list) or not all(
            supported(sub, depth + 1) for sub in rule.get(key, [])
        ):
            return False
    return all(
        supported(rule[key], depth + 1)
        for key in ("not", "if", "then", "else", "items", "contains", "additionalProperties")
        if key in rule
    )


def violations(value: Any, schema: dict[str, Any]) -> Iterator[Violation]:
    def walk(
        v: Any, rule: Any, path: tuple[str | int, ...] = (), depth: int = 0
    ) -> Iterator[Violation]:
        if depth > 20 or rule is False:
            yield Violation("invalid", path)
            return
        if rule is True:
            return
        if rule.keys() - KEYWORDS:
            yield Violation("unsupported_keyword", path)
            return

        def valid(sub: Any, item: Any = v) -> bool:
            return next(walk(item, sub, path, depth + 1), None) is None

        if "$ref" in rule:
            ref = rule["$ref"]
            if not ref.startswith("#/$defs/") or ref[8:] not in schema.get("$defs", {}):
                yield Violation("reference", path)
                return
            yield from walk(v, schema["$defs"][ref[8:]], path, depth + 1)
        number = type(v) in (float, int)
        types = {
            "number": number,
            "integer": number and (type(v) is int or v.is_integer()),
            "boolean": isinstance(v, bool),
            "object": isinstance(v, dict),
            "array": isinstance(v, list),
            "string": isinstance(v, str),
            "null": v is None,
        }
        allowed = rule.get("type")
        if (type(v) is float and not math.isfinite(v)) or (
            allowed
            and not any(types.get(t) for t in (allowed if isinstance(allowed, list) else [allowed]))
        ):
            yield Violation("type", path)
            return
        if "enum" in rule and not any(equal(v, x) for x in rule["enum"]):
            yield Violation("enum", path)
        if "const" in rule and not equal(v, rule["const"]):
            yield Violation("const", path)
        if number:
            for key, check in (
                ("minimum", operator.lt),
                ("maximum", operator.gt),
                ("exclusiveMinimum", operator.le),
                ("exclusiveMaximum", operator.ge),
            ):
                if key in rule and check(v, rule[key]) is True:
                    yield Violation(key, path)
        if isinstance(v, (str, list, dict)):
            unit = {str: "Length", list: "Items", dict: "Properties"}[type(v)]
            if len(v) < rule.get("min" + unit, 0):
                yield Violation("min" + unit, path)
            if len(v) > rule.get("max" + unit, math.inf):
                yield Violation("max" + unit, path)
        if isinstance(v, str) and "pattern" in rule:
            pattern = safe_pattern(rule["pattern"])
            if pattern is None or len(v) > 4096 or not re.search(pattern, v):
                yield Violation("pattern", path)
        if isinstance(v, dict):
            props = rule.get("properties", {})
            for k in rule.get("required", []):
                if k not in v:
                    yield Violation("required", path, f"'{k}' is a required property")
            for k, x in v.items():
                if k not in props and rule.get("additionalProperties") is False:
                    yield Violation("additionalProperties", path)
                else:
                    yield from walk(
                        x,
                        props.get(k, rule.get("additionalProperties", True)),
                        (*path, k),
                        depth + 1,
                    )
        if isinstance(v, list):
            for i, x in enumerate(v):
                yield from walk(x, rule.get("items", True), (*path, i), depth + 1)
            if rule.get("uniqueItems") and any(equal(x, y) for i, x in enumerate(v) for y in v[:i]):
                yield Violation("uniqueItems", path)
            if "contains" in rule and not any(valid(rule["contains"], x) for x in v):
                yield Violation("contains", path)
        if "if" in rule:
            yield from walk(
                v, rule.get("then" if valid(rule["if"]) else "else", True), path, depth + 1
            )
        for sub in rule.get("allOf", []):
            yield from walk(v, sub, path, depth + 1)
        if "anyOf" in rule and not any(map(valid, rule["anyOf"])):
            yield Violation("anyOf", path)
        if "oneOf" in rule and sum(map(valid, rule["oneOf"])) != 1:
            yield Violation("oneOf", path)
        if "not" in rule and valid(rule["not"]):
            yield Violation("not", path)

    if not supported(schema):
        yield Violation("unsupported_keyword", ())
        return
    yield from walk(value, schema)
