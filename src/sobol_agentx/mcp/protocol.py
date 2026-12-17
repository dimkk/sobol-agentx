"""JSON-RPC 2.0 and MCP protocol constants and lightweight structures."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

JSONRPC_VERSION = "2.0"
MCP_PROTOCOL_VERSION = "2025-06-18"
SUPPORTED_PROTOCOL_VERSIONS: tuple[str, ...] = (
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
    "2026-07-28",
)

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

METHOD_INITIALIZE = "initialize"
METHOD_PING = "ping"
METHOD_TOOLS_LIST = "tools/list"
METHOD_TOOLS_CALL = "tools/call"
METHOD_RESOURCES_LIST = "resources/list"
METHOD_RESOURCES_READ = "resources/read"
METHOD_PROMPTS_LIST = "prompts/list"
METHOD_PROMPTS_GET = "prompts/get"
NOTIFICATION_INITIALIZED = "notifications/initialized"
NOTIFICATION_CANCELLED = "notifications/cancelled"

TOOL_DISCOVER = "agentx_discover"
TOOL_SCENARIO_DETAIL = "agentx_scenario_detail"
TOOL_REPORT_FEEDBACK = "agentx_report_feedback"

RESOURCE_SCENARIOS = "agentx://scenarios"
RESOURCE_SCENARIO_PREFIX = "agentx://scenarios/"
RESOURCE_EXAMPLES_PREFIX = "agentx://examples/"
PROMPT_PREFIX = "agentx_scenario_"

LIFECYCLE_PHASES: tuple[str, ...] = ("plan", "apply", "verify", "rollback")


@dataclass(slots=True)
class ToolAnnotations:
    """MCP tool annotation hints."""

    read_only_hint: bool = True
    destructive_hint: bool = False
    idempotent_hint: bool = False
    open_world_hint: bool = False

    def to_dict(self) -> dict[str, bool]:
        return {
            "readOnlyHint": self.read_only_hint,
            "destructiveHint": self.destructive_hint,
            "idempotentHint": self.idempotent_hint,
            "openWorldHint": self.open_world_hint,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, bool]) -> ToolAnnotations:
        return cls(
            read_only_hint=bool(data.get("readOnlyHint", True)),
            destructive_hint=bool(data.get("destructiveHint", False)),
            idempotent_hint=bool(data.get("idempotentHint", False)),
            open_world_hint=bool(data.get("openWorldHint", False)),
        )


def success_response(request_id: Any, result: Mapping[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": dict(result)}


def error_response(
    request_id: Any,
    code: int,
    message: str,
    *,
    data: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": int(code), "message": str(message)[:160]}
    if data is not None:
        error["data"] = dict(data)
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "error": error}


def parse_json_line(line: str | bytes) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Parse one JSON-RPC line; return (message, error_response)."""
    try:
        text = line.decode("utf-8") if isinstance(line, bytes) else line
        message = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, error_response(
            None,
            PARSE_ERROR,
            "Parse error",
            data={"detail": str(exc)[:160]},
        )
    if not isinstance(message, dict):
        return None, error_response(None, INVALID_REQUEST, "Invalid Request")
    return message, None
