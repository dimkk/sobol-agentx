"""Stdlib-only read-only AgentX view over compiled JSON contract bundles.

The bridge never imports YAML, never exposes mutating tools and never performs
upstream HTTP calls. File-backed bundles must advertise honest read-only
provenance and cannot claim ``LIVE``.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import stat
import unicodedata
from pathlib import Path
from typing import Any

from sobol_agentx import AgentXError, JsonlFileFeedbackSink, validate_document
from sobol_agentx.feedback import FeedbackRouter
from sobol_agentx.mcp.protocol import TOOL_DISCOVER, TOOL_REPORT_FEEDBACK, TOOL_SCENARIO_DETAIL
from sobol_agentx.mcp.server import (
    TOOL_DISCOVER_SCHEMA,
    TOOL_REPORT_FEEDBACK_SCHEMA,
    TOOL_SCENARIO_DETAIL_SCHEMA,
)
from sobol_agentx.redact import redact_text

BUNDLE_KIND = "agentx.contract_bundle"
BUNDLE_VERSION = 1
READ_ONLY_PROVENANCE = frozenset(
    {"CONTROL_READ_ONLY", "CONTRACT_SNAPSHOT", "DETERMINISTIC_SANDBOX"}
)
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
MAX_REGISTRY_BYTES = 256 * 1024
MAX_BUNDLE_BYTES = 2 * 1024 * 1024
_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_REQUIRED_BUNDLE_FIELDS = (
    "bundle_version",
    "kind",
    "provenance",
    "source_sha256",
    "source",
    "contract",
)


class ContractBundleError(ValueError):
    """Raised when a contract bundle or registry entry fails fail-closed validation."""


def _is_link_or_reparse(info) -> bool:
    """Detect POSIX symlinks and Windows symlinks/junctions reparse points."""
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def _is_within(path, root) -> bool:
    child = os.path.normcase(os.path.abspath(os.fspath(path)))
    base = os.path.normcase(os.path.abspath(os.fspath(root)))
    try:
        return os.path.commonpath([child, base]) == base
    except ValueError:
        return False


def check_no_link_components(path, *, label="Path", stop_at=None):
    """Fail closed on symlinks/reparse points in path or its ancestor chain."""
    target = Path(os.path.abspath(os.fspath(path)))
    stop = Path(os.path.abspath(os.fspath(stop_at))) if stop_at is not None else None
    if stop is not None and not _is_within(target, stop):
        raise ContractBundleError(f"{label} escapes its allowed directory")
    current = target
    while True:
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            info = None
        except OSError:
            raise ContractBundleError(f"Unable to inspect {label} path") from None
        if info is not None and _is_link_or_reparse(info):
            raise ContractBundleError(
                f"{label} must not contain symbolic links or reparse points"
            )
        if stop is not None and os.path.normcase(str(current)) == os.path.normcase(str(stop)):
            break
        parent = current.parent
        if parent == current:
            break
        current = parent
    return target


def resolve_registry_member(registry_dir, raw, *, label="Registry path") -> Path:
    """Resolve a registry-relative path inside registry_dir, fail-closed."""
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        raise ContractBundleError(f"{label} must be a non-empty relative path")
    text = raw.strip()
    candidate = Path(text)
    if any(part == ".." for part in candidate.parts):
        raise ContractBundleError(f"{label} must not contain '..' components")
    root = Path(os.path.abspath(os.fspath(registry_dir)))
    if candidate.is_absolute() or candidate.drive or text.startswith(("\\\\", "//")):
        resolved = Path(os.path.abspath(text))
    else:
        resolved = Path(os.path.abspath(os.path.join(str(root), text)))
    if not _is_within(resolved, root):
        raise ContractBundleError(f"{label} must stay within the registry directory")
    return check_no_link_components(resolved, label=label, stop_at=root)


def read_file_bounded(path, max_bytes, *, label="File") -> bytes:
    """Read a regular, non-link file with a hard byte cap before full loading."""
    target = check_no_link_components(path, label=label)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(os.fspath(target), flags)
    except OSError:
        raise ContractBundleError(f"Unable to read {label.lower()}") from None
    try:
        info = os.fstat(fd)
        if _is_link_or_reparse(info) or not stat.S_ISREG(info.st_mode):
            raise ContractBundleError(f"{label} must be a regular file")
        if info.st_size > max_bytes:
            raise ContractBundleError(
                f"{label} exceeds maximum allowed size of {max_bytes} bytes"
            )
        data = bytearray()
        while len(data) <= max_bytes:
            chunk = os.read(fd, max_bytes + 1 - len(data))
            if not chunk:
                break
            data.extend(chunk)
        if len(data) > max_bytes:
            raise ContractBundleError(
                f"{label} exceeds maximum allowed size of {max_bytes} bytes"
            )
    except OSError:
        raise ContractBundleError(f"Unable to read {label.lower()}") from None
    finally:
        os.close(fd)
    return bytes(data)


def _schema_error_text(document: Any, schema: str) -> str:
    envelope = validate_document(document, schema)
    return redact_text(
        "; ".join(f"{item.field_path or '/'}: {item.message}" for item in envelope.errors)
    )


def validate_bundle(bundle: Any) -> dict[str, Any]:
    """Validate a compiled JSON contract bundle fail-closed and return it."""
    if not isinstance(bundle, dict):
        raise ContractBundleError("Contract bundle must be a JSON object")
    missing = [field for field in _REQUIRED_BUNDLE_FIELDS if field not in bundle]
    if missing:
        raise ContractBundleError(
            "Contract bundle is missing required fields: " + ", ".join(missing)
        )
    version = bundle["bundle_version"]
    if type(version) is not int or version != BUNDLE_VERSION:
        raise ContractBundleError(f"Unsupported contract bundle version: {version!r}")
    if bundle["kind"] != BUNDLE_KIND:
        raise ContractBundleError(f"Unsupported contract bundle kind: {bundle['kind']!r}")
    provenance = bundle["provenance"]
    if provenance == "LIVE":
        raise ContractBundleError("File-backed contract bundle cannot claim provenance LIVE")
    if provenance not in READ_ONLY_PROVENANCE:
        raise ContractBundleError(
            "Contract bundle provenance must be one of " + ", ".join(sorted(READ_ONLY_PROVENANCE))
        )
    digest = bundle["source_sha256"]
    if not isinstance(digest, str) or not _HEX64.fullmatch(digest):
        raise ContractBundleError("Contract bundle source_sha256 must be a lowercase sha256 hex")
    source = bundle["source"]
    if not isinstance(source, dict):
        raise ContractBundleError("Contract bundle source must be an object")
    contract_digest = source.get("contract_sha256")
    if not isinstance(contract_digest, str) or not _HEX64.fullmatch(contract_digest):
        raise ContractBundleError("Contract bundle source.contract_sha256 must be sha256 hex")
    contract = bundle["contract"]
    if not isinstance(contract, dict):
        raise ContractBundleError("Contract bundle contract must be an object")
    try:
        canonical = json.dumps(
            contract, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    except (TypeError, ValueError):
        raise ContractBundleError("Contract bundle contract must be canonical JSON") from None
    if hashlib.sha256(canonical).hexdigest() != contract_digest:
        raise ContractBundleError(
            "Contract bundle contract does not match source.contract_sha256"
        )
    contract_errors = _schema_error_text(contract, "agentx-contract.v2")
    if contract_errors:
        raise ContractBundleError(f"Invalid contract bundle contract: {contract_errors}")
    if contract.get("provenance") != provenance:
        raise ContractBundleError(
            "Contract provenance must match the bundle's honest read-only provenance"
        )
    capability_index = bundle.get("capability_index")
    if capability_index is not None:
        if not isinstance(capability_index, dict):
            raise ContractBundleError("Contract bundle capability_index must be an object")
        index_errors = _schema_error_text(capability_index, "capability-index")
        if index_errors:
            raise ContractBundleError(
                f"Invalid contract bundle capability_index: {index_errors}"
            )
    return bundle


def load_bundle(path: str | Path) -> dict[str, Any]:
    """Load and validate a compiled JSON contract bundle."""
    raw = read_file_bounded(
        path, MAX_BUNDLE_BYTES, label="Contract bundle"
    )
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContractBundleError(f"Contract bundle must be valid UTF-8 JSON: {exc}") from None
    return validate_bundle(document)


def has_cyrillic(text: str) -> bool:
    return any("CYRILLIC" in unicodedata.name(ch, "") for ch in text if not ch.isascii())


def _trim_summary(text, limit=160):
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    head = text[: limit - 3]
    if " " in head:
        head = head.rsplit(" ", 1)[0].rstrip()
    return (head or text[: limit - 3].rstrip()) + "..."


def _bundle_summary(contract, display_name, product_id):
    value = contract.get("value") or {}
    for text in (value.get("summary"), contract.get("summary"), value.get("outcome")):
        if isinstance(text, str) and text.strip() and text.strip() != "Flat MCP tools":
            if not has_cyrillic(text):
                return _trim_summary(text)
    count = len(contract.get("capabilities") or [])
    label = contract.get("name") or display_name
    if has_cyrillic(label):
        label = product_id if not has_cyrillic(product_id) else "Product"
    noun = "capability" if count == 1 else "capabilities"
    return f"{label[:100]} contract snapshot with {count} {noun}."


def _scenario_detail(scenario: dict[str, Any]) -> dict[str, Any]:
    technical = scenario.get("technical_details") or {}
    status_reason = scenario.get("status_reason") or scenario.get("reason")
    summary = scenario.get("summary") or scenario.get("human_value") or ""
    return {
        **scenario,
        "ok": True,
        "status_reason": status_reason,
        "reason": scenario.get("reason") or status_reason,
        "human_value": scenario.get("human_value") or summary,
        "summary": summary,
        "guidance": scenario.get("guidance") or {},
        "preconditions": scenario.get("preconditions") or [],
        "required_inputs": scenario.get("required_inputs") or [],
        "required_permissions": scenario.get("required_permissions") or [],
        "required_flags": scenario.get("required_flags") or [],
        "capability_refs": scenario.get("capability_refs") or [],
        "acceptance_criteria": scenario.get("acceptance_criteria") or [],
        "examples": (
            scenario.get("examples")
            or (technical.get("examples") if isinstance(technical, dict) else None)
            or []
        ),
        "counterexamples": scenario.get("counterexamples") or [],
        "tags": scenario.get("tags") or [],
    }


class _CheckedJsonlFileFeedbackSink(JsonlFileFeedbackSink):
    """JSONL sink that re-validates the path on every append (TOCTOU guard)."""

    def write(self, event) -> None:
        check_no_link_components(self.path, label="Feedback path")
        super().write(event)


class _StateFeedbackSink(_CheckedJsonlFileFeedbackSink):
    """Require verified private permissions before writing state-managed feedback."""

    def _harden(self, fd):
        # The file may have been replaced since the previous append.
        if os.name == "nt":
            self._acl_state = "pending"
        super()._harden(fd)
        if not self.security_diagnostics()["hardened"]:
            raise OSError("Private feedback permissions unavailable")


class ContractBundleClient:
    """Read-only MCP-like client exposing a validated contract snapshot."""

    origin = "registry_contract_bundle"

    def __init__(
        self,
        bundle: dict[str, Any],
        *,
        product_id: str | None = None,
        display_name: str | None = None,
        feedback_path: str | Path | None = None,
        private_feedback: bool = False,
        status_note: str | None = None,
        bundle_path: str | Path | None = None,
    ) -> None:
        self.bundle = copy.deepcopy(validate_bundle(bundle))
        self.contract = self.bundle["contract"]
        self.provenance = self.bundle["provenance"]
        self.backend_mode = self.provenance
        self.product_id = product_id or self.contract.get("product_id") or self.contract["product"]
        self.display_name = (
            display_name
            or self.contract.get("display_name")
            or str(self.product_id).replace("_", " ").title()
        )
        self.summary = _bundle_summary(self.contract, self.display_name, self.product_id)
        self.status_note = status_note
        self.bundle_path = str(bundle_path) if bundle_path is not None else None
        self.source_sha256 = self.bundle["source_sha256"]
        self._feedback_router: FeedbackRouter | None = None
        if feedback_path is not None:
            sink_type = _StateFeedbackSink if private_feedback else _CheckedJsonlFileFeedbackSink
            sink = sink_type(feedback_path)
            version = self.contract.get("version") or self.contract.get("product_version") or "0.0.0"
            self._feedback_router = FeedbackRouter(sink, product_version=str(version))

    def _tool_descriptors(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = [
            {
                "name": TOOL_DISCOVER,
                "description": (
                    "Discover the read-only AgentX contract snapshot: value, scenarios, "
                    "capabilities, constraints, verification and feedback."
                ),
                "inputSchema": copy.deepcopy(TOOL_DISCOVER_SCHEMA),
                "annotations": {
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "idempotentHint": True,
                    "openWorldHint": False,
                },
            },
            {
                "name": TOOL_SCENARIO_DETAIL,
                "description": "Load one scenario from the read-only contract snapshot.",
                "inputSchema": copy.deepcopy(TOOL_SCENARIO_DETAIL_SCHEMA),
                "annotations": {
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "idempotentHint": True,
                    "openWorldHint": False,
                },
            },
        ]
        if self._feedback_router is not None:
            tools.append(
                {
                    "name": TOOL_REPORT_FEEDBACK,
                    "description": (
                        "Report redacted feedback about the contract snapshot to the "
                        "configured local JSONL sink. No external transmission."
                    ),
                    "inputSchema": copy.deepcopy(TOOL_REPORT_FEEDBACK_SCHEMA),
                    "annotations": {
                        "readOnlyHint": False,
                        "destructiveHint": False,
                        "idempotentHint": True,
                        "openWorldHint": False,
                    },
                }
            )
        return tools

    def list_tools(self, **kwargs: Any) -> list[dict[str, Any]]:
        return self._tool_descriptors()

    def _catalog(self) -> dict[str, Any]:
        catalog = copy.deepcopy(self.contract)
        catalog["summary"] = self.summary
        catalog["ok"] = True
        catalog["product_id"] = self.product_id
        if self.bundle.get("capability_index") is not None:
            catalog["capability_index"] = copy.deepcopy(self.bundle["capability_index"])
        if self.status_note:
            catalog["status_note"] = self.status_note
        feedback = copy.deepcopy(catalog.get("feedback") or {})
        feedback["enabled"] = self._feedback_router is not None
        catalog["feedback"] = feedback
        return catalog

    @staticmethod
    def _result(payload: dict[str, Any], *, is_error: bool = False) -> dict[str, Any]:
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return {
            "content": [{"type": "text", "text": text}],
            "structuredContent": payload,
            "isError": bool(is_error),
        }

    def _error(
        self, code: str, title: str, *, status: int = 400, detail: str = ""
    ) -> dict[str, Any]:
        payload = {
            "ok": False,
            "status": status,
            "code": code,
            "title": redact_text(title),
            "detail": redact_text(detail or title),
        }
        return self._result(payload, is_error=True)

    def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None, **kwargs: Any
    ) -> dict[str, Any]:
        args = {} if arguments is None else arguments
        if not isinstance(args, dict):
            return self._error(
                "E_VALIDATION_FAILED", "Invalid arguments", status=422, detail="Expected object"
            )
        if name == TOOL_DISCOVER:
            return self._result(self._catalog())
        if name == TOOL_SCENARIO_DETAIL:
            scenario_id = args.get("scenario_id")
            if not isinstance(scenario_id, str) or not scenario_id:
                return self._error(
                    "E_VALIDATION_FAILED", "Invalid scenario_id", status=422
                )
            for scenario in self.contract.get("scenarios", []):
                if scenario.get("id") == scenario_id:
                    return self._result(_scenario_detail(copy.deepcopy(scenario)))
            return self._error(
                "E_SCENARIO_NOT_FOUND",
                "Scenario not found",
                status=404,
                detail=f"Unknown scenario id: {scenario_id}",
            )
        if name == TOOL_REPORT_FEEDBACK:
            if self._feedback_router is None:
                return self._error(
                    "E_FEEDBACK_GATED",
                    "Feedback is not configured",
                    status=503,
                    detail="This contract snapshot has no local feedback sink configured.",
                )
            try:
                receipt = self._feedback_router.report(args)
            except AgentXError as exc:
                return self._result({**exc.to_dict(), "ok": False}, is_error=True)
            return self._result({"ok": True, **receipt.to_dict()})
        return self._error(
            "E_TOOL_NOT_FOUND",
            "Read-only contract snapshot",
            status=404,
            detail=f"Tool is not exposed by this read-only contract snapshot: {name}",
        )
