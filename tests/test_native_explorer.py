"""Offline checks for the optional native Explorer product."""

import hashlib
import json
import os
import secrets
import subprocess
import sys
import threading
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from playground.discovery import ROOT as REPO
from playground.discovery import Probe, discover
from playground.remote import BackendUnavailable, RemoteAgentXMcpClient
from playground.runner import acceptance_checks, native_checks, run
from playground.server import (
    LiveProductSpec,
    parse_live_product_arg,
    parse_live_products_env,
    serve,
)

from sobol_agentx.mcp.protocol import TOOL_DISCOVER, TOOL_REPORT_FEEDBACK

BASE = "/api/products/shadowpacer_live/"
ROOT = "/v1/agentx/"
TOKEN_ENV = "SHADOWPACER_CONTROL_TOKEN"


@contextmanager
def running(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def request(server, path, body=None, status=200):
    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    headers = {"Content-Type": "application/json"}
    if body is not None:
        headers["X-AgentX-Token"] = server.session_token
    try:
        conn.request(
            "GET" if body is None else "POST",
            path,
            None if body is None else json.dumps(body),
            headers,
        )
        response = conn.getresponse()
        assert response.status == status
        raw = response.read()
        return json.loads(raw) if path.startswith("/api") else raw.decode()
    finally:
        conn.close()


@pytest.fixture
def backend(monkeypatch):
    credential = secrets.token_hex()
    monkeypatch.setenv(TOKEN_ENV, credential)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            path = self.path.removeprefix(ROOT)
            payload = (
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.command == "POST"
                else None
            )
            self.server.calls.append((self.command, path, payload))
            if self.headers.get("Authorization") != "Bearer " + credential:
                self.send_error(401)
                return
            status, body = self.server.override or (200, self.respond(path, payload))
            self.send_response(status)
            if status == 307:
                self.send_header("Location", ROOT + "redirect")
            self.end_headers()
            self.wfile.write(body if isinstance(body, bytes) else json.dumps(body).encode())

        do_POST = do_GET

        def respond(self, path, payload):
            if path == "contract?detail=full":
                return self.server.contract
            if path == "scenarios":
                return {"scenarios": self.server.rows}
            if path == "feedback":
                return self.server.receipt | {"provenance": "LIVE"}
            assert path == "mcp" and payload["jsonrpc"] == "2.0"
            if payload["method"] == "tools/list":
                value = {"tools": self.server.tools}
            else:
                assert payload["method"] == "tools/call"
                value = {
                    "structuredContent": self.server.result,
                    "isError": not self.server.result["ok"],
                }
            return {"jsonrpc": "2.0", "id": payload["id"], "result": value}

    with running(ThreadingHTTPServer(("127.0.0.1", 0), Handler)) as server:
        server.url = f"http://localhost:{server.server_port}"
        server.calls = []
        server.override = None
        server.rows = [
            {
                "id": f"SP-{i:02}",
                "number": f"{i:02}",
                "status": "gated" if i in (8, 9) else "supported",
                "question": f"Question {i}?",
                "consumer": "Reader",
                "expected_outcome": "Observation",
                "user_value": "Decide",
                "pacer_boundary": "Owner chooses",
                "honest_limitations": ["Partial"],
                "data_mode": "GATED_WRITE_SCOPE" if i in (8, 9) else "LIVE",
                "callable_tools": ["observe"],
            }
            for i in range(1, 11)
        ] + [
            {
                "id": "outside",
                "status": "unsupported",
                "question": "Outside?",
                "data_mode": "LIMITATION",
            }
        ]
        example = {
            "tool_name": "observe",
            "arguments": {"window": 1},
            "checks": [
                "read_only=true",
                "zero_substitution=true",
                "accepted_inferred_from_http_status=false",
            ],
        }
        server.contract = {
            "contract_version": 2,
            "onboarding_prompts": {
                "without_matryoshka": {
                    "variant": "entry_without_matryoshka",
                    "prompt": "  A\n</pre><script>example()</script> & <tag>\n",
                },
                "with_matryoshka": {"variant": "entry_with_matryoshka", "prompt": "B\nC"},
            },
            "standalone_agent_profile": {
                "requires_matryoshka": False,
                "deterministic_immunity_equivalent": False,
                "enforced_in_product_code": ["Example constraint"],
                "system_prompt": "First line.\n<example> & second line.",
            },
            "provenance": "LIVE",
            "value": {
                "audience": "Reader",
                "outcome": "Decide",
                "why": "Measure",
                "not_for": "Schedule",
            },
            "capabilities": [{"name": "observe", "read_only": True}],
            "constraints": {"limitations": ["Partial"]},
            "verification": {"question": "Known?", "acceptance_criteria": ["Measure"]},
            "feedback": {"enabled": True, "tool_name": TOOL_REPORT_FEEDBACK},
            "scenarios": [
                {
                    "id": s["id"],
                    "technical_details": {"examples": [example], "counterexamples": [example]},
                }
                for s in server.rows[:-1]
            ],
        }
        server.tools = [
            {"name": "observe", "inputSchema": {"type": "object"}},
            {
                "name": TOOL_REPORT_FEEDBACK,
                "inputSchema": {
                    "properties": {"category": {"enum": ["bug"]}, "severity": {"enum": ["low"]}}
                },
            },
        ]
        server.receipt = {"receipt_id": "example-42", "recorded": True, "sink": "sqlite_audit"}
        server.result = {
            "ok": True,
            "provenance": "LIVE",
            "data": {
                "read_only": True,
                "zero_substitution": True,
                "accepted_inferred_from_http_status": False,
            },
        }
        server.credential = credential
        yield server


@pytest.mark.parametrize(
    "origin",
    [
        "http://example.invalid:80",
        "http://127.0.0.2:1",
        "http://localhost",
        "http://127.1:8080",
        "http://127.0.0.1:0",
        "http://localhost:65536",
        "http://user@localhost:80",
        "http://localhost:80/x",
        "http://localhost:80?dest=x",
        "http://localhost:80#x",
        "http://[::1%25zone]:1",
        "http://localhost:80\n",
        "file:///localhost:80",
    ],
)
def test_reject_ambiguous_origins(origin):
    with pytest.raises(ValueError):
        RemoteAgentXMcpClient(origin)


def test_pinned_origin_and_credentials(backend, monkeypatch):
    RemoteAgentXMcpClient("https://[::1]:443/")
    client = RemoteAgentXMcpClient(backend.url, token_env=TOKEN_ENV)
    monkeypatch.delenv(TOKEN_ENV)
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    assert client.list_tools() == backend.tools
    with pytest.raises(BackendUnavailable):
        discover(RemoteAgentXMcpClient(backend.url, token_env=TOKEN_ENV))
    assert len(backend.calls) == 1


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (307, b"{}"),
        (401, b"{}"),
        (200, b'{"n":1,"n":2}'),
        (200, b'{"n":NaN}'),
        (200, b'{"n":1e999}'),
        (200, b'{"n":Infinity}'),
        (200, b'{"n":"\xff"}'),
        pytest.param(200, b"{}" + b" " * 262143, id="oversized_ws"),
    ],
)
def test_reject_redirects_and_invalid_native_json(backend, status, body):
    backend.override = status, body
    probe = Probe(RemoteAgentXMcpClient(backend.url, token_env=TOKEN_ENV))
    result = probe.call("observe", {})
    assert result["code"] == "BACKEND_UNAVAILABLE" and result["status"] == 503
    assert len(backend.calls) == 1


