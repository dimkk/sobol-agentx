"""Offline checks for the optional native Explorer product."""

import json
import secrets
import threading
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from playground.discovery import ROOT as REPO
from playground.discovery import Probe, discover
from playground.remote import BackendUnavailable, RemoteAgentXMcpClient
from playground.runner import run
from playground.server import serve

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
    try:
        conn.request(
            "GET" if body is None else "POST",
            path,
            None if body is None else json.dumps(body),
            {"Content-Type": "application/json"},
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
                "with_matryoshka": {"variant": "entry_with_matryoshka", "prompt": "Б\nВ"},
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
    client = RemoteAgentXMcpClient(backend.url)
    monkeypatch.delenv(TOKEN_ENV)
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    assert client.list_tools() == backend.tools
    with pytest.raises(BackendUnavailable):
        discover(RemoteAgentXMcpClient(backend.url))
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
        (200, b"{}" + b" " * 262143),
    ],
)
def test_reject_redirects_and_invalid_native_json(backend, status, body):
    backend.override = status, body
    probe = Probe(RemoteAgentXMcpClient(backend.url))
    result = probe.call("observe", {})
    assert result["code"] == "BACKEND_UNAVAILABLE" and result["status"] == 503
    assert len(backend.calls) == 1


def test_product_contract_and_feedback(backend, capsys):
    with running(serve(port=0, shadowpacer_url=backend.url)) as server:
        products = {p["id"]: p["mode"] for p in request(server, "/api/products")}
        assert products["shadowpacer"] == "DETERMINISTIC_SANDBOX"
        assert products["shadowpacer_live"] == "LIVE_NATIVE_AGENTX"
        html = request(server, "/?product=shadowpacer_live")
        assert 'new URLSearchParams(location.search).get("product")' in html
        assert html.index('$("product").value = requested') < html.rindex("await load()")
        assert "Проверить вживую" in html and "Технические детали" in html
        assert "Обновить живые данные" in html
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
        assert report["receipt"]["receipt_id"] == backend.receipt["receipt_id"]
        assert backend.calls[-2][2]["params"] == {"name": "observe", "arguments": {"window": 2}}
        assert backend.calls[-1][1] == "feedback" and backend.calls[-1][2]["scenario_id"] == "SP-01"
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


def test_native_checks_and_no_boundary_invocation(backend):
    client = RemoteAgentXMcpClient(backend.url)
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
    report = run(RemoteAgentXMcpClient(backend.url), "SP-10")
    assert report["passed"] and report["receipt"]["deduplicated"]
    assert [body for _, path, body in backend.calls if path == "feedback"] == [feedback]
    backend.override = 429, {"ok": False, "status": 429, "code": "E_FEEDBACK_RATE_LIMITED"}
    with running(serve(port=0, shadowpacer_url=backend.url)) as server:
        response = request(server, BASE + "feedback", feedback)
        assert not response["ok"] and "receipt_id" not in response
        assert response["code"] == "E_FEEDBACK_RATE_LIMITED"


def test_reject_ambiguous_mcp_even_with_valid_envelope(backend):
    probe = Probe(RemoteAgentXMcpClient(backend.url))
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
    client = RemoteAgentXMcpClient(backend.url)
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


def test_owner_labels_and_static_export():
    html = (REPO / "playground/static/index.html").read_text(encoding="utf-8")
    exported = (REPO / "docs/site/index.html").read_text(encoding="utf-8")
    assert exported == html.replace('data-replay="no"', 'data-replay="yes"')
    for phrase in (
        "innerHTML",
        "Refresh Live Contract",
        "Скопировать System Prompt",
        "детерминированный runtime-иммунитет",
        "защитные инварианты",
        "честная оговорка",
        "верификация data plane",
    ):
        assert phrase.casefold() not in html.casefold()
    assert "Подключить через своего агента (Промпт-вход)" in html
    assert "Скопировать промпт-вход" in html and "textContent" in html


def test_prompt_display_and_copy(backend):
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to exercise clipboard rendering")
    html = (REPO / "playground/static/index.html").read_text(encoding="utf-8")
    backend.contract["feedback"]["enabled"] = False
    spec = discover(RemoteAgentXMcpClient(backend.url))
    script = """
    const assert = require("node:assert/strict");
    let copied, selected;
    const navigator = {clipboard: {writeText: async text => {copied = text}}};
    const window = {getSelection: () => ({selectAllChildren: el => {selected = el}})};
    const elements = new Map();
    const document = {
      documentElement: {dataset: {}},
      getElementById(id) {
        if (!elements.has(id)) elements.set(id, this.createElement("div"));
        return elements.get(id);
      },
      createElement(tag) {
        return {
          tag, children: [],
          setAttribute(k,v) {this[k] = String(v)},
          append(...items) {this.children.push(...items)},
          replaceChildren(...items) {this.children = items},
        };
      },
    };
    function all(el, tag) {
      if (!el.children) return [];
      return [el, ...el.children.flatMap(child => all(child, tag))].filter(e => e.tag === tag);
    }
    """
    script += html.split("<script>")[1].split("init().catch(error);")[0]
    script += """
    async function test(contract) {
      $("product").selectedOptions = [{dataset: {mode: contract.mode}}];
      specs = {agentx: contract};
      drawOwner();
      assert.equal($("mode").textContent, "Живые данные");
      assert.ok($("mode").title.includes(contract.mode));
      assert.equal($("route").textContent, "Журнал отзывов сейчас не подключён.");
      assert.ok($("report").hidden);
      assert.match(gateReason({reason: "ledger_not_configured"}), /Журнал/);
      assert.match(gateReason({reason: "routes_not_configured"}), /маршруты/);
      const owner = $("owner");
      const badge = all(owner, "span").find(el => el.title?.includes("GATED_WRITE_SCOPE"));
      assert.equal(badge.textContent, "Нужно право на запись");
      assert.ok(all(owner, "p").some(el => el.textContent?.includes("токен с правом записи")));
      const panel = owner.children.find(el => el.id === "agentProfile");
      const [ordinary, guarded, copy] = all(panel, "button");
      assert.equal(ordinary.textContent, "Обычный агент (без Matryoshka)");
      assert.equal(guarded.textContent, "С Matryoshka");
      assert.equal(copy.textContent, "Скопировать промпт-вход");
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
      const aliases = agentProfile({entry_prompts: entries});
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
