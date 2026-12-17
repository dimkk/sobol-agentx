"""RFC 9457 Problem Details and schema-aligned AgentX error envelopes."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from .canon import json_pointer
from .redact import redact_text

NextStep = Literal["retry", "correct_input", "request_clarification", "escalate", "none"]
NEXT_STEPS: frozenset[str] = frozenset(
    {"retry", "correct_input", "request_clarification", "escalate", "none"}
)
PATCH_OPS: frozenset[str] = frozenset({"add", "remove", "replace", "move", "copy", "test"})

MAX_ERROR_ITEMS = 20
_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
_POINTER_RE = re.compile(r"^(/(?:[^~]|~[01])*)*$")
_DOCS_REF_RE = re.compile(r"^urn:agentx:docs:[A-Za-z0-9._/#-]{1,160}$")
_UNSET: Any = object()


def sanitize_code(code: str, fallback: str = "E_UNKNOWN") -> str:
    """Normalize a stable error code to ``^[A-Z][A-Z0-9_]{1,63}$``."""
    cleaned = re.sub(r"[^A-Z0-9_]+", "_", str(code or "").upper()).strip("_")
    if not cleaned or not cleaned[0].isalpha() or len(cleaned) < 2:
        cleaned = fallback
    if len(cleaned) > 64:
        cleaned = cleaned[:64].rstrip("_")
    if not _CODE_RE.match(cleaned):
        cleaned = fallback
    return cleaned


def sanitize_message(text: str, limit: int = 160, fallback: str = "Request failed.") -> str:
    """Redact and bound a human-readable message."""
    cleaned = redact_text(str(text or "")).strip()
    if not cleaned:
        cleaned = fallback
    if len(cleaned) > limit:
        cleaned = cleaned[:limit].rstrip()
    if not cleaned:
        cleaned = fallback
    return cleaned


def normalize_pointer(value: str) -> str:
    """Return a valid RFC 6901 JSON Pointer."""
    text = str(value or "")
    if _POINTER_RE.match(text):
        return text
    tokens = [token for token in text.split("/") if token != ""]
    return json_pointer(*tokens)


def _normalize_docs_ref(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if _DOCS_REF_RE.match(text) else None


@dataclass(slots=True)
class PatchOp:
    """RFC 6902 style patch operation attached to an error item."""

    op: Literal["add", "remove", "replace", "move", "copy", "test"]
    path: str
    from_: str | None = None
    value: Any = _UNSET

    def __post_init__(self) -> None:
        if self.op not in PATCH_OPS:
            raise ValueError(f"Unsupported patch op: {self.op!r}")
        self.path = normalize_pointer(self.path)
        if self.from_ is not None:
            self.from_ = normalize_pointer(self.from_)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"op": self.op, "path": self.path}
        if self.from_ is not None:
            data["from"] = self.from_
        if self.value is not _UNSET:
            data["value"] = self.value
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PatchOp:
        return cls(
            op=data["op"],
            path=data["path"],
            from_=data.get("from"),
            value=data["value"] if "value" in data else _UNSET,
        )


@dataclass(slots=True)
class ErrorDetails:
    """Bounded structured details for an error item."""

    kind: str | None = None
    refs: list[str] | None = None

    def __post_init__(self) -> None:
        if self.kind is not None:
            self.kind = redact_text(str(self.kind))[:64]
        if self.refs is not None:
            cleaned: list[str] = []
            for ref in self.refs:
                text = redact_text(str(ref))[:128]
                if text and text not in cleaned:
                    cleaned.append(text)
            self.refs = cleaned[:8] if cleaned else None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if self.kind is not None:
            data["kind"] = self.kind
        if self.refs is not None:
            data["refs"] = list(self.refs)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ErrorDetails:
        return cls(kind=data.get("kind"), refs=list(data.get("refs") or []) or None)


@dataclass(slots=True)
class ErrorItem:
    """A single bounded, deterministic validation or runtime error."""

    code: str
    field_path: str
    message: str
    retryable: bool
    recovery_hint: str | None = None
    next_step: NextStep | None = None
    suggested_patch: list[PatchOp] | None = None
    docs_ref: str | None = None
    details: ErrorDetails | None = None

    def __post_init__(self) -> None:
        self.code = sanitize_code(self.code, fallback="E_FIELD_INVALID")
        self.field_path = normalize_pointer(self.field_path)
        self.message = sanitize_message(self.message, limit=160, fallback="Invalid field.")
        self.retryable = bool(self.retryable)
        if self.recovery_hint is not None:
            self.recovery_hint = sanitize_message(
                self.recovery_hint, limit=200, fallback="Correct the input and retry."
            )
        if self.next_step is not None and self.next_step not in NEXT_STEPS:
            self.next_step = None
        if self.suggested_patch is not None:
            converted = [
                item if isinstance(item, PatchOp) else PatchOp.from_dict(item)
                for item in self.suggested_patch
            ]
            self.suggested_patch = converted[:8] if converted else None
        self.docs_ref = _normalize_docs_ref(self.docs_ref)
        if self.details is not None and not isinstance(self.details, ErrorDetails):
            self.details = ErrorDetails.from_dict(dict(self.details))

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "code": self.code,
            "field_path": self.field_path,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.recovery_hint is not None:
            data["recovery_hint"] = self.recovery_hint
        if self.next_step is not None:
            data["next_step"] = self.next_step
        if self.suggested_patch is not None:
            data["suggested_patch"] = [patch.to_dict() for patch in self.suggested_patch]
        if self.docs_ref is not None:
            data["docs_ref"] = self.docs_ref
        if self.details is not None:
            data["details"] = self.details.to_dict()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ErrorItem:
        return cls(
            code=data["code"],
            field_path=data["field_path"],
            message=data["message"],
            retryable=bool(data["retryable"]),
            recovery_hint=data.get("recovery_hint"),
            next_step=data.get("next_step"),
            suggested_patch=(
                [PatchOp.from_dict(item) for item in data["suggested_patch"]]
                if data.get("suggested_patch") is not None
                else None
            ),
            docs_ref=data.get("docs_ref"),
            details=(
                ErrorDetails.from_dict(data["details"]) if data.get("details") is not None else None
            ),
        )


@dataclass(slots=True)
class ErrorEnvelope:
    """Schema-aligned error envelope matching ``error-envelope.schema.json``."""

    code: str
    message: str
    retryable: bool
    errors: list[ErrorItem] = field(default_factory=list)
    truncated: bool = False
    total: int = 0
    docs_ref: str | None = None
    version: int = 1

    def __post_init__(self) -> None:
        self.version = 1
        self.code = sanitize_code(self.code, fallback="E_ERROR")
        self.message = sanitize_message(self.message, limit=160, fallback="Request failed.")
        self.retryable = bool(self.retryable)
        self.errors = [
            item if isinstance(item, ErrorItem) else ErrorItem.from_dict(dict(item))
            for item in self.errors
        ]
        if len(self.errors) > MAX_ERROR_ITEMS:
            self.errors = self.errors[:MAX_ERROR_ITEMS]
        self.total = max(int(self.total), len(self.errors))
        self.docs_ref = _normalize_docs_ref(self.docs_ref)

    @classmethod
    def from_items(
        cls,
        code: str,
        message: str,
        items: list[ErrorItem],
        *,
        retryable: bool = False,
        docs_ref: str | None = None,
    ) -> ErrorEnvelope:
        ordered = sorted(items, key=lambda item: (item.field_path, item.code, item.message))
        total = len(ordered)
        truncated = total > MAX_ERROR_ITEMS
        return cls(
            code=code,
            message=message,
            retryable=retryable,
            errors=ordered[:MAX_ERROR_ITEMS],
            truncated=truncated,
            total=total,
            docs_ref=docs_ref,
        )

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "version": self.version,
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
            "errors": [item.to_dict() for item in self.errors],
            "truncated": self.truncated,
            "total": self.total,
        }
        if self.docs_ref is not None:
            data["docs_ref"] = self.docs_ref
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ErrorEnvelope:
        return cls(
            code=data["code"],
            message=data["message"],
            retryable=bool(data["retryable"]),
            errors=[ErrorItem.from_dict(item) for item in data.get("errors", [])],
            truncated=bool(data.get("truncated", False)),
            total=int(data.get("total", 0)),
            docs_ref=data.get("docs_ref"),
        )


@dataclass(slots=True)
class ProblemDetail:
    """RFC 9457 Problem Details document with AgentX extension members."""

    title: str
    status: int
    detail: str | None = None
    type: str = "about:blank"
    instance: str | None = None
    code: str | None = None
    retryable: bool = False
    recovery_hints: list[str] = field(default_factory=list)
    correlation_id: str | None = None
    errors: list[dict[str, Any]] = field(default_factory=list)
    truncated: bool = False
    total: int = 0
    docs_ref: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "type": self.type or "about:blank",
            "title": sanitize_message(self.title, limit=120, fallback="Request failed"),
            "status": int(self.status),
        }
        if self.detail:
            data["detail"] = sanitize_message(self.detail, limit=500, fallback="Request failed.")
        if self.instance:
            data["instance"] = str(self.instance)
        if self.code:
            data["code"] = sanitize_code(self.code, fallback="E_ERROR")
        data["retryable"] = bool(self.retryable)
        if self.recovery_hints:
            data["recovery_hints"] = [redact_text(str(hint))[:200] for hint in self.recovery_hints][:8]
        if self.correlation_id:
            data["correlation_id"] = str(self.correlation_id)[:128]
        if self.errors:
            data["errors"] = list(self.errors)
        data["truncated"] = bool(self.truncated)
        data["total"] = int(self.total)
        if self.docs_ref:
            data["docs_ref"] = self.docs_ref
        return data

    @classmethod
    def from_envelope(
        cls,
        envelope: ErrorEnvelope,
        *,
        status: int = 400,
        instance: str | None = None,
        correlation_id: str | None = None,
        type_: str | None = None,
        title: str | None = None,
        recovery_hints: list[str] | None = None,
        detail: str | None = None,
    ) -> ProblemDetail:
        code = envelope.code
        return cls(
            title=title or sanitize_message(envelope.message, limit=120, fallback="Request failed"),
            status=int(status),
            detail=detail if detail is not None else envelope.message,
            type=type_ or f"urn:agentx:problem:{code.lower().replace('_', '-')}",
            instance=instance,
            code=code,
            retryable=envelope.retryable,
            recovery_hints=list(recovery_hints or []),
            correlation_id=correlation_id,
            errors=[item.to_dict() for item in envelope.errors],
            truncated=envelope.truncated,
            total=envelope.total,
            docs_ref=envelope.docs_ref,
        )

    def to_envelope(self) -> ErrorEnvelope:
        code = sanitize_code(self.code or "E_ERROR")
        items = [ErrorItem.from_dict(dict(item)) for item in self.errors]
        return ErrorEnvelope(
            code=code,
            message=sanitize_message(self.detail or self.title, limit=160, fallback="Request failed."),
            retryable=self.retryable,
            errors=items,
            truncated=self.truncated,
            total=self.total if self.total else len(items),
            docs_ref=self.docs_ref,
        )


def make_problem(
    *,
    code: str,
    title: str,
    status: int,
    detail: str | None = None,
    retryable: bool = False,
    recovery_hints: list[str] | None = None,
    correlation_id: str | None = None,
    errors: list[dict[str, Any]] | None = None,
    instance: str | None = None,
    type_: str | None = None,
    docs_ref: str | None = None,
    truncated: bool = False,
    total: int | None = None,
) -> ProblemDetail:
    """Construct a sanitized RFC 9457 problem document."""
    code_clean = sanitize_code(code)
    return ProblemDetail(
        title=sanitize_message(title, limit=120, fallback="Request failed"),
        status=int(status),
        detail=sanitize_message(detail, limit=500, fallback="Request failed.") if detail else None,
        type=type_ or f"urn:agentx:problem:{code_clean.lower().replace('_', '-')}",
        instance=instance,
        code=code_clean,
        retryable=bool(retryable),
        recovery_hints=list(recovery_hints or [])[:8],
        correlation_id=correlation_id,
        errors=list(errors or []),
        truncated=truncated,
        total=int(total) if total is not None else len(errors or []),
        docs_ref=_normalize_docs_ref(docs_ref),
    )


class AgentXError(Exception):
    """Exception carrying a machine-readable RFC 9457 problem document."""

    def __init__(self, problem: ProblemDetail):
        super().__init__(problem.detail or problem.title)
        self.problem = problem
        self.lifecycle_payload: dict[str, Any] | None = None

    @property
    def status(self) -> int:
        return self.problem.status

    @property
    def code(self) -> str:
        return sanitize_code(self.problem.code or "E_ERROR")

    def to_dict(self) -> dict[str, Any]:
        data = self.problem.to_dict()
        data.setdefault("code", self.code)
        return data


def validation_problem(
    envelope: ErrorEnvelope,
    *,
    correlation_id: str | None = None,
    status: int = 422,
) -> ProblemDetail:
    """Convert a validation ErrorEnvelope into an RFC 9457 422 problem."""
    return ProblemDetail.from_envelope(
        envelope,
        status=status,
        correlation_id=correlation_id,
        title="Request validation failed",
        recovery_hints=list(
            dict.fromkeys(
                ["Inspect errors[].field_path and correct the request."]
                + [
                    item.recovery_hint
                    for item in envelope.errors
                    if item.recovery_hint is not None
                ]
            )
        )[:8],
    )