@pytest.mark.parametrize("required", [False, True])
def test_health_is_local_and_secret_free(backend, monkeypatch, required):
    monkeypatch.delenv("AGENTX_EXPLORER_TOKEN", raising=False)
    token = secrets.token_hex(16) if required else None
    with running(
        serve(port=0, shadowpacer_url=backend.url, api_token=token, initial_probe=False)
    ) as server:
        listed = request(server, "/api/products")
        assert (
            next(p for p in listed if p["id"] == "shadowpacer_live")["last_discovery_mode"] is None
        )
        expected = {"status": "ok", "products_count": len(listed), "token_required": required}
        for health in (json.loads(request(server, "/health")), request(server, "/api/health")):
            assert expected.items() <= health.items()
            assert health["state_dir_enabled"] is False
            assert health["degraded_products"] == 0
            assert health["products_by_origin"]["builtin_live"] == 1
            assert server.session_token not in str(health)
        assert not backend.calls


@pytest.mark.parametrize("company, passed", [("Demo Studio", True), ("Other", False)])
def test_plain_company_value(company, passed):
    assert acceptance_checks({"company": company}, ["company = Demo Studio"]) == [
        {"criterion": "company = Demo Studio", "passed": passed}
    ]


def test_typed_acceptance_and_presence():
    data = {"booking_created": False, "scenario_only": True, "days": [], "info": {"x": None}}
    criteria = ["booking_created = False", "scenario_only = True", "days = $present", "info.x=None"]
    assert all(c["passed"] for c in acceptance_checks(data, criteria))
    result = {"ok": True, "provenance": "LIVE", "data": data}
    declared = ["booking_created=false", "scenario_only=true", "days", "info.x=null"]
    checks = native_checks(result, declared, criteria + ["booking_created=true"])
    assert [c["passed"] for c in checks] == [True] * 6 + [False]
    for field in ("missing", "info.x"):
        criterion = f"{field} = $present"
        assert acceptance_checks(data, [criterion]) == [{"criterion": criterion, "passed": False}]


