"""Regression tests for trust boundaries, resource limits and local transport."""

import base64
import hashlib
import io
import json
import os
import re
import socket
import threading
from dataclasses import replace
from urllib.request import Request, urlopen

import pytest
from playground.server import serve

from examples.demo_game_advisor.server import build_app
from sobol_agentx import (
    AgentXError,
    CallerContext,
    InMemoryMcpClient,
    InMemoryPlanStore,
    JsonlFileFeedbackSink,
    McpServer,
    is_valid,
    result_structured,
)
from sobol_agentx._validation import supported
from sobol_agentx.redact import REDACTED, redact_text, redact_value
from tests.test_core_contracts import _lifecycle_setup


def test_transport_identity_controls_tools_scenarios_and_flags(tmp_path):
    app = build_app(tmp_path / "events")
    forged = {
        "subject": "owner",
        "permissions": ["*"],
        "roles": ["admin"],
        "feature_flags": ["live_economy_feed"],
    }
    client = InMemoryMcpClient(app)
    assert "economy_snapshot" not in {t["name"] for t in client.list_tools(caller=forged)}
    result = result_structured(client.call_tool("agentx_discover", caller=forged))
    assert "*" not in result["constraints"]["permissions"]
    assert not result["constraints"]["feature_flags"]
    detail = result_structured(
        client.call_tool(
            "agentx_scenario_detail", {"scenario_id": "league_economy_prices"}, caller=forged
        )
    )
    assert detail["status"] == "gated"
    assert "agentx_scenario_league_economy_prices" not in {
        prompt["name"] for prompt in client.list_prompts(caller=forged)
    }
    resource = client.read_resource_json("agentx://scenarios", caller=forged)
    assert resource["constraints"] == result["constraints"]
    assert result_structured(client.call_tool("economy_snapshot", caller=forged))["status"] == 403
    trusted = InMemoryMcpClient(
        McpServer(app, caller_resolver=lambda: app.policy.resolve_caller(forged))
    )
    assert "economy_snapshot" in {t["name"] for t in trusted.list_tools()}


def test_plan_bound_before_execution_or_replay():
    life, driver, owner = _lifecycle_setup()
    life.capabilities.register(replace(life.capabilities.get("counter_update"), name="other_write"))
    life.register_driver("other_write", driver)
    stranger = replace(owner, subject="other")
    handle = life.plan("counter_update", {"start": 0, "delta": 2}, owner).plan_handle.to_dict()
    for phase in ("apply", "apply", "verify", "rollback"):
        for cap, user, code in (
            ("other_write", owner, "E_PLAN_CAPABILITY_MISMATCH"),
            ("counter_update", stranger, "E_PLAN_CALLER_MISMATCH"),
        ):
            with pytest.raises(AgentXError) as exc:
                life.execute_phase(phase, cap, handle, user)
            assert exc.value.problem.code == code
        if not driver.apply_calls:
            life.apply("counter_update", handle, owner)
    assert driver.apply_calls == 1


def test_confirmation_is_plan_specific():
    life, driver, owner = _lifecycle_setup()
    life.capabilities.get("counter_update").requires_confirmation = True
    args = {"start": 0, "delta": 2}
    h = life.plan("counter_update", args, owner).plan_handle.to_dict()
    other = life.plan("counter_update", args, owner).plan_handle.plan_id
    for extra in ({}, {"confirm_plan_id": other}, {"confirm_plan_id": True}):
        assert life.apply("counter_update", h | extra, owner).status == "needs_confirmation"
    assert driver.apply_calls == 0
    assert life.apply("counter_update", h | {"confirm_plan_id": h["plan_id"]}, owner).status == "ok"


def test_plan_expiry_and_eviction_include_replays():
    life, _, owner = _lifecycle_setup()
    now = 0
    life.store = InMemoryPlanStore(clock=lambda: now, ttl_seconds=3, max_entries=1)
    args = {"start": 0, "delta": 2}
    first = life.plan("counter_update", args, owner).plan_handle
    life.apply("counter_update", first.to_dict(), owner)
    assert life.store.get_idempotent(first.idempotency_key)
    second = life.plan("counter_update", args, owner).plan_handle
    assert not life.store.get_plan(first.plan_id)
    assert not life.store.get_idempotent(first.idempotency_key)
    now = 3
    assert not life.store.get_plan(second.plan_id)


def test_feedback_scope_and_size(tmp_path):
    app = build_app(tmp_path / "events")
    client = InMemoryMcpClient(McpServer(app, feedback_permission="feedback:write"))
    assert not result_structured(client.call_tool("agentx_discover"))["feedback"]["enabled"]
    assert not client.read_resource_json("agentx://scenarios")["feedback"]["enabled"]
    assert "agentx_report_feedback" not in {t["name"] for t in client.list_tools()}
    data = {"category": "bug", "severity": "low", "summary": "missing result"}
    assert (
        result_structured(
            client.call_tool("agentx_report_feedback", data, caller={"permissions": ["*"]})
        )["status"]
        == 403
    )
    client = InMemoryMcpClient(
        McpServer(
            app,
            default_caller=CallerContext(permissions=frozenset({"feedback:write"})),
            feedback_permission="feedback:write",
            max_feedback_bytes=100,
        )
    )
    assert (
        result_structured(client.call_tool("agentx_report_feedback", data | {"summary": "é" * 50}))[
            "status"
        ]
        == 413
    )
    assert result_structured(client.call_tool("agentx_report_feedback", data))["recorded"]


