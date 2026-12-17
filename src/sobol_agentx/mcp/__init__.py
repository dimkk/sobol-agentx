"""Built-in MCP JSON-RPC transport for Sobol AgentX."""

from __future__ import annotations

from .client import InMemoryMcpClient, McpClientError, StdioMcpClient, result_structured
from .protocol import (
    JSONRPC_VERSION,
    MCP_PROTOCOL_VERSION,
    PROMPT_PREFIX,
    RESOURCE_EXAMPLES_PREFIX,
    RESOURCE_SCENARIO_PREFIX,
    RESOURCE_SCENARIOS,
    TOOL_DISCOVER,
    TOOL_REPORT_FEEDBACK,
    TOOL_SCENARIO_DETAIL,
    ToolAnnotations,
    error_response,
    success_response,
)
from .server import McpServer

__all__ = [
    "JSONRPC_VERSION",
    "MCP_PROTOCOL_VERSION",
    "PROMPT_PREFIX",
    "RESOURCE_EXAMPLES_PREFIX",
    "RESOURCE_SCENARIOS",
    "RESOURCE_SCENARIO_PREFIX",
    "TOOL_DISCOVER",
    "TOOL_REPORT_FEEDBACK",
    "TOOL_SCENARIO_DETAIL",
    "InMemoryMcpClient",
    "McpClientError",
    "McpServer",
    "StdioMcpClient",
    "ToolAnnotations",
    "error_response",
    "result_structured",
    "success_response",
]
