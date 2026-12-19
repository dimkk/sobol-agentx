"""Startup-bound native AgentX transport. The browser never supplies a destination."""

import json
import os
import re
from http.client import HTTPException

from examples.adapters.backends import loopback_origin, strict_json
from sobol_agentx.mcp.protocol import TOOL_REPORT_FEEDBACK

NATIVE = "LIVE_NATIVE_AGENTX"
PROMPT_FIELDS = ("onboarding_prompts", "entry_prompts", "standalone_agent_profile")
UNAVAILABLE = {
    "ok": False,
    "status": 503,
    "code": "BACKEND_UNAVAILABLE",
    "provenance": "DEGRADED_UNKNOWN",
    "mode": "DEGRADED_UNKNOWN",
}


class BackendUnavailable(Exception):
    """No usable native response. Never forward the underlying transport error."""


class RemoteAgentXMcpClient:
    """Stateless client for a trusted local AgentX service."""

    def __init__(self, base_url):
        self._connection, self._host, self._port = loopback_origin(base_url)
        self._token = os.environ.get("SHADOWPACER_CONTROL_TOKEN", "")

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
            conn.request("GET" if body is None else "POST", "/v1/agentx/" + route, body, headers)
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
                or any(
                    contract.get(key) is not None and not isinstance(contract[key], dict)
                    for key in PROMPT_FIELDS
                )
            ):
                raise BackendUnavailable
            stories = []
            for row in rows:
                story = details.get(row["id"], {}) | row
                if story["status"] not in ("supported", "gated", "unsupported"):
                    raise BackendUnavailable
                stories.append(story)
            if isinstance(listing, dict) and listing.get("provenance") == "DEGRADED_UNKNOWN":
                contract["provenance"] = "DEGRADED_UNKNOWN"
            return contract | {"scenarios": stories}
        except (KeyError, TypeError):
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