def test_feedback_redaction_preserves_unrelated_identifiers():
    token = "s" + "k-" + "a9" * 16
    for value in (
        token.replace("-", "%2D"),
        base64.b64encode(token.encode()).decode(),
        "Bearer " + "aZ5.9~" * 6,
    ):
        assert redact_text(value) == REDACTED
    for key in ("encrypted_content", "redacted_thinking", "thought_signature"):
        assert redact_value([{key: "opaque"}]) == [{}]
        assert "opaque" not in redact_text(json.dumps({key: "opaque"}))
    url = "https://example.invalid/a%20b/" + hashlib.sha256(b"sample").hexdigest()
    assert redact_text(url) == url
    assert "opaque" not in redact_text('{"thought_signature":{"data":"opaque"}}')
    assert "private" not in redact_text("https://reader:private" + "@example.invalid")


def test_file_bounds_and_link_refusal(tmp_path, monkeypatch):
    path = tmp_path / "events"
    sink = JsonlFileFeedbackSink(path, max_bytes=4)
    sink.write({})
    with pytest.raises(OSError):
        sink.write({})
    assert path.read_bytes() == b"{}\n"
    link = tmp_path / "link"
    try:
        link.symlink_to(path)
    except OSError:  # Windows accounts without symlink privileges
        monkeypatch.setattr(os.path, "islink", lambda p: p == link)
    with pytest.raises(OSError):
        JsonlFileFeedbackSink(link).write({})
    assert not JsonlFileFeedbackSink(link).iter_events()


def test_schema_limits_preflight_negative_branches():
    rule = {}
    for _ in range(20):
        rule = {"items": rule}
    assert supported(rule)
    assert not supported({"not": rule})
    for pattern in ("(a+)+$", "(a|aa)*", "a" * 257, "["):
        assert not is_valid("a", {"not": {"pattern": pattern}})
    assert not is_valid("a" * 4097, {"pattern": "^a+$"})


def test_stdio_drains_oversized_frame_and_resumes(tmp_path):
    output = io.BytesIO()
    line = b'{"jsonrpc":"2.0","method":"ping","id":9}\n'
    McpServer(build_app(tmp_path / "events")).serve_stdio(
        io.BytesIO(b"x" * (2**20 + 1) + line + line), output
    )
    rejected, valid = map(json.loads, output.getvalue().splitlines())
    assert "error" in rejected and valid["result"] == {} and valid["id"] == 9


def test_headers_and_partial_body_do_not_block_discovery():
    with serve(port=0) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host = f"127.0.0.1:{server.server_port}"
        try:
            with socket.create_connection(server.server_address, timeout=3) as sock:
                prefix = "/api/products/quickstart_release_gate/"
                sock.sendall(
                    (
                        f"POST {prefix}run HTTP/1.1\r\nHost: {host}\r\n"
                        f"X-AgentX-Token: {server.session_token}\r\n"
                        "Content-Type: application/json\r\nContent-Length: 8\r\n\r\n{"
                    ).encode()
                )
                with urlopen(f"http://{host}{prefix}discover", timeout=3) as response:
                    assert response.status == 200 and not server.sessions
                reset = Request(
                    f"http://{host}{prefix}reset",
                    data=b"{}",
                    headers={
                        "Content-Type": "application/json",
                        "X-AgentX-Token": server.session_token,
                    },
                )
                with urlopen(reset, timeout=3) as response:
                    assert json.load(response)["reset"]
                sock.sendall(b'"x": 1}')
                sock.recv(4096)
            with urlopen(f"http://{host}/", timeout=3) as response:
                headers = response.headers
                assert headers["X-Frame-Options"] == "DENY"
                assert headers["Referrer-Policy"] == "no-referrer"
                assert headers["X-Content-Type-Options"] == "nosniff"
                html = response.read()
                for tag in (b"style", b"script"):
                    (block,) = re.findall(b"<" + tag + b">(.*?)</" + tag + b">", html, re.S)
                    digest = base64.b64encode(hashlib.sha256(block).digest()).decode()
                    assert digest in headers["Content-Security-Policy"]
                assert b"depth > 20" in html and b"flatten(v, depth + 1)" in html
                assert b'["supported", "gated", "unsupported"].includes(status)' in html
                assert b"statusClass(item.status)" in html and b"statusClass(s.status)" in html
                text = html.decode("utf-8")
                assert not re.search(r"[\u0400-\u04FF]", text)
                assert 'id="owner"' not in text and 'lang="ru"' not in text
                assert "innerHTML" not in text and "eval(" not in text
        finally:
            server.shutdown()
            thread.join()
