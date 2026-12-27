"""Live-registry Explorer conformance for a generic loopback live product.

The loopback backend exercises the existing ``--registry-file`` ``"type": "live"``
path with Bearer token auth resolved from ``<token_env>_FILE``. It is intentionally
product-neutral: no vendor URL, flag, or credential is hardcoded.
"""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from copy import deepcopy
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator
from playground.remote import NATIVE
from playground.server import serve

from sobol_agentx import load_bundled_schema, validate_document
from sobol_agentx.mcp.protocol import TOOL_DISCOVER, TOOL_REPORT_FEEDBACK, TOOL_SCENARIO_DETAIL
from tests.test_l1_schemas import POSITIVE
from tests.test_runtime_evidence import event as make_telemetry_event

TOKEN = "loopback-live-conformance-token-0123456789"
TOKEN_ENV = "AGENTX_LIVE_CONFORMANCE_TOKEN"
PRODUCT_ID = "live_loopback"
CONTRACT_SCHEMA = "agentx-contract.v2"
ERROR_SCHEMA = "error-envelope"
CANONICAL_CATEGORIES = [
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


def _story():
    return {
        "id": "check_health",
        "title": "Check loopback health",
        "kind": "technical_operation",
        "status": "supported",
        "callable_tools": ["catalog_status"],
        "examples": [
            {"title": "Read loopback status", "input": {"tool": "catalog_status"}}
        ],
    }


def _contract():
    contract = deepcopy(POSITIVE[CONTRACT_SCHEMA])
    contract["provenance"] = "LIVE"
    contract["product"] = "live-loopback"
    contract["summary"] = "Generic loopback live product"
    contract["scenarios"] = [_story()]
    contract["feedback"] = {
        "enabled": True,
        "tool_name": TOOL_REPORT_FEEDBACK,
        "action": TOOL_REPORT_FEEDBACK,
        "auto_report_on_run": False,
        "categories": list(CANONICAL_CATEGORIES),
    }
    return contract


CONTRACT = _contract()
TELEMETRY_EVENTS = [make_telemetry_event("live-loopback").to_dict()]
SCENARIOS = [{"id": "check_health", "title": "Check loopback health", "status": "supported"}]
TOOLS = [
    {"name": TOOL_DISCOVER, "description": "Discover scenarios", "inputSchema": {"type": "object"}},
    {
        "name": TOOL_SCENARIO_DETAIL,
        "description": "Read scenario detail",
        "inputSchema": {
            "type": "object",
            "properties": {"scenario_id": {"type": "string"}},
            "required": ["scenario_id"],
        },
    },
    {
        "name": TOOL_REPORT_FEEDBACK,
        "description": "Record product feedback",
        "inputSchema": {"type": "object"},
    },
    {"name": "catalog_status", "description": "Read loopback status", "inputSchema": {"type": "object"}},
]
DISCOVER_RESULT = {
    "summary": CONTRACT["summary"],
    "contract_version": 2,
    "provenance": "LIVE",
    "product": CONTRACT["product"],
    "value": CONTRACT["value"],
    "scenarios": SCENARIOS,
    "capabilities": CONTRACT["capabilities"],
    "constraints": CONTRACT["constraints"],
    "verification": CONTRACT["verification"],
    "feedback": CONTRACT["feedback"],
    "telemetry_events": TELEMETRY_EVENTS,
}
SCENARIO_DETAIL_RESULT = {
    "product_id": CONTRACT["product"],
    "scenario": _story(),
    "capabilities": CONTRACT["capabilities"],
    "tools": [TOOLS[-1]],
}


def _error_envelope(code="E_UNAUTHORIZED", field_path="/authorization"):
    return {
        "version": 1,
        "code": code,
        "message": "Request could not be processed.",
        "retryable": False,
        "errors": [
            {
                "code": code,
                "field_path": field_path,
                "message": "A valid Bearer token is required.",
                "retryable": False,
            }
        ],
        "truncated": False,
        "total": 1,
    }


class _LoopbackHandler(BaseHTTPRequestHandler):
    server_version = "AgentXLoopback/1"
    token = TOKEN

    def log_message(self, format, *args):  # noqa: A002 - silence test server logs
        return

    def _send(self, status, payload, content_type="application/json"):
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self):
        return self.headers.get("Authorization", "") == f"Bearer {self.token}"

    def _require_auth(self):
        if not self._authorized():
            self._send(401, _error_envelope(), "application/problem+json")
            return False
        return True

    def _rpc(self, payload):
        request_id = payload.get("id")
        method = payload.get("method")
        if method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            params = payload.get("params") or {}
            name = params.get("name")
            if name == TOOL_DISCOVER:
                content = DISCOVER_RESULT
            elif name == TOOL_SCENARIO_DETAIL:
                content = SCENARIO_DETAIL_RESULT
            elif name == TOOL_REPORT_FEEDBACK:
                content = _receipt()
            else:
                self._send(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "error": {"code": -32601, "message": "Unknown tool"},
                    },
                )
                return
            result = {"structuredContent": content, "isError": False}
        elif method == "prompts/list":
            result = {
                "prompts": [
                    {
                        "name": "agentx_scenario_check_health",
                        "description": "Prompt for check_health",
                        "arguments": [],
                    }
                ]
            }
        elif method == "prompts/get":
            result = {
                "description": "Run check_health",
                "messages": [
                    {
                        "role": "user",
                        "content": {"type": "text", "text": "Check loopback health"},
                    }
                ],
            }
        else:
            self._send(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32601, "message": "Method not found"},
                },
            )
            return
        self._send(200, {"jsonrpc": "2.0", "id": request_id, "result": result})

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler API
        if not self._require_auth():
            return
        path = urlsplit(self.path).path
        if path == "/v1/agentx/contract":
            self._send(200, CONTRACT)
        elif path == "/v1/agentx/scenarios":
            self._send(200, {"scenarios": SCENARIOS})
        else:
            self._send(404, _error_envelope("E_NOT_FOUND", urlsplit(self.path).path), "application/problem+json")

    def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler API
        if not self._require_auth():
            return
        path = urlsplit(self.path).path
        length = int(self.headers.get("Content-Length", "0") or "0")
        payload = json.loads(self.rfile.read(length) or b"{}")
        if path == "/v1/agentx/mcp":
            self._rpc(payload)
        elif path == "/v1/agentx/feedback":
            category = payload.get("category")
            summary = payload.get("summary")
            if category not in CANONICAL_CATEGORIES or not isinstance(summary, str) or not summary:
                self._send(
                    422,
                    _error_envelope("E_FEEDBACK_INVALID", "/feedback"),
                    "application/problem+json",
                )
                return
            self._send(200, _receipt())
        else:
            self._send(404, _error_envelope("E_NOT_FOUND", path), "application/problem+json")


