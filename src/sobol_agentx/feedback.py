"""Model-to-owner feedback routing with redaction, dedup and rate limiting."""

from __future__ import annotations

import json
import os
import re
import stat
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol, get_args, runtime_checkable

from .canon import canonical_json_sha256
from .errors import AgentXError, ErrorEnvelope, ErrorItem, ProblemDetail, make_problem
from .redact import redact_text

FeedbackCategory = Literal[
    "bug",
    "unclear_contract",
    "missing_capability",
    "inefficient_scenario",
    "wrong_boundary",
    "other",
    "runtime_drift",
    "stale_runtime",
    "acceptance_failure",
    "degraded_capability",
    "bypass_detected",
]
FeedbackSeverity = Literal["low", "medium", "high", "critical"]

CATEGORIES: frozenset[str] = frozenset(get_args(FeedbackCategory))
BINDINGS = ("observed_digest", "desired_digest", "runtime_instance_id", "goal_scope_id")
SEVERITIES: frozenset[str] = frozenset({"low", "medium", "high", "critical"})

MAX_SUMMARY_CHARS = 1000
MAX_EXCERPT_CHARS = 500
MAX_PAYLOAD_BYTES = 4096


def _payload_size(data: Mapping[str, Any]) -> int:
    """Worst-case UTF-8 JSON size (with and without ASCII escaping)."""
    compact = json.dumps(dict(data), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    escaped = json.dumps(dict(data), ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return max(len(compact.encode("utf-8")), len(escaped.encode("utf-8")))


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass(slots=True)
class FeedbackEvent:
    """De-identified feedback event persisted to a configured sink."""

    receipt_id: str
    category: str
    severity: str
    summary: str
    product_version: str
    scenario_id: str | None = None
    tool_name: str | None = None
    correlation_id: str | None = None
    input_excerpt: str | None = None
    created_at: str = ""
    observed_digest: str | None = None
    desired_digest: str | None = None
    runtime_instance_id: str | None = None
    goal_scope_id: str | None = None

    def __post_init__(self) -> None:
        if not self.created_at:
            self.created_at = _utc_now_iso()

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "receipt_id": self.receipt_id,
            "category": self.category,
            "severity": self.severity,
            "summary": self.summary,
            "product_version": self.product_version,
            "created_at": self.created_at,
        }
        if self.scenario_id is not None:
            data["scenario_id"] = self.scenario_id
        if self.tool_name is not None:
            data["tool_name"] = self.tool_name
        if self.correlation_id is not None:
            data["correlation_id"] = self.correlation_id
        if self.input_excerpt is not None:
            data["input_excerpt"] = self.input_excerpt
        for key in BINDINGS:
            if getattr(self, key) is not None:
                data[key] = getattr(self, key)
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> FeedbackEvent:
        return cls(
            **{key: data.get(key) for key in BINDINGS},
            receipt_id=str(data["receipt_id"]),
            category=str(data["category"]),
            severity=str(data["severity"]),
            summary=str(data["summary"]),
            product_version=str(data.get("product_version", "")),
            scenario_id=data.get("scenario_id"),
            tool_name=data.get("tool_name"),
            correlation_id=data.get("correlation_id"),
            input_excerpt=data.get("input_excerpt"),
            created_at=str(data.get("created_at", "")),
        )


@dataclass(slots=True)
class FeedbackReceipt:
    """Receipt returned to the model after reporting feedback."""

    receipt_id: str
    deduplicated: bool = False
    recorded: bool = True
    sink: str = "none"

    def to_dict(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "deduplicated": self.deduplicated,
            "recorded": self.recorded,
            "sink": self.sink,
        }


@runtime_checkable
class FeedbackSink(Protocol):
    """Destination for already-redacted feedback events."""

    name: str

    def write(self, event: Mapping[str, Any]) -> None: ...


class InMemoryFeedbackSink:
    """Test and development sink keeping events in process memory."""

    name = "memory"

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def write(self, event: Mapping[str, Any]) -> None:
        with self._lock:
            self.events.append(dict(event))


class CallbackFeedbackSink:
    """Owner-supplied callback sink."""

    def __init__(
        self, callback: Callable[[dict[str, Any]], Any], *, name: str = "callback"
    ) -> None:
        self._callback = callback
        self.name = name

    def write(self, event: Mapping[str, Any]) -> None:
        self._callback(dict(event))


def _windows_dacl_sddl(path: Path) -> str | None:
    """Return the effective NTFS DACL of a file in SDDL form, or None on failure."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        se_file_object = 1
        dacl_security_information = 0x00000004

        advapi32.GetNamedSecurityInfoW.argtypes = [
            wintypes.LPCWSTR,
            ctypes.c_int,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
        advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.ULONG),
        ]
        advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p

        descriptor = ctypes.c_void_p()
        result = advapi32.GetNamedSecurityInfoW(
            str(path),
            se_file_object,
            dacl_security_information,
            None,
            None,
            None,
            None,
            ctypes.byref(descriptor),
        )
        if result != 0 or not descriptor.value:
            return None
        try:
            text = ctypes.c_void_p()
            if (
                not advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(
                    descriptor,
                    1,
                    dacl_security_information,
                    ctypes.byref(text),
                    None,
                )
                or not text.value
            ):
                return None
            try:
                return ctypes.wstring_at(text.value)
            finally:
                kernel32.LocalFree(text)
        finally:
            kernel32.LocalFree(descriptor)
    except Exception:  # noqa: BLE001 - diagnostics must stay secret-free
        return None


def _sddl_is_owner_only_protected(sddl: str | None, owner_sid: str) -> bool:
    """True only when the DACL SDDL is protected and contains only owner ACEs."""
    if not isinstance(sddl, str) or not sddl.startswith("D:") or not owner_sid:
        return False
    body = sddl[2:]
    ace_start = body.find("(")
    if ace_start == -1:
        return False
    if "P" not in body[:ace_start]:
        return False
    trustees: list[str] = []
    for raw_ace in body[ace_start:].split("(")[1:]:
        ace = raw_ace.split(")", 1)[0]
        fields = ace.split(";")
        if len(fields) != 6:
            return False
        trustee = fields[5]
        if trustee != owner_sid:
            return False
        trustees.append(trustee)
    return bool(trustees)


def _restrict_windows_acl(path: Path) -> tuple[bool, str | None]:
    """Restrict an existing file's NTFS DACL to the current user only."""
    if os.name != "nt":
        return False, "not_windows"
    try:
        import ctypes
        from ctypes import wintypes

        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        token_query = 0x0008
        token_user = 1
        dacl_security_information = 0x00000004
        protected_dacl_security_information = 0x80000000
        se_file_object = 1

        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        advapi32.OpenProcessToken.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        advapi32.OpenProcessToken.restype = wintypes.BOOL
        advapi32.GetTokenInformation.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        advapi32.GetTokenInformation.restype = wintypes.BOOL
        advapi32.ConvertSidToStringSidW.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
        advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.ULONG),
        ]
        advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
        advapi32.GetSecurityDescriptorDacl.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(wintypes.BOOL),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.BOOL),
        ]
        advapi32.GetSecurityDescriptorDacl.restype = wintypes.BOOL
        advapi32.SetNamedSecurityInfoW.argtypes = [
            wintypes.LPWSTR,
            ctypes.c_int,
            wintypes.DWORD,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD

        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(
            kernel32.GetCurrentProcess(), token_query, ctypes.byref(token)
        ):
            return False, "OpenProcessToken failed"
        try:
            needed = wintypes.DWORD(0)
            advapi32.GetTokenInformation(token, token_user, None, 0, ctypes.byref(needed))
            if needed.value == 0:
                return False, "GetTokenInformation size failed"
            buffer = ctypes.create_string_buffer(needed.value)
            if not advapi32.GetTokenInformation(
                token, token_user, buffer, needed.value, ctypes.byref(needed)
            ):
                return False, "GetTokenInformation failed"
            sid = ctypes.c_void_p.from_buffer(buffer).value
            if not sid:
                return False, "Missing user SID"
            sid_text = ctypes.c_void_p()
            if not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(sid_text)):
                return False, "ConvertSidToStringSidW failed"
            try:
                sid_value = sid_text.value
                if not sid_value:
                    return False, "Empty user SID string"
                sid_str = ctypes.wstring_at(sid_value)
            finally:
                kernel32.LocalFree(sid_text)
        finally:
            kernel32.CloseHandle(token)

        sddl = f"D:P(A;;FA;;;{sid_str})"
        descriptor = ctypes.c_void_p()
        if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, 1, ctypes.byref(descriptor), None
        ):
            return False, "ConvertStringSecurityDescriptor failed"
        try:
            present = wintypes.BOOL()
            dacl = ctypes.c_void_p()
            defaulted = wintypes.BOOL()
            if (
                not advapi32.GetSecurityDescriptorDacl(
                    descriptor, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)
                )
                or not present.value
                or not dacl.value
            ):
                return False, "GetSecurityDescriptorDacl failed"
            result = advapi32.SetNamedSecurityInfoW(
                str(path),
                se_file_object,
                dacl_security_information | protected_dacl_security_information,
                None,
                None,
                dacl,
                None,
            )
            if result != 0:
                return False, f"SetNamedSecurityInfoW failed ({result})"
        finally:
            kernel32.LocalFree(descriptor)
        sddl = _windows_dacl_sddl(path)
        if not _sddl_is_owner_only_protected(sddl, sid_str):
            return False, "Windows DACL verification failed"
        return True, None
    except Exception as exc:  # noqa: BLE001 - diagnostics must stay secret-free
        return False, type(exc).__name__