def test_native_scenario_criteria(backend):
    client = RemoteAgentXMcpClient(backend.url, token_env=TOKEN_ENV)
    story = backend.contract["scenarios"][0]
    story["acceptance_criteria"] = ["read_only=true"]
    criteria = ["decision=allow", "stats.count=2"]
    story["technical_details"]["verification"] = {"acceptance_criteria": criteria}
    backend.result["data"].update(decision="allow", stats={"count": 2})
    report = run(client, "SP-01")
    assert report["passed"]
    assert sum(c["criterion"].startswith("read_only") for c in report["checks"]) == 1

    criteria.extend(["missing=false", "decision=deny"])
    report = run(client, "SP-01")
    assert not report["passed"]
    assert [c["passed"] for c in report["checks"][-4:]] == [True, True, False, False]

    criteria[:] = ["decision=allow for clean prompt", "Review the decision"]
    report = run(client, "SP-01")
    assert not report["passed"]
    assert report["checks"][-2:] == [
        {
            "criterion": text,
            "code": "UNVERIFIED_TEXT_CRITERION",
            "status": "unverified",
            "manual_review_required": True,
            "passed": False,
        }
        for text in criteria
    ]


def test_product_contract_and_feedback(backend, capsys):
    with running(serve(port=0, shadowpacer_url=backend.url, initial_probe=False)) as server:
        products = {p["id"]: p["mode"] for p in request(server, "/api/products")}
        assert products["shadowpacer"] == "DETERMINISTIC_SANDBOX"
        assert products["shadowpacer_live"] == "LIVE_NATIVE_AGENTX"
        html = request(server, "/?product=shadowpacer_live")
        assert 'new URLSearchParams(location.search).get("product")' in html
        assert html.index('$("product").value = requested') < html.rindex("await load()")
        assert "Run Live Check" in html and "Technical details" in html
        assert "Refresh Live Data" in html
        assert not backend.calls
        spec = request(server, BASE + "discover")["agentx"]
        assert spec["mode"] == "LIVE_NATIVE_AGENTX"
        assert spec["value"] == backend.contract["value"]
        assert spec["standalone_agent_profile"] == backend.contract["standalone_agent_profile"]
        assert spec["standalone_agent_profile"]["system_prompt"] not in html
        assert spec["onboarding_prompts"] == backend.contract["onboarding_prompts"]
        for item in spec["onboarding_prompts"].values():
            assert item["prompt"] not in html
        assert spec["verification"] == backend.contract["verification"]
        for row, story in zip(backend.rows, spec["scenarios"], strict=True):
            assert row.items() <= story.items()
        assert (
            spec["scenarios"][0]["technical_details"]
            == backend.contract["scenarios"][0]["technical_details"]
        )
        report = request(server, BASE + "run", {"scenario": "SP-01", "arguments": {"window": 2}})
        assert report["passed"] and report["result"] == backend.result
        assert report["receipt"] is None
        assert backend.calls[-1][2]["params"] == {"name": "observe", "arguments": {"window": 2}}
        # Explicit opt-in enables automatic feedback reporting on run.
        backend.contract["feedback"]["auto_report_on_run"] = True
        request(server, BASE + "reset", {})
        opt_in_report = request(
            server, BASE + "run", {"scenario": "SP-01", "arguments": {"window": 2}}
        )
        assert opt_in_report["passed"]
        assert opt_in_report["receipt"]["receipt_id"] == backend.receipt["receipt_id"]
        assert backend.calls[-1][1] == "feedback" and backend.calls[-1][2]["scenario_id"] == "SP-01"
        backend.contract["feedback"]["auto_report_on_run"] = False
        feedback = {
            "category": "bug",
            "summary": "A missing field",
            "severity": "low",
            "scenario_id": "SP-02",
        }
        receipt = request(server, BASE + "feedback", feedback)
        assert backend.receipt.items() <= receipt.items()
        assert backend.calls[-1] == ("POST", "feedback", feedback)
        request(server, BASE + "feedback", feedback | {"url": "http://localhost:1"}, 400)
        request(server, BASE + "run", {"scenario": "SP-01", "caller": {}}, 400)
        assert backend.credential not in str([spec, report, receipt, html, capsys.readouterr()])
        backend.calls.clear()
        assert request(server, BASE + "reset", {}) == {
            "reset": True,
            "mode": "LIVE_READ_ONLY_CACHE_CLEAR",
        }
        assert not backend.calls
        backend.contract["provenance"] = "DEGRADED_UNKNOWN"
        assert request(server, BASE + "discover")["agentx"]["mode"] == "DEGRADED_UNKNOWN"
        backend.calls.clear()
        listed = {p["id"]: p for p in request(server, "/api/products")}
        live = listed["shadowpacer_live"]
        assert live["registration_mode"] == "LIVE_NATIVE_AGENTX"
        assert live["mode"] == live["effective_mode"] == "DEGRADED_UNKNOWN"
        assert live["last_discovery_mode"] == "DEGRADED_UNKNOWN"
        assert request(server, "/api/health")["degraded_products"] == 1
        assert not backend.calls
        backend.contract["provenance"] = "LIVE"
        request(server, BASE + "discover")
        live = next(p for p in request(server, "/api/products") if p["id"] == "shadowpacer_live")
        assert live["mode"] == live["effective_mode"] == live["last_discovery_mode"] == "LIVE_NATIVE_AGENTX"


