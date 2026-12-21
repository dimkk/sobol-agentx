"""Stdlib-only read-only AgentX view over compiled JSON contract bundles.

The bridge never imports YAML, never exposes mutating tools and never performs
upstream HTTP calls. File-backed bundles must advertise honest read-only
provenance and cannot claim ``LIVE``.
"""

from __future__ import annotations

import copy
import json
import re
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

BUNDLE_KIND = "agentx.contract_bundle"
BUNDLE_VERSION = 1
READ_ONLY_PROVENANCE = frozenset(
    {"CONTROL_READ_ONLY", "CONTRACT_SNAPSHOT", "DETERMINISTIC_SANDBOX"}
)
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_REQUIRED_BUNDLE_FIELDS = (
    "bundle_version",
    "kind",
    "provenance",
    "source_sha256",
    "source",
    "contract",
)


class ContractBundleError(ValueError):
    """Raised when a contract bundle or registry entry fails closed validation."""


def _schema_error_text(document: Any, schema: str) -> str:
    envelope = validate_document(document, schema)
    return "; ".join(
        f"{item.field_path or '/'}: {item.message}" for item in envelope.errors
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
    bundle_path = Path(path)
    if bundle_path.is_symlink():
        raise ContractBundleError("Contract bundle path must not be a symbolic link")
    try:
        raw = bundle_path.read_bytes()
    except OSError as exc:
        raise ContractBundleError(f"Unable to read contract bundle: {exc}") from None
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContractBundleError(f"Contract bundle must be valid UTF-8 JSON: {exc}") from None
    return validate_bundle(document)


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


class ContractBundleClient:
    """Read-only MCP-like client exposing a validated contract snapshot."""

    def __init__(
        self,
        bundle: dict[str, Any],
        *,
        product_id: str | None = None,
        display_name: str | None = None,
        feedback_path: str | Path | None = None,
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
        self.status_note = status_note
        self.bundle_path = str(bundle_path) if bundle_path is not None else None
        self.source_sha256 = self.bundle["source_sha256"]
        self._feedback_router: FeedbackRouter | None = None
        if feedback_path is not None:
            sink = JsonlFileFeedbackSink(str(feedback_path))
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
            "title": title,
            "detail": detail or title,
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