def _receipt():
    return {
        "receipt_id": "rcpt-live-loopback-001",
        "recorded": True,
        "deduplicated": False,
        "sink": "loopback_memory",
    }


@contextmanager
def _loopback_backend():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _LoopbackHandler)
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@contextmanager
def _running_explorer(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def _explorer_request(server, path, body=None, status=200):
    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    headers = {"Content-Type": "application/json", "X-AgentX-Token": server.session_token}
    try:
        conn.request(
            "GET" if body is None else "POST",
            path,
            None if body is None else json.dumps(body),
            headers,
        )
        response = conn.getresponse()
        assert response.status == status, response.read()
        return json.loads(response.read())
    finally:
        conn.close()


def _upstream_request(port, method, path, body=None, token=TOKEN):
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Accept": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    raw = None
    if body is not None:
        raw = json.dumps(body)
        headers["Content-Type"] = "application/json"
    try:
        conn.request(method, path, raw, headers)
        response = conn.getresponse()
        return response.status, response.getheader("Content-Type"), response.read()
    finally:
        conn.close()


def test_loopback_contract_validates_against_tightened_schema():
    schema = load_bundled_schema(CONTRACT_SCHEMA)
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(CONTRACT)
    assert not validate_document(CONTRACT, CONTRACT_SCHEMA).errors
    assert CONTRACT["feedback"]["tool_name"] == TOOL_REPORT_FEEDBACK
    assert TELEMETRY_EVENTS[0]["event_version"] == 2
    assert not validate_document(TELEMETRY_EVENTS[0], "telemetry-event").errors


def test_live_registry_full_explorer_conformance(tmp_path, monkeypatch):
    token_file = tmp_path / "upstream-token.txt"
    token_file.write_text(TOKEN, encoding="utf-8")
    monkeypatch.setenv(f"{TOKEN_ENV}_FILE", str(token_file))
    monkeypatch.delenv(TOKEN_ENV, raising=False)

    with _loopback_backend() as backend:
        port = backend.server_port
        registry_file = tmp_path / "registry.json"
        registry_file.write_text(
            json.dumps(
                {
                    "products": [
                        {
                            "type": "live",
                            "id": PRODUCT_ID,
                            "url": f"http://127.0.0.1:{port}",
                            "token_env": TOKEN_ENV,
                            "display_name": "Loopback Live Product",
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        with _running_explorer(
            serve(
                host="127.0.0.1",
                port=0,
                registry_file=registry_file,
                api_token="explorer-conformance-token-0123456789",
            )
        ) as server:
            rows = {row["id"]: row for row in _explorer_request(server, "/api/products")}
            row = rows[PRODUCT_ID]
            assert row["registration_mode"] == NATIVE
            assert row["mode"] == NATIVE
            assert row["origin"] == "registry_live"
            assert row["last_discovery_mode"] == NATIVE

            discovered = _explorer_request(server, f"/api/products/{PRODUCT_ID}/discover")
            agentx = discovered["agentx"]
            assert agentx["provenance"] == "LIVE"
            assert agentx["mode"] == NATIVE
            assert agentx["origin"] == "registry_live"
            assert agentx["feedback"]["enabled"] is True
            assert agentx["feedback"]["tool_name"] == TOOL_REPORT_FEEDBACK

            receipt = _explorer_request(
                server,
                f"/api/products/{PRODUCT_ID}/feedback",
                {"category": "bug", "summary": "Loopback conformance feedback"},
            )
            assert receipt["receipt_id"] == "rcpt-live-loopback-001"
            assert receipt["recorded"] is True
            assert receipt["sink"] == "loopback_memory"

        # Direct MCP surface: discovery, scenario detail, report_feedback, prompts.
        status, _, raw = _upstream_request(
            port, "POST", "/v1/agentx/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        )
        assert status == 200
        listed = json.loads(raw)["result"]["tools"]
        assert {TOOL_DISCOVER, TOOL_SCENARIO_DETAIL, TOOL_REPORT_FEEDBACK} <= {
            tool["name"] for tool in listed
        }
        for call_id, (name, arguments) in enumerate(
            [
                (TOOL_DISCOVER, {}),
                (TOOL_SCENARIO_DETAIL, {"scenario_id": "check_health"}),
                (TOOL_REPORT_FEEDBACK, {"category": "bug", "summary": "Check"}),
            ],
            start=2,
        ):
            status, _, raw = _upstream_request(
                port,
                "POST",
                "/v1/agentx/mcp",
                {
                    "jsonrpc": "2.0",
                    "id": call_id,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": arguments},
                },
            )
            assert status == 200
            reply = json.loads(raw)
            assert reply["result"]["isError"] is False
            if name == TOOL_REPORT_FEEDBACK:
                assert reply["result"]["structuredContent"]["receipt_id"]
            elif name == TOOL_DISCOVER:
                events = reply["result"]["structuredContent"]["telemetry_events"]
                assert events[0]["event_version"] == 2
                assert not validate_document(events[0], "telemetry-event").errors
            else:
                assert reply["result"]["structuredContent"]
        status, _, raw = _upstream_request(
            port, "POST", "/v1/agentx/mcp", {"jsonrpc": "2.0", "id": 9, "method": "prompts/list"}
        )
        assert status == 200
        prompts = json.loads(raw)["result"]["prompts"]
        assert prompts[0]["name"] == "agentx_scenario_check_health"

        # Failure path: missing Bearer token returns a schema-valid RFC 9457 envelope.
        status, content_type, raw = _upstream_request(
            port, "GET", "/v1/agentx/contract?detail=full", token=None
        )
        assert status == 401
        assert content_type.startswith("application/problem+json")
        envelope = json.loads(raw)
        Draft202012Validator(load_bundled_schema(ERROR_SCHEMA)).validate(envelope)
        assert not validate_document(envelope, ERROR_SCHEMA).errors
        assert envelope["code"] == "E_UNAUTHORIZED"