def test_native_checks_and_no_boundary_invocation(backend):
    client = RemoteAgentXMcpClient(backend.url, token_env=TOKEN_ENV)
    for name in ("SP-08", "SP-09", "outside"):
        report = run(client, name)
        assert report["passed"] and report["receipt"] is None
    assert all(
        method == "GET" or body["method"] == "tools/list" for method, _, body in backend.calls
    )
    backend.result["data"]["accepted_inferred_from_http_status"] = True
    assert not run(client, "SP-01")["passed"]
    backend.result = {"ok": False, "code": "E_INVALID", "recovery_hints": []}
    assert not run(client, "SP-01", counter=True)["passed"]
    backend.result["recovery_hints"] = ["Review input"]
    assert run(client, "SP-01", counter=True)["passed"]
    backend.contract["capabilities"][0]["read_only"] = False
    with pytest.raises(ValueError):
        run(client, "SP-01")
    with pytest.raises(ValueError):
        run(client, "observe", view="baseline")


def test_offline_and_reflection_do_not_leak_or_switch_to_sandbox(backend, capsys):
    with running(serve(port=0, shadowpacer_url=backend.url)) as server:
        backend.override = 503, {"error": backend.credential}
        error = request(server, BASE + "discover", status=503)
        assert error["mode"] == "DEGRADED_UNKNOWN" and error["code"] == "BACKEND_UNAVAILABLE"
        assert "scenarios" not in error
        backend.override = None
        backend.result["data"]["nested"] = [backend.credential]
        failure = request(server, BASE + "run", {"scenario": "SP-01"}, 503)
        assert failure["code"] == "BACKEND_UNAVAILABLE"
        backend.receipt["receipt_id"] = backend.credential
        rejected = request(server, BASE + "feedback", {"summary": "check"}, 503)
        backend.contract["value"]["outcome"] = backend.credential
        request(server, BASE + "reset", {})
        reflected = request(server, BASE + "discover", status=503)
        assert backend.credential not in str(
            [error, failure, rejected, reflected, capsys.readouterr()]
        )
        assert (
            request(server, "/api/products/shadowpacer/discover")["agentx"]["mode"]
            == "DETERMINISTIC_SANDBOX"
        )


def test_opt_in_and_disconnected_backend(monkeypatch):
    with serve(port=0) as unused:
        assert "shadowpacer_live" not in unused.registry
        origin = f"http://127.0.0.1:{unused.server_port}"
    monkeypatch.setenv(TOKEN_ENV, secrets.token_hex())
    with running(serve(port=0, shadowpacer_url=origin)) as server:
        assert request(server, BASE + "discover", status=503)["code"] == "BACKEND_UNAVAILABLE"
        assert request(server, "/api/products")


