"""Canonical JSON helpers and RFC 6901 JSON Pointer construction."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from typing import Any


def json_pointer(*tokens: str | int) -> str:
    """Build an RFC 6901 JSON Pointer from path tokens."""
    if not tokens:
        return ""
    parts: list[str] = []
    for token in tokens:
        escaped = str(token).replace("~", "~0").replace("/", "~1")
        parts.append(escaped)
    return "/" + "/".join(parts)


def json_pointer_from_path(path: Sequence[str | int]) -> str:
    """Build an RFC 6901 JSON Pointer from a jsonschema error path."""
    return json_pointer(*path)


def canonical_json(value: Any) -> str:
    """Serialize a JSON-compatible value deterministically (sorted keys, compact)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_json_bytes(value: Any) -> bytes:
    """UTF-8 bytes of the canonical JSON representation."""
    return canonical_json(value).encode("utf-8")


def canonical_json_sha256(value: Any) -> str:
    """Lowercase hex SHA-256 of the canonical JSON representation."""
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def sha256_text(text: str) -> str:
    """Lowercase hex SHA-256 of UTF-8 text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
