"""Startup-bound native AgentX transport. The browser never supplies a destination."""

import json
import os
import re
from http.client import HTTPException

from sobol_agentx import capability_is_read_only, feedback_tool_name
from sobol_agentx.mcp.protocol import TOOL_REPORT_FEEDBACK

from ._http import loopback_origin, strict_json

DEFAULT_TOKEN_ENV = "AGENTX_LIVE_CONTROL_TOKEN"

NATIVE = "LIVE_NATIVE_AGENTX"
PROMPT_FIELDS = ("onboarding_prompts", "entry_prompts", "standalone_agent_profile")
DISPLAY_TEXT_FIELDS = ("display_name", "product_id")
DISPLAY_MAP_FIELDS = ("observation_labels", "ui_labels")
UNAVAILABLE = {
    "ok": False,
    "status": 503,
    "code": "BACKEND_UNAVAILABLE",
    "provenance": "DEGRADED_UNKNOWN",
    "mode": "DEGRADED_UNKNOWN",
}


class BackendUnavailable(Exception):
    """No usable native response. Never forward the underlying transport error."""


def _valid_label_map(value, max_len):
    return (
        isinstance(value, dict)
        and len(value) <= 64
        and all(
            isinstance(k, str)
            and 0 < len(k) <= 100
            and isinstance(v, str)
            and len(v) <= max_len
            for k, v in value.items()
        )
    )


class RemoteAgentXMcpClient:
    """Stateless client for a trusted local AgentX service."""

    def __init__(
        self,
        base_url,
        *,
        token_env=DEFAULT_TOKEN_ENV,
        route_prefix="/v1/agentx/",
        product_id=None,
        display_name=None,
    ):
        self._connection, self._host, self._port = loopback_origin(base_url)
        if not isinstance(token_env, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", token_env):
            raise ValueError("Invalid token environment variable name")
        if (
            not isinstance(route_prefix, str)
            or not re.fullmatch(r"/[A-Za-z0-9_/-]*", route_prefix)
            or "//" in route_prefix
        ):
            raise ValueError("Invalid route prefix")
        self._token_env = token_env
        self._token = os.environ.get(token_env, "")
        self._route_prefix = route_prefix if route_prefix.endswith("/") else route_prefix + "/"
        self.product_id = product_id
        self.display_name = display_name

    def check_public(self, value):
        # Exclude reflected credentials, including JSON escapes and object keys.
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        if self._token and json.dumps(self._token)[1:-1].encode() in encoded:
            raise BackendUnavailable

    def _request(self, route, payload=None):
        if not re.fullmatch(r"[!-~]+", self._token):
            raise BackendUnavailable
        # HTTPConnection connects to a numeric address, ignores proxy settings
        # and never follows a redirect. Do not copy any browser headers.
        conn = self._connection(self._host, self._port, timeout=5)
        headers = {"Authorization": "Bearer " + self._token, "Accept": "application/json"}
        try:
            body = None
            if payload is not None:
                body = json.dumps(payload, allow_nan=False, ensure_ascii=False).encode()
                headers["Content-Type"] = "application/json"
            conn.request(
                "GET" if body is None else "POST", self._route_prefix + route, body, headers
            )
            response = conn.getresponse()
            if not 200 <= response.status < 300 and not (
                route == "feedback" and response.status in (403, 422, 429, 503)
            ):
                raise BackendUnavailable
            raw = response.read(262145)
            if len(raw) > 262144:
                raise BackendUnavailable
            data = strict_json(raw)
            self.check_public(data)
            if response.status >= 400 and not (isinstance(data, dict) and data.get("ok") is False):
                raise BackendUnavailable
            return data
        except (HTTPException, OSError, ValueError, RecursionError):
            raise BackendUnavailable from None
        finally:
            conn.close()

    def _rpc(self, method, params):
        reply = self._request(
            "mcp", {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        )
        if (
            not isinstance(reply, dict)
            or reply.get("jsonrpc") != "2.0"
            or type(reply.get("id")) is not int
            or reply["id"] != 1
            or "error" in reply
            or not isinstance(reply.get("result"), dict)
        ):
            raise BackendUnavailable
        return reply["result"]

    def list_tools(self):
        tools = self._rpc("tools/list", {}).get("tools")
        if not isinstance(tools, list) or not all(
            isinstance(t, dict) and isinstance(t.get("name"), str) for t in tools
        ):
            raise BackendUnavailable
        return tools

    def contract(self):
        contract = self._request("contract?detail=full")
        listing = self._request("scenarios")
        try:
            rows = listing["scenarios"] if isinstance(listing, dict) else listing
            details = {s["id"]: s for s in contract["scenarios"]}
            if (
                contract["contract_version"] != 2
                or not isinstance(rows, list)
                or not rows
                or not isinstance(contract.get("value"), dict)
                or not isinstance(contract.get("verification"), dict)
                or not isinstance(contract.get("capabilities"), list)
                or not all(
                    isinstance(c, dict) and isinstance(c.get("name"), str)
                    for c in contract["capabilities"]
                )
                or not isinstance(contract.get("feedback", {}), dict)
                or (
                    "auto_report_on_run" in contract.get("feedback", {})
                    and type(contract["feedback"]["auto_report_on_run"]) is not bool
                )
                or any(
                    contract.get(key) is not None and not isinstance(contract[key], dict)
                    for key in PROMPT_FIELDS
                )
                or any(
                    contract.get(key) is not None
                    and (not isinstance(contract[key], str) or len(contract[key]) > 200)
                    for key in DISPLAY_TEXT_FIELDS
                )
                or any(
                    contract.get(key) is not None
                    and not _valid_label_map(contract[key], 400 if key == "ui_labels" else 200)
                    for key in DISPLAY_MAP_FIELDS
                )
            ):
                raise BackendUnavailable
            for cap in contract["capabilities"]:
                capability_is_read_only(cap)
            if contract.get("feedback"):
                feedback_tool_name(contract["feedback"], TOOL_REPORT_FEEDBACK)
            stories = []
            for row in rows:
                story = details.get(row["id"], {}) | row
                if story["status"] not in ("supported", "gated", "unsupported"):
                    raise BackendUnavailable
                stories.append(story)
            if isinstance(listing, dict) and listing.get("provenance") == "DEGRADED_UNKNOWN":
                contract["provenance"] = "DEGRADED_UNKNOWN"
            return contract | {"scenarios": stories}
        except (KeyError, TypeError, ValueError):
            raise BackendUnavailable from None

    def call_tool(self, name, arguments=None):
        try:
            if name == TOOL_REPORT_FEEDBACK:
                receipt = self._request("feedback", arguments or {})
                if not isinstance(receipt, dict) or not (
                    receipt.get("receipt_id") or receipt.get("ok") is False
                ):
                    raise BackendUnavailable
                if "ok" not in receipt:
                    receipt["ok"] = bool(receipt.get("recorded") or receipt.get("deduplicated"))
                return {"structuredContent": receipt, "isError": receipt.get("ok") is False}
            result = self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
            if (
                not isinstance(result.get("structuredContent"), dict)
                or type(result.get("isError")) is not bool
            ):
                raise BackendUnavailable
            return result
        except BackendUnavailable:
            return {"structuredContent": UNAVAILABLE.copy(), "isError": True}