class JsonlFileFeedbackSink:
    """Append-only JSONL sink using flush + fsync and owner-only permissions.

    On POSIX systems the file is created with mode ``0o600`` and hardened with
    ``chmod(0o600)``. On Windows the NTFS DACL is restricted to the current
    user (owner-only, inheritance disabled) via the Win32 API; if that call is
    unavailable the sink keeps working and records a secret-free diagnostic
    that can be read with :meth:`security_diagnostics`.
    """

    name = "jsonl_file"

    def __init__(self, path: str | Path, *, max_bytes: int = 8 * 1024 * 1024) -> None:
        if max_bytes <= 0:
            raise ValueError("File limit must be positive")
        self.max_bytes = max_bytes
        self.path = Path(path)
        self._lock = threading.Lock()
        self._acl_state = "pending" if os.name == "nt" else "posix_0600"
        self._acl_error: str | None = None

    def security_diagnostics(self) -> dict[str, Any]:
        """Return secret-free permission hardening diagnostics."""
        if os.name == "nt":
            hardened = self._acl_state == "owner_only"
            hardening = "windows_owner_only_dacl" if hardened else self._acl_state
        else:
            hardened = hasattr(os, "fchmod")
            hardening = "posix_0600" if hardened else "umask"
        return {
            "platform": "windows" if os.name == "nt" else "posix",
            "hardening": hardening,
            "hardened": hardened,
            "fallback_reason": self._acl_error,
        }

    def _harden(self, fd: int) -> None:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        if os.name == "nt" and self._acl_state != "owner_only":
            ok, reason = _restrict_windows_acl(self.path)
            self._acl_state = "owner_only" if ok else "inherited"
            self._acl_error = None if ok else reason

    def _open(self, flags: int) -> int:
        if os.path.islink(self.path):
            raise OSError("Feedback path must not be a symbolic link")
        flags |= (
            getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
        )
        fd = os.open(self.path, flags, 0o600)
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or info.st_size > self.max_bytes
            ):
                raise OSError("Unsafe or oversized feedback file")
            return fd
        except BaseException:
            os.close(fd)
            raise

    def iter_events(self) -> list[dict[str, Any]]:
        """Read persisted JSONL events splitting strictly on LF (U+2028/U+2029 safe)."""
        if not self.path.is_file():
            return []
        events: list[dict[str, Any]] = []
        try:
            with os.fdopen(
                self._open(os.O_RDONLY), "r", encoding="utf-8", errors="replace", newline="\n"
            ) as handle:
                for raw_line in handle:
                    line = raw_line.rstrip("\r\n")
                    if not line.strip():
                        continue
                    try:
                        parsed = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(parsed, dict):
                        events.append(parsed)
        except OSError:
            return []
        return events

    def write(self, event: Mapping[str, Any]) -> None:
        line = (
            json.dumps(dict(event), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            .replace("\u2028", "\\u2028")
            .replace("\u2029", "\\u2029")
            + "\n"
        )
        payload = line.encode("utf-8")
        parent = self.path.parent
        with self._lock:
            if parent and not parent.exists():
                parent.mkdir(parents=True, exist_ok=True)
            flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
            with os.fdopen(self._open(flags), "ab") as fh:
                fd = fh.fileno()
                if os.fstat(fd).st_size + len(payload) > self.max_bytes:
                    raise OSError("Feedback file full. Rotate before retrying.")
                self._harden(fd)
                fh.write(payload)
                fh.flush()
                os.fsync(fd)


def _parse_iso_timestamp(value: Any) -> float | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def _feedback_fingerprint(
    category: str,
    scenario_id: str | None,
    tool_name: str | None,
    summary: str,
    record: Mapping[str, Any],
) -> str:
    return canonical_json_sha256(
        {
            **{key: record[key] for key in BINDINGS if key in record},
            "category": category,
            "scenario_id": scenario_id,
            "tool_name": tool_name,
            "summary": " ".join(summary.lower().split()),
        }
    )


class FeedbackRouter:
    """Central feedback router enforcing pre-write guardrails."""

    def __init__(
        self,
        sink: FeedbackSink | None = None,
        *,
        product_version: str = "0.0.0",
        max_events: int = 20,
        window_s: float = 60.0,
        dedup_window_s: float = 300.0,
        max_summary_chars: int = MAX_SUMMARY_CHARS,
        max_excerpt_chars: int = MAX_EXCERPT_CHARS,
        max_payload_bytes: int = MAX_PAYLOAD_BYTES,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if int(max_events) < 1:
            raise ValueError("max_events must be >= 1")
        if float(window_s) <= 0 or float(dedup_window_s) < 0:
            raise ValueError("window_s must be > 0 and dedup_window_s >= 0")
        self.sink = sink
        self.product_version = str(product_version)[:64]
        self.max_events = int(max_events)
        self.window_s = float(window_s)
        self.dedup_window_s = float(dedup_window_s)
        self.max_summary_chars = int(max_summary_chars)
        self.max_excerpt_chars = int(max_excerpt_chars)
        self.max_payload_bytes = int(max_payload_bytes)
        self._uses_wall_clock = clock is None
        self._clock: Callable[[], float] = clock if clock is not None else time.time
        self._rate_timestamps: deque[float] = deque()
        self._dedup: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()
        self._hydrate_from_sink()

    def _hydrate_from_sink(self) -> None:
        if not self._uses_wall_clock or self.sink is None:
            return
        iter_fn = getattr(self.sink, "iter_events", None)
        if not callable(iter_fn):
            return
        now = self._clock()
        rate_cutoff = now - self.window_s
        dedup_cutoff = now - self.dedup_window_s
        rate_ts: list[float] = []
        for record in iter_fn():
            if not isinstance(record, Mapping):
                continue
            ts = _parse_iso_timestamp(record.get("created_at"))
            if ts is None:
                continue
            if ts >= rate_cutoff:
                rate_ts.append(ts)
            if ts >= dedup_cutoff:
                category = record.get("category")
                summary = record.get("summary")
                receipt_id = record.get("receipt_id")
                if (
                    isinstance(category, str)
                    and isinstance(summary, str)
                    and isinstance(receipt_id, str)
                    and receipt_id
                ):
                    scenario_id = record.get("scenario_id")
                    tool_name = record.get("tool_name")
                    fp = _feedback_fingerprint(
                        category,
                        scenario_id if isinstance(scenario_id, str) else None,
                        tool_name if isinstance(tool_name, str) else None,
                        summary,
                        record,
                    )
                    prev = self._dedup.get(fp)
                    if prev is None or ts >= prev[1]:
                        self._dedup[fp] = (receipt_id, ts)
        for ts in sorted(rate_ts):
            self._rate_timestamps.append(ts)

    @property
    def enabled(self) -> bool:
        return self.sink is not None

    @property
    def sink_name(self) -> str:
        if self.sink is None:
            return "none"
        return str(getattr(self.sink, "name", "custom"))

    def _invalid(self, field_path: str, message: str, hint: str) -> AgentXError:
        envelope = ErrorEnvelope.from_items(
            "E_FEEDBACK_INVALID",
            "Feedback event is invalid.",
            [
                ErrorItem(
                    code="E_FIELD_INVALID",
                    field_path=field_path,
                    message=message,
                    retryable=False,
                    recovery_hint=hint,
                    next_step="correct_input",
                )
            ],
            retryable=False,
        )
        return AgentXError(
            ProblemDetail.from_envelope(
                envelope,
                status=422,
                title="Invalid feedback event",
                recovery_hints=[hint],
            )
        )

    def report(
        self,
        payload: Mapping[str, Any],
        *,
        correlation_id: str | None = None,
    ) -> FeedbackReceipt:
        if self.sink is None:
            raise AgentXError(
                make_problem(
                    code="E_FEEDBACK_GATED",
                    title="Feedback is not configured",
                    status=503,
                    detail="No feedback sink is configured on this server.",
                    retryable=False,
                    recovery_hints=["Configure a feedback sink to enable agentx_report_feedback."],
                    correlation_id=correlation_id,
                )
            )
        if not isinstance(payload, Mapping):
            raise self._invalid("", "Feedback payload must be an object.", "Send a JSON object.")
        category = payload.get("category")
        if not isinstance(category, str) or category not in CATEGORIES:
            raise self._invalid(
                "category",
                "category must be one of the allowed enum values.",
                "Use one of: " + ", ".join(sorted(CATEGORIES)),
            )
        severity = payload.get("severity")
        if not isinstance(severity, str) or severity not in SEVERITIES:
            raise self._invalid(
                "severity",
                "severity must be one of the allowed enum values.",
                "Use one of: low, medium, high, critical.",
            )
        summary_raw = payload.get("summary")
        if not isinstance(summary_raw, str) or not summary_raw.strip():
            raise self._invalid(
                "summary", "summary is required.", "Provide a short description of the issue."
            )
        max_raw_summary = max(4096, self.max_summary_chars * 4)
        max_raw_excerpt = max(4096, self.max_excerpt_chars * 4)
        summary = redact_text(summary_raw[:max_raw_summary]).strip()[: self.max_summary_chars]
        scenario_id = payload.get("scenario_id")
        if scenario_id is not None:
            scenario_id = str(scenario_id).strip()[:64] or None
            if scenario_id is not None:
                scenario_id = redact_text(scenario_id)
        tool_name = payload.get("tool_name")
        if tool_name is not None:
            tool_name = str(tool_name).strip()[:64] or None
            if tool_name is not None:
                tool_name = redact_text(tool_name)
        corr = payload.get("correlation_id") or correlation_id
        if corr is None:
            corr = "corr_" + os.urandom(8).hex()
        corr = redact_text(str(corr)[:512])[:128]
        excerpt_raw = payload.get("input_excerpt")
        excerpt: str | None = None
        if excerpt_raw is not None:
            if not isinstance(excerpt_raw, str):
                raise self._invalid(
                    "input_excerpt",
                    "input_excerpt must be a string when provided.",
                    "Pass an optional short string excerpt.",
                )
            excerpt = (
                redact_text(excerpt_raw[:max_raw_excerpt]).strip()[: self.max_excerpt_chars] or None
            )
        receipt_id = "rcpt_" + os.urandom(12).hex()
        bindings = {}
        for key in BINDINGS:
            if key in payload:
                value = payload[key]
                if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", value):
                    raise self._invalid(key, "Invalid binding.", "Use an opaque identifier.")
                bindings[key] = redact_text(value)
        event = FeedbackEvent(
            **bindings,
            receipt_id=receipt_id,
            category=category,
            severity=severity,
            summary=summary,
            product_version=self.product_version,
            scenario_id=scenario_id,
            tool_name=tool_name,
            correlation_id=corr,
            input_excerpt=excerpt,
        )
        event_dict = event.to_dict()
        if _payload_size(event_dict) > self.max_payload_bytes:
            if excerpt is not None:
                event.input_excerpt = None
                event_dict = event.to_dict()
            while _payload_size(event_dict) > self.max_payload_bytes and len(event.summary) > 32:
                cut = max(32, len(event.summary) // 2)
                event.summary = event.summary[:cut].rstrip()
                event_dict = event.to_dict()
            if _payload_size(event_dict) > self.max_payload_bytes:
                raise AgentXError(
                    make_problem(
                        code="E_FEEDBACK_PAYLOAD_TOO_LARGE",
                        title="Feedback payload too large",
                        status=422,
                        detail=f"Feedback JSON exceeds {self.max_payload_bytes} bytes.",
                        retryable=False,
                        recovery_hints=["Shorten summary or input_excerpt."],
                        correlation_id=corr,
                    )
                )
        fingerprint = _feedback_fingerprint(
            category, scenario_id, tool_name, event.summary, event_dict
        )
        now = self._clock()
        with self._lock:
            stale = [
                key
                for key, (_, timestamp) in self._dedup.items()
                if now - timestamp > self.dedup_window_s
            ]
            for key in stale:
                del self._dedup[key]
            existing = self._dedup.get(fingerprint)
            if existing is not None and now - existing[1] <= self.dedup_window_s:
                return FeedbackReceipt(
                    receipt_id=existing[0],
                    deduplicated=True,
                    recorded=False,
                    sink=self.sink_name,
                )
            while self._rate_timestamps and now - self._rate_timestamps[0] > self.window_s:
                self._rate_timestamps.popleft()
            if len(self._rate_timestamps) >= self.max_events:
                oldest = self._rate_timestamps[0]
                retry_after = max(1, int(self.window_s - (now - oldest)) + 1)
                raise AgentXError(
                    make_problem(
                        code="E_FEEDBACK_RATE_LIMITED",
                        title="Feedback rate limit exceeded",
                        status=429,
                        detail=(
                            f"At most {self.max_events} feedback events are accepted "
                            f"per {self.window_s:g} seconds."
                        ),
                        retryable=True,
                        recovery_hints=[f"Retry after about {retry_after} seconds."],
                        correlation_id=corr,
                    )
                )
            try:
                self.sink.write(event_dict)
            except Exception as exc:
                raise AgentXError(
                    make_problem(
                        code="E_FEEDBACK_SINK_FAILED",
                        title="Feedback sink write failed",
                        status=503,
                        detail="The feedback sink could not persist the event.",
                        retryable=True,
                        recovery_hints=["Retry later or report the issue through another channel."],
                        correlation_id=corr,
                    )
                ) from exc
            self._rate_timestamps.append(now)
            self._dedup[fingerprint] = (receipt_id, now)
        return FeedbackReceipt(
            receipt_id=receipt_id,
            deduplicated=False,
            recorded=True,
            sink=self.sink_name,
        )
