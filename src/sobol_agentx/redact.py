"""Pre-write redaction of secrets and personal data.

The module never transmits, logs, or evaluates redacted content. It is a pure
text/value transform used before feedback events are persisted.
"""

from __future__ import annotations

import base64
import json
import re
from typing import Any

REDACTED = "[REDACTED]"

_PK_MARK = "PRIV" + "ATE KEY"
_PEM_BEGIN_RE = re.compile(r"-----BEGIN [A-Z0-9 -]{0,40}" + _PK_MARK + r"-----")
_PEM_END_RE = re.compile(r"-----END [A-Z0-9 -]{0,40}" + _PK_MARK + r"-----")
_BEARER_RE = re.compile(r"(?i)\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=:-]{8,}")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\b")
_SK_RE = re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{8,}")
_GH_RE = re.compile(r"\bgh[pousr]_[A-Za-z0-9]{8,}")
_GH_PAT_RE = re.compile(r"\bgithub[_]pat_[A-Za-z0-9_]{8,}")
_AWS_RE = re.compile(r"\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}\b")
_CANARY_RE = re.compile(r"(?i)\b[A-Za-z0-9]*canary[-_][A-Za-z0-9._-]{4,}\b")
_DQ_STR = r"\"[^\"\\\r\n]*(?:\\[^\r\n]?+[^\"\\\r\n]*)*(?:\"|$)"
_SQ_STR = r"'[^'\\\r\n]*(?:\\[^\r\n]?+[^'\\\r\n]*)*(?:'|$)"
_SECRET_KEY_NAMES = (
    r"(?:password|passwd|secret|client_secret|api[_-]?key|x[_-]?api[_-]?key"
    r"|access[_-]?token|refresh[_-]?token|token|authorization|proxy[_-]?authorization"
    r"|x[_-]?agentx[_-]?token|x[_-]?auth[_-]?token|x[_-]?access[_-]?token|cookie)"
)
_KEY_VALUE_SECRET_RE = re.compile(
    r"(?i)(?:\b(?:set-)?cookie\s*[:=]\s*[^\r\n\"'}\]]+"
    r"|[\"']\b" + _SECRET_KEY_NAMES + r"\b[\"']\s*[:=]\s*"
    r"(?:" + _DQ_STR + r"|" + _SQ_STR + r"|[^\s\"',}\]]+)"
    r"|\b" + _SECRET_KEY_NAMES + r"\s*[:=]\s*"
    r"(?:" + _DQ_STR + r"|" + _SQ_STR + r"|[^\s\"',}\]]+))"
)
_WIN_QUOTED_PATH_RE = re.compile(
    r"(?i)(?:\"(?:[A-Za-z]:\\{1,2}|\\{2,4}[A-Za-z0-9._-]+\\{1,2})"
    r"[^\"\\\r\n]*(?:\\[^\r\n]?+[^\"\\\r\n]*)*(?:\"|$)"
    r"|'(?:[A-Za-z]:\\{1,2}|\\{2,4}[A-Za-z0-9._-]+\\{1,2})"
    r"[^'\\\r\n]*(?:\\[^\r\n]?+[^'\\\r\n]*)*(?:'|$))"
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

_SECRET_PATTERNS = (
    re.compile(
        r"\b(?:AIza[A-Za-z0-9_-]{20,}|xox[a-z]-[A-Za-z0-9-]{8,}|rk_live_[A-Za-z0-9]{10,})"
    ),
    re.compile(r"(?i)\bhttps?://[^/\s@]+@"),
    _BEARER_RE,
    _JWT_RE,
    _SK_RE,
    _GH_RE,
    _GH_PAT_RE,
    _AWS_RE,
    _CANARY_RE,
    _KEY_VALUE_SECRET_RE,
)
_PATTERNS = (
    *_SECRET_PATTERNS,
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


_OPAQUE = {
    "encrypted_content",
    "thought_signature",
    "redacted_thinking",
    "reasoning_content",
    "signature",
}
_OPAQUE_FIELD = re.compile(r"(?i)\b(?:" + "|".join(sorted(_OPAQUE)) + r""")["']?\s*[:=]""")
_ENCODED = re.compile(r"[A-Za-z0-9_+/-]{12,}={0,2}")


def _has_secret(text: str) -> bool:
    return bool(_OPAQUE_FIELD.search(text)) or any(p.search(text) for p in _SECRET_PATTERNS)


def _percent_encode(value: str) -> str:
    """RFC 3986 percent-encoding without importing network-capable modules."""
    safe = set(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
    )
    return "".join(
        chr(byte) if chr(byte) in safe else f"%{byte:02X}"
        for byte in value.encode("utf-8")
    )


def _secret_forms(extra_secrets) -> tuple[str, ...]:
    """Build raw/JSON/URL-encoded forms for caller-supplied canary secrets."""
    if extra_secrets is None:
        return ()
    if isinstance(extra_secrets, str):
        extra_secrets = (extra_secrets,)
    forms: set[str] = set()
    for secret in extra_secrets:
        if not isinstance(secret, str) or not secret:
            continue
        forms.add(secret)
        forms.add(json.dumps(secret, ensure_ascii=False)[1:-1])
        encoded = _percent_encode(secret)
        if encoded:
            forms.add(encoded)
    return tuple(sorted(forms, key=len, reverse=True))


def _replace_forms(text: str, forms: tuple[str, ...]) -> str:
    for form in forms:
        if form in text:
            text = text.replace(form, REDACTED)
    return text


def _redact_encoded(match: re.Match[str], forms: tuple[str, ...] = ()) -> str:
    raw = match.group()
    try:
        decoded = base64.b64decode(raw + "===", altchars=b"-_").decode("utf-8")
    except ValueError:
        return raw
    if _has_secret(decoded) or any(form in decoded for form in forms):
        return REDACTED
    return raw


def redact_text(text: str, extra_secrets=()) -> str:
    """Replace secrets and personal identifiers in text with ``[REDACTED]``.

    ``extra_secrets`` lets callers register out-of-band canary tokens that do
    not follow a well-known vendor prefix; each is removed in raw, JSON-escaped
    and URL-encoded form.
    """
    if not isinstance(text, str) or not text:
        return text
    forms = _secret_forms(extra_secrets)
    # Opaque assignments can contain nested values. Drop the whole excerpt.
    if _OPAQUE_FIELD.search(text):
        return REDACTED
    # Preserve the original spelling of benign URLs and digests.
    if "%" in text:
        decoded = re.sub(r"%([0-9a-fA-F]{2})", lambda m: chr(int(m[1], 16)), text)
        if decoded != text and (
            _has_secret(decoded)
            or any(form in decoded for form in forms)
            or _ENCODED.sub(lambda m: _redact_encoded(m, forms), decoded) != decoded
        ):
            return REDACTED
    result = _ENCODED.sub(lambda m: _redact_encoded(m, forms), _redact_pem_blocks(text))
    result = _replace_forms(result, forms)
    for pattern in _PATTERNS:
        result = pattern.sub(REDACTED, result)
    if "@" in result:
        result = _EMAIL_RE.sub(REDACTED, result)
    return result


def redact_value(value: Any, extra_secrets=()) -> Any:
    """Recursively redact string values in JSON-compatible containers."""
    if isinstance(value, str):
        return redact_text(value, extra_secrets)
    if isinstance(value, dict):
        return {
            redact_text(str(key), extra_secrets): redact_value(item, extra_secrets)
            for key, item in value.items()
            if str(key).lower() not in _OPAQUE
        }
    if isinstance(value, list):
        return [redact_value(item, extra_secrets) for item in value]
    if isinstance(value, tuple):
        return [redact_value(item, extra_secrets) for item in value]
    return value


def contains_redacted(text: str, extra_secrets=()) -> bool:
    """Return True when at least one redaction pattern matched the input text."""
    return redact_text(text, extra_secrets) != text
