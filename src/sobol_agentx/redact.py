"""Pre-write redaction of secrets and personal data.

The module never transmits, logs, or evaluates redacted content. It is a pure
text/value transform used before feedback events are persisted.
"""

from __future__ import annotations

import re
from typing import Any

REDACTED = "[REDACTED]"

_PK_MARK = "PRIV" + "ATE KEY"
_PEM_BEGIN_RE = re.compile(r"-----BEGIN [A-Z0-9 -]{0,40}" + _PK_MARK + r"-----")
_PEM_END_RE = re.compile(r"-----END [A-Z0-9 -]{0,40}" + _PK_MARK + r"-----")
_BEARER_RE = re.compile(r"(?i)\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{8,}")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\b")
_SK_RE = re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{8,}")
_GH_RE = re.compile(r"\bgh[pousr]_[A-Za-z0-9]{8,}")
_GH_PAT_RE = re.compile(r"\bgithub[_]pat_[A-Za-z0-9_]{8,}")
_AWS_RE = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_DQ_STR = r"\"[^\"\\\r\n]*(?:\\[^\r\n]?[^\"\\\r\n]*)*(?:\"|$)"
_SQ_STR = r"'[^'\\\r\n]*(?:\\[^\r\n]?[^'\\\r\n]*)*(?:'|$)"
_KEY_VALUE_SECRET_RE = re.compile(
    r"(?i)(?:[\"']\b(?:password|passwd|secret|client_secret|api[_-]?key"
    r"|access[_-]?token|refresh[_-]?token|(?:set-)?cookie)\b[\"']\s*[:=]\s*"
    r"(?:" + _DQ_STR + r"|" + _SQ_STR + r"|[^\s\"',}\]]+)"
    r"|\b(?:password|passwd|secret|client_secret|api[_-]?key"
    r"|access[_-]?token|refresh[_-]?token)\s*[:=]\s*"
    r"(?:" + _DQ_STR + r"|" + _SQ_STR + r"|[^\s\"',}\]]+)"
    r"|\b(?:set-)?cookie\s*[:=]\s*[^\r\n\"'}\]]+)"
)
_WIN_QUOTED_PATH_RE = re.compile(
    r"(?i)(?:\"(?:[A-Za-z]:\\{1,2}|\\{2,4}[A-Za-z0-9._-]+\\{1,2})"
    r"[^\"\\\r\n]*(?:\\[^\r\n]?[^\"\\\r\n]*)*(?:\"|$)"
    r"|'(?:[A-Za-z]:\\{1,2}|\\{2,4}[A-Za-z0-9._-]+\\{1,2})"
    r"[^'\\\r\n]*(?:\\[^\r\n]?[^'\\\r\n]*)*(?:'|$))"
)
_WIN_USER_PATH_RE = re.compile(
    r"(?i)(?:\b[A-Za-z]:\\{1,2}[^\s\"'<>|,}\]]+|\\{2,4}[A-Za-z0-9._-]+\\{1,2}[^\s\"'<>|,}\]]+)"
)
_POSIX_USER_PATH_RE = re.compile(
    r"(?<![:/\w])/(?:[Uu]sers|home|root)/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*"
)
_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}" + "@" + r"[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,24}"
)

_PATTERNS: tuple[re.Pattern[str], ...] = (
    _BEARER_RE,
    _JWT_RE,
    _SK_RE,
    _GH_RE,
    _GH_PAT_RE,
    _AWS_RE,
    _KEY_VALUE_SECRET_RE,
    _WIN_QUOTED_PATH_RE,
    _WIN_USER_PATH_RE,
    _POSIX_USER_PATH_RE,
)


def _redact_pem_blocks(text: str) -> str:
    """Redact PEM private-key blocks (including truncated blocks) in O(N) time."""
    if _PK_MARK not in text:
        return text
    out: list[str] = []
    pos = 0
    length = len(text)
    while pos < length:
        begin = _PEM_BEGIN_RE.search(text, pos)
        if begin is None:
            out.append(text[pos:])
            break
        out.append(text[pos : begin.start()])
        out.append(REDACTED)
        end = _PEM_END_RE.search(text, begin.end())
        if end is None:
            # Fail closed on truncated PEM blocks whose closing marker was cut off.
            break
        pos = end.end()
    return "".join(out)


def redact_text(text: str) -> str:
    """Replace secrets and personal identifiers in text with ``[REDACTED]``."""
    if not isinstance(text, str) or not text:
        return text
    result = _redact_pem_blocks(text)
    for pattern in _PATTERNS:
        result = pattern.sub(REDACTED, result)
    if "@" in result:
        result = _EMAIL_RE.sub(REDACTED, result)
    return result


def redact_value(value: Any) -> Any:
    """Recursively redact string values in JSON-compatible containers."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {key: redact_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, tuple):
        return [redact_value(item) for item in value]
    return value


def contains_redacted(text: str) -> bool:
    """Return True when at least one redaction pattern matched the input text."""
    if _PK_MARK in text and _PEM_BEGIN_RE.search(text) is not None:
        return True
    if any(pattern.search(text) for pattern in _PATTERNS):
        return True
    return "@" in text and _EMAIL_RE.search(text) is not None
