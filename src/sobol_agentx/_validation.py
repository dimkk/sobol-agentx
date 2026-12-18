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


def supported(rule: Any) -> bool:
    # Preflight every branch. In particular, "not" must never invert an
    # unsupported assertion into a successful validation.
    if isinstance(rule, bool):
        return True
    if not isinstance(rule, dict) or rule.keys() - KEYWORDS:
        return False
    if "$ref" in rule and not rule["$ref"].startswith("#/$defs/"):
        return False
    for key in ("properties", "$defs"):
        if not all(map(supported, rule.get(key, {}).values())):
            return False
    for key in ("allOf", "anyOf", "oneOf"):
        if not all(map(supported, rule.get(key, []))):
            return False
    return all(
        supported(rule[key])
        for key in ("not", "if", "then", "else", "items", "contains", "additionalProperties")
        if key in rule
    )


def violations(value: Any, schema: dict[str, Any]) -> Iterator[Violation]:
    def walk(
        v: Any, rule: Any, path: tuple[str | int, ...] = (), depth: int = 0
    ) -> Iterator[Violation]:
        if depth > 80 or rule is False:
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
        if isinstance(v, str) and "pattern" in rule and not re.search(rule["pattern"], v):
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