def test_feedback_duplicate_rejection_and_single_scenario_write(backend):
    feedback = {"category": "bug", "summary": "Report", "severity": "low"}
    backend.rows[9]["callable_tools"] = [TOOL_REPORT_FEEDBACK]
    backend.contract["scenarios"][9]["technical_details"]["examples"] = [
        {"tool_name": TOOL_REPORT_FEEDBACK, "arguments": feedback, "checks": ["result.ok"]}
    ]
    backend.receipt.update(recorded=False, deduplicated=True)
    report = run(RemoteAgentXMcpClient(backend.url, token_env=TOKEN_ENV), "SP-10")
    assert report["passed"] and report["receipt"]["deduplicated"]
    assert [body for _, path, body in backend.calls if path == "feedback"] == [feedback]
    backend.override = 429, {"ok": False, "status": 429, "code": "E_FEEDBACK_RATE_LIMITED"}
    with running(serve(port=0, shadowpacer_url=backend.url)) as server:
        response = request(server, BASE + "feedback", feedback)
        assert not response["ok"] and "receipt_id" not in response
        assert response["code"] == "E_FEEDBACK_RATE_LIMITED"


def test_reject_ambiguous_mcp_even_with_valid_envelope(backend):
    probe = Probe(RemoteAgentXMcpClient(backend.url, token_env=TOKEN_ENV))
    prefix = b'{"jsonrpc":"2.0","id":1,"result":{"isError":false,"structuredContent":{"ok":true,'
    for field in (
        b'"ok":true',
        b'"n":1e999',
        b'"n":NaN',
        b'"n":Infinity',
        b'"x":0' + b" " * 262144,
    ):
        backend.override = 200, prefix + field + b"}}}"
        assert probe.call("observe", {})["code"] == "BACKEND_UNAVAILABLE"


def test_entry_prompt_aliases_and_reflection(backend):
    client = RemoteAgentXMcpClient(backend.url, token_env=TOKEN_ENV)
    del backend.contract["standalone_agent_profile"]
    prompts = backend.contract.pop("onboarding_prompts")
    entries = backend.contract["entry_prompts"] = {
        item["variant"]: item["prompt"] for item in prompts.values()
    }
    spec = discover(client)
    assert spec["entry_prompts"] == entries
    assert "standalone_agent_profile" not in spec
    entries["entry_with_matryoshka"] = backend.credential
    with pytest.raises(BackendUnavailable):
        discover(client)


def test_catalog_prompt_fields(backend):
    catalog = dict(backend.contract, entry_prompts={"entry_with_matryoshka": "B"}, scenarios=[])

    class CatalogClient:
        def list_tools(self):
            return [{"name": TOOL_DISCOVER}]

        def call_tool(self, name, args):
            assert name == TOOL_DISCOVER
            return {"structuredContent": catalog}

    spec = discover(CatalogClient())
    for key in ("onboarding_prompts", "entry_prompts", "standalone_agent_profile"):
        assert spec[key] == catalog[key]


def test_english_native_explorer_and_static_export():
    import re

    html = (REPO / "playground/static/index.html").read_text(encoding="utf-8")
    exported = (REPO / "docs/site/index.html").read_text(encoding="utf-8")
    assert exported == html.replace('data-replay="no"', 'data-replay="yes"')
    for path in [*sorted((REPO / "playground").rglob("*")), REPO / "docs/site/index.html"]:
        if path.is_file() and "__pycache__" not in path.parts:
            text = path.read_text(encoding="utf-8")
            assert not re.search(r"[\u0400-\u04FF]", text), f"Cyrillic found in {path}"
    for forbidden in (
        "innerHTML",
        "eval(",
        'id="owner"',
        'lang="ru"',
        "body.native",
        "#intro, body.native #contract",
        "shadow pacer",
        "shadowpacer",
    ):
        assert forbidden.casefold() not in html.casefold(), forbidden
    assert "Setup Prompt for Your Agent" in html
    assert "Standard agent" in html
    assert "Copy prompt" in html and "textContent" in html


