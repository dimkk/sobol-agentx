"""Stdlib-only redaction helpers for the Explorer transport and logs.

The core patterns live in :mod:`sobol_agentx.redact`; this module re-exports
them for Explorer callers and adds header-focused helpers that never echo
credential values.
"""

from sobol_agentx.redact import (
    REDACTED,
    contains_redacted,
    redact_text,
    redact_value,
)

SENSITIVE_HEADERS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "x-api-key",
        "x-agentx-token",
        "x-auth-token",
        "x-access-token",
        "cookie",
        "set-cookie",
    }
)

__all__ = [
    "REDACTED",
    "SENSITIVE_HEADERS",
    "contains_redacted",
    "redact_headers",
    "redact_text",
    "redact_value",
]


def redact_headers(headers, *, extra_secrets=()) -> dict[str, str]:
    """Return a redacted copy of HTTP headers safe for logs and errors."""
    result: dict[str, str] = {}
    items = headers.items() if hasattr(headers, "items") else headers
    for name, value in items:
        key = str(name)
        text = str(value)
        if key.lower() in SENSITIVE_HEADERS:
            result[key] = REDACTED
        else:
            result[key] = redact_text(text, extra_secrets)
    return result