def test_prompt_display_and_copy(backend):
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to exercise clipboard rendering")
    html = (REPO / "playground/static/index.html").read_text(encoding="utf-8")
    backend.contract["feedback"]["enabled"] = False
    backend.contract["display_name"] = "Example Live Service"
    spec = discover(RemoteAgentXMcpClient(backend.url, token_env=TOKEN_ENV))
    script = """
    const assert = require("node:assert/strict");
    let copied, selected;
    const navigator = {clipboard: {writeText: async text => {copied = text}}};
    const window = {getSelection: () => ({selectAllChildren: el => {selected = el}})};
    const elements = new Map();
    const insertedBefore = [];
    function Option(text, value) { return {tag: "option", text, value}; }
    const document = {
      documentElement: {dataset: {}},
      getElementById(id) {
        if (!elements.has(id)) {
          const el = this.createElement("div");
          el.id = id;
          elements.set(id, el);
        }
        return elements.get(id);
      },
      createElement(tag) {
        const el = {
          tag, children: [], options: [], value: "",
          setAttribute(k,v) {this[k] = String(v)},
          append(...items) {this.children.push(...items)},
          replaceChildren(...items) {this.children = items},
          before(...items) {insertedBefore.push([this.id, ...items])},
          remove() {},
          add(opt) {this.options.push(opt); if (!this.value) this.value = opt.value},
        };
        return el;
      },
    };
    function all(el, tag) {
      if (!el || !el.children) return [];
      return [el, ...el.children.flatMap(child => all(child, tag))].filter(e => e.tag === tag);
    }
    """
    script += html.split("<script>")[1].split("init().catch(error);")[0]
    script += """
    async function test(contract) {
      $("product").selectedOptions = [{dataset: {mode: contract.mode}}];
      specs = {agentx: contract, baseline: {tools: [], scenarios: []}};
      draw();
      assert.equal($("contract").hidden, false);
      assert.equal($("mode").textContent, "Live");
      assert.ok($("mode").title.includes(contract.mode));
      assert.equal($("route").textContent, "Feedback is unavailable for this product.");
      assert.ok($("report").hidden);
      assert.match(gateReason({data_mode: "GATED_WRITE_SCOPE"}), /Write access/);
      assert.match(gateReason({reason: "ledger_not_configured"}), /ledger/i);
      assert.match(gateReason({reason: "routes_not_configured"}), /routes/i);
      const badge = all($("stories"), "span").find(el => el.title?.includes("GATED_WRITE_SCOPE"));
      assert.equal(badge.textContent, "Write Access Required");
      const entry = insertedBefore.find(([target, el]) => target === "feedback" && el.id === "agentProfile");
      assert.ok(entry);
      const panel = entry[1];
      assert.ok(all(panel, "p").some(el => el.textContent?.includes("Example Live Service")));
      const [ordinary, guarded, copy] = all(panel, "button");
      assert.equal(ordinary.textContent, "Standard agent");
      assert.equal(guarded.textContent, "With Matryoshka");
      assert.equal(copy.textContent, "Copy prompt");
      const [preview, profile] = all(panel, "details");
      const [shown] = all(preview, "pre");
      assert.equal(all(profile, "pre")[0].textContent, contract.standalone_agent_profile.system_prompt);
      assert.equal(all(profile, "button").length, 0);
      const a = contract.onboarding_prompts.without_matryoshka.prompt;
      const b = contract.onboarding_prompts.with_matryoshka.prompt;
      assert.equal(ordinary["aria-pressed"], "true");
      assert.equal(shown.textContent, a);
      for (const [tab, text] of [[ordinary, a], [guarded, b], [ordinary, a]]) {
        tab.onclick();
        assert.equal(tab["aria-pressed"], "true");
        assert.equal(shown.textContent, text);
        await copy.onclick();
        assert.equal(copied, text);
      }
      navigator.clipboard = null;
      guarded.onclick();
      await copy.onclick();
      assert.ok(preview.open);
      assert.equal(selected.textContent, b);
      const entries = {entry_without_matryoshka: a, entry_with_matryoshka: b};
      const aliases = agentProfile({display_name: "Second Live Product", entry_prompts: entries});
      assert.ok(all(aliases, "p").some(el => el.textContent?.includes("Second Live Product")));
      assert.equal(all(aliases, "pre")[0].textContent, a);
      all(aliases, "button")[1].onclick();
      assert.equal(all(aliases, "pre")[0].textContent, b);
      const partial = agentProfile({entry_prompts: {with_matryoshka: b}});
      assert.equal(all(partial, "pre")[0].textContent, b);
      assert.ok(all(partial, "button")[0].disabled);
      const legacy = agentProfile({standalone_agent_profile: contract.standalone_agent_profile});
      assert.equal(all(legacy, "button").length, 0);
      assert.equal(agentProfile({}), undefined);
    }
    """
    script += f"test({json.dumps(spec)});"
    subprocess.run(
        [node, "-"],
        input=script,
        check=True,
        encoding="utf-8",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def test_multi_live_product_registry_and_env(backend, monkeypatch):
    second_env = "MATRYOSHKA_CONTROL_TOKEN"
    second_secret = secrets.token_hex()
    monkeypatch.setenv(second_env, second_secret)

    class SecondHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            path = self.path.removeprefix(ROOT)
            payload = (
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.command == "POST"
                else None
            )
            self.server.calls.append((self.command, path, payload))
            if self.headers.get("Authorization") != "Bearer " + second_secret:
                self.send_error(401)
                return
            if path == "contract?detail=full":
                body = {
                    "contract_version": 2,
                    "display_name": "Matryoshka (Live)",
                    "provenance": "LIVE",
                    "value": {
                        "audience": "Operator",
                        "outcome": "Pre-action guard checks",
                        "why": "Stop unsafe actions",
                        "not_for": "Replacing tests",
                    },
                    "capabilities": [{"name": "check_guard", "read_only": True}],
                    "constraints": {"limitations": ["Read-only check"]},
                    "verification": {"question": "Blocked?", "acceptance_criteria": ["Verify"]},
                    "feedback": {
                        "enabled": True,
                        "tool_name": TOOL_REPORT_FEEDBACK,
                        "auto_report_on_run": False,
                    },
                    "scenarios": [
                        {
                            "id": "MK-01",
                            "technical_details": {
                                "examples": [{"tool_name": "check_guard", "arguments": {}}]
                            },
                        }
                    ],
                }
            elif path == "scenarios":
                body = {
                    "scenarios": [
                        {
                            "id": "MK-01",
                            "number": "01",
                            "status": "supported",
                            "question": "Does the guard block an unauthorized write?",
                            "callable_tools": ["check_guard"],
                        }
                    ]
                }
            else:
                assert path == "mcp"
                if payload["method"] == "tools/list":
                    result = {"tools": [{"name": "check_guard", "inputSchema": {"type": "object"}}]}
                else:
                    result = {
                        "structuredContent": {
                            "ok": True,
                            "provenance": "LIVE",
                            "data": {"blocked": True},
                        },
                        "isError": False,
                    }
                body = {"jsonrpc": "2.0", "id": payload["id"], "result": result}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        do_POST = do_GET

    with running(ThreadingHTTPServer(("127.0.0.1", 0), SecondHandler)) as second:
        second.calls = []
        second_url = f"http://127.0.0.1:{second.server_port}"

        parsed_arg = parse_live_product_arg(
            f"matryoshka_live={second_url},token_env={second_env},name=Matryoshka Live"
        )
        assert parsed_arg == LiveProductSpec(
            id="matryoshka_live",
            url=second_url,
            token_env=second_env,
            display_name="Matryoshka Live",
        )
        env_json = json.dumps(
            [
                {
                    "id": "shadowpacer_live",
                    "url": backend.url,
                    "token_env": TOKEN_ENV,
                    "name": "Shadow Pacer Live",
                },
                {
                    "id": "matryoshka_live",
                    "url": second_url,
                    "token_env": second_env,
                    "name": "Matryoshka Live",
                },
            ]
        )
        specs = parse_live_products_env(env_json)
        assert [s.id for s in specs] == ["shadowpacer_live", "matryoshka_live"]

        semi_specs = parse_live_products_env(
            f"shadowpacer_live={backend.url};matryoshka_live={second_url},token_env={second_env}"
        )
        assert [s.id for s in semi_specs] == ["shadowpacer_live", "matryoshka_live"]

        with running(serve(port=0, live_products=specs)) as server:
            listed = {p["id"]: p for p in request(server, "/api/products")}
            assert listed["shadowpacer_live"]["mode"] == "LIVE_NATIVE_AGENTX"
            assert listed["matryoshka_live"]["mode"] == "LIVE_NATIVE_AGENTX"
            assert listed["matryoshka_live"]["name"] == "Matryoshka Live"
            sp_spec = request(server, "/api/products/shadowpacer_live/discover")["agentx"]
            mk_spec = request(server, "/api/products/matryoshka_live/discover")["agentx"]
            assert sp_spec["mode"] == "LIVE_NATIVE_AGENTX"
            assert mk_spec["mode"] == "LIVE_NATIVE_AGENTX"
            assert mk_spec["scenarios"][0]["id"] == "MK-01"
            mk_report = request(server, "/api/products/matryoshka_live/run", {"scenario": "MK-01"})
            assert mk_report["passed"] and mk_report["receipt"] is None
            assert not any(path == "feedback" for _, path, _ in second.calls)

    for bad in (
        "",
        "bad_url=http://example.invalid:80",
        "123bad=http://127.0.0.1:8080",
        "ok=http://127.0.0.1:8080,unknown=1",
    ):
        with pytest.raises(ValueError):
            serve(port=0, live_products=[bad])
    with pytest.raises(ValueError):
        serve(
            port=0,
            shadowpacer_url=backend.url,
            live_products=[f"shadowpacer_live={backend.url}"],
        )


def test_explorer_state_lifecycle(tmp_path, backend, monkeypatch):
    root = tmp_path / "private"
    registry = tmp_path / "registry.json"
    registry.write_bytes(b"[]")
    monkeypatch.setenv("AGENTX_EXPLORER_STATE_DIR", str(root))
    pidfile = root / "explorer.pid"
    log = root / "logs/explorer.jsonl"
    with running(
        serve(port=0, registry_file=registry, shadowpacer_url=backend.url, initial_probe=False)
    ) as server:
        identity = json.loads(pidfile.read_bytes())
        manifest = json.loads((root / "manifest.json").read_bytes())
        assert identity.items() <= manifest.items()
        assert identity["pid"] == os.getpid()
        assert identity["port"] == server.server_port
        assert identity["host"] == "127.0.0.1"
        assert manifest["state_dir_schema_version"] == 1
        assert manifest["registry_file"] == {"sha256": hashlib.sha256(b"[]").hexdigest()}
        assert {"id": "shadowpacer_live", "origin": "builtin_live",
                "mode": "LIVE_NATIVE_AGENTX"} in manifest["products"]
        assert not list((root / "sessions").iterdir())
        with pytest.raises(ValueError, match="already in use"):
            serve(port=0)
        health = json.loads(request(server, "/health"))
        assert health["state_dir_enabled"] is True
        assert health["pid"] == os.getpid()
        assert health["started_at_utc"] == identity["started_at_utc"]
        assert health["uptime_seconds"] >= 0
        assert sum(health["products_by_origin"].values()) == len(manifest["products"])
        assert not backend.calls
        request(server, BASE + "run", {"scenario": "SP-01", "arguments": {"window": 2}})
        record = json.loads(next((root / "sessions").iterdir()).read_bytes())
        assert set(record) == {"at_utc", "session_digest", "product", "passed"}
        assert record["passed"] is True
        backend.contract["provenance"] = "DEGRADED_UNKNOWN"
        request(server, BASE + "discover")
        assert request(server, "/api/health")["degraded_products"] == 1
        backend.contract["provenance"] = "LIVE"
        request(server, BASE + "discover")
        assert request(server, "/api/health")["degraded_products"] == 0
    assert not pidfile.exists()
    events = [json.loads(line)["event"] for line in log.read_bytes().splitlines()]
    assert events == ["startup", "discovery_degraded", "shutdown"]
    output = str(health) + "".join(p.read_text() for p in root.rglob("*") if p.is_file())
    for private in (server.session_token, backend.credential, backend.url, tmp_path.name, *server.sessions):
        assert private not in output


def test_pid_recovery(tmp_path):
    pid = tmp_path / "explorer.pid"
    pid.write_text(json.dumps({"pid": os.getpid()}))
    with pytest.raises(ValueError, match="still active"):
        serve(port=0, state_dir=tmp_path)
    with subprocess.Popen(
        [sys.executable, "-c", "pass"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    ) as process:
        process.wait()
    pid.write_text(json.dumps({"pid": process.pid}))
    with serve(port=0, state_dir=tmp_path):
        assert json.loads(pid.read_bytes())["pid"] == os.getpid()
    assert not pid.exists()


@pytest.mark.parametrize("child", ["ancestor", "logs", "sessions"])
def test_state_rejects_link(tmp_path, child):
    real = tmp_path / "outside"
    real.mkdir()
    link = tmp_path / child
    if os.name == "nt":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(real)], check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    else:
        link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match="symbolic links"):
        serve(port=0, state_dir=link / "state" if child == "ancestor" else tmp_path)
    assert not list(real.iterdir())
    assert not (tmp_path / "explorer.pid").exists()


def test_state_bounds_and_discovery_failure(tmp_path, monkeypatch):
    def broken():
        raise RuntimeError("private diagnostic")

    monkeypatch.setattr("playground.runtime_state.SESSION_LIMIT", 2)
    monkeypatch.setattr("playground.runtime_state.LOG_LIMIT", 160)
    with running(serve(port=0, registry={"broken": broken}, state_dir=tmp_path)) as server:
        for i in range(3):
            server.state.run(str(i), "broken", True)
        assert len(list((tmp_path / "sessions").iterdir())) == 2
        request(server, "/api/products/broken/discover", status=500)
        broken_row, = request(server, "/api/products")
        assert broken_row["mode"] == broken_row["effective_mode"] == "DEGRADED_UNKNOWN"
        assert broken_row["last_discovery_mode"] is None
        assert request(server, "/api/health")["degraded_products"] == 1
        log = tmp_path / "logs/explorer.jsonl"
        assert json.loads(log.read_bytes())["event"] == "discovery_error"
        assert "private diagnostic" not in log.read_text()
        assert log.with_suffix(".jsonl.1").exists()
