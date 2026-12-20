"""Cross-product discovery, sandbox boundaries and reproducibility."""

import ast
import json
import shutil
import subprocess
import sys
import threading
import tomllib
from http.cookiejar import CookieJar
from io import BytesIO
from urllib.request import HTTPCookieProcessor, Request, build_opener

import pytest
from benchmarks import s0_harness
from playground.discovery import ROOT, Probe, discover, factories
from playground.export_static import export
from playground.runner import run
from playground.server import serve

from sobol_agentx import Scenario, canonical_json_bytes, is_valid
from tests.scan_helpers import SRC_DIR, check_hygiene, scan_public_safe
from tests.test_l1_schemas import EXTRA_NEGATIVE, NEGATIVE, POSITIVE


def test_core_is_stdlib_only():
    assert not tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "dependencies"
    ]
    for path in SRC_DIR.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert not any(name in text.lower() for name in ("playground", "matryoshka", "shadowpacer"))
        for n in ast.walk(ast.parse(text)):
            if isinstance(n, ast.Import):
                assert all(a.name.split(".")[0] in sys.stdlib_module_names for a in n.names)
            if isinstance(n, ast.ImportFrom) and not n.level:
                assert n.module.split(".")[0] in sys.stdlib_module_names
    for name, positive in POSITIVE.items():
        assert is_valid(positive, name)
        for negative in [NEGATIVE[name], *EXTRA_NEGATIVE.get(name, [])]:
            assert not is_valid(negative, name)
    assert not is_valid(1, {"not": {"unsupported": 1}})
    assert not is_valid(True, {"const": 1})
    assert not is_valid(2, {"minimum": 2.5})


def test_products_and_discovery(tmp_path, monkeypatch):
    registry = factories()
    assert {
        "demo_game_advisor",
        "demo_editorial_assistant",
        "matryoshka",
        "shadowpacer",
        "quickstart_release_gate",
    } <= registry.keys()
    root = tmp_path / "plugins"
    folder = root / "sixth"
    folder.mkdir(parents=True)
    (folder / "app.py").write_text(
        "from sobol_agentx import AgentXApp,Capability\n"
        "def build_app():\n"
        '    app=AgentXApp(name="sixth",version="1",summary="Count")\n'
        '    app.register_capability(Capability("count","Return seven",lambda:7,public_read_only=True))\n'
        "    return app\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    registry.update(factories(root))
    assert run(registry["sixth"](), "count")["result"]["data"] == 7
    for key, make in registry.items():
        app = make()
        spec = discover(app.create_mcp_server())
        flat = discover(app, "baseline")
        assert spec["scenarios"] and spec["tools"]
        assert all("inputSchema" in t for t in spec["tools"])
        assert not any(t["name"].startswith("agentx_") for t in flat["tools"])
        assert not flat["feedback"] and flat["graphql"] is None
        if key == "sixth":
            assert spec["feedback"] is None
            continue
        assert spec["feedback"]
        for story in spec["scenarios"]:
            assert story["acceptance_criteria"]
            for counter in (False, True):
                for i in range(len(story["counterexamples" if counter else "examples"])):
                    report = run(make(), story["id"], counter=counter, example=i)
                    assert report["passed"], report["checks"]
                    assert report["receipt"] is None
                    assert all(
                        "response" in s and s["duration_ms"] >= 0 and s["token_proxy"] > 0
                        for s in report["trace"]
                    )
                    if story["status"] != "supported":
                        assert all(
                            s["discovery"] or s["name"] == "agentx_report_feedback"
                            for s in report["trace"]
                        )


def test_optional_scenario_numbers_and_index_budget():
    legacy = Scenario("legacy", "Legacy", "Original payload")
    assert "number" not in legacy.to_summary("supported", None)
    assert "number" not in legacy.to_detail("supported", None)
    numbered = Scenario("stable", "Stable", "Explicit label", number="7")
    assert numbered.to_detail("supported", None)["number"] == "07"
    for name, make in factories().items():
        assert len(canonical_json_bytes(make().build_capability_index())) <= 2048, name


def test_explorer_scenario_labels():
    html = (ROOT / "playground/static/index.html").read_text(encoding="utf-8")
    assert 'node("button", scenarioTitle(s, index))' in html
    assert '$("scenarioTitle").textContent = scenarioTitle(s, spec.scenarios.indexOf(s))' in html
    assert "Object.hasOwn(bundle.specs, k)" in html and "Object.hasOwn(bundle.runs, key)" in html
    assert "innerHTML" not in html and "eval(" not in html
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to exercise the Explorer formatter")
    formatter = html[html.index("function scenarioTitle(") : html.index("function draw()")]
    cases = []
    for make in factories().values():
        for index, story in enumerate(discover(make())["scenarios"]):
            cases.append([{"number": story.get("number"), "title": story["title"]}, index])
    cases.append([{"number": "09", "title": "Reordered"}, 0])
    script = (
        formatter
        + """
    const cases = JSON.parse(require("fs").readFileSync(0, "utf8"));
    console.log(JSON.stringify(cases.map(([s, i]) => scenarioTitle(s, i))));
    """
    )
    output = subprocess.run(
        [node, "-e", script],
        input=json.dumps(cases),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=True,
        capture_output=True,
        encoding="utf-8",
    )
    assert json.loads(output.stdout) == [
        f"{s['number'] or i + 1:0>2}. {s['title']}" for s, i in cases
    ]


def test_trace_and_stand():
    registry = factories()
    game = registry["demo_game_advisor"]()
    assert discover(game)["graphql"]["queryFields"]
    trace = run(game, "item_lookup")["trace"]
    assert [s["name"] for s in trace[-4:]] == [
        "graphql_introspect",
        "graphql_search",
        "graphql_validate",
        "graphql_execute",
    ]
    problem = run(game, "item_lookup", counter=True)["result"]
    assert problem["status"] == 422 and problem["recovery_hints"]
    flat = run(game, "graphql_search", view="baseline", arguments={"query": "items"})
    assert [s["name"] for s in flat["trace"]] == ["tools/list", "graphql_search"]
    editor = registry["demo_editorial_assistant"]()
    assert run(editor, "draft_publish_update", counter=True)["result"]["status"] == 403
    stand = registry["matryoshka"]()
    assert run(stand, "hand_off_seat", example=1)["passed"]
    data = Probe(stand).call("inspect_evidence", {"mechanism": "G01_FINAL_RESULT"})["data"]
    assert data["role"] == "observer" and data["status"] == "BLOCKED" and not data["admitted"]
    quota = run(registry["shadowpacer"](), "inspect_quota_and_collector_health")["result"]["data"]
    assert quota["remaining"] is None and quota["pacing_owner"] == "Pacer"


def test_loopback_and_reset():
    with serve(port=0) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:

            def session():
                opener = build_opener(HTTPCookieProcessor(CookieJar()))

                def request(url, data=None):
                    headers = {"Content-Type": "application/json"}
                    if data is not None:
                        headers["X-AgentX-Token"] = server.session_token
                    req = Request(
                        f"http://127.0.0.1:{server.server_port}" + url,
                        data=json.dumps(data).encode() if data is not None else None,
                        headers=headers,
                    )
                    with opener.open(req, timeout=5) as res:
                        return json.load(res) if url != "/" else res.read()

                return request

            one, two = session(), session()
            assert b"Raw JSON" in one("/")
            assert len(one("/api/products")) >= 5
            assert one("/api/s0/results")["rows"]
            base = "/api/products/matryoshka/"
            assert one(base + "discover")["agentx"]["lifecycle"]

            def flat(client, name, args):
                return client(
                    base + "run", {"scenario": name, "view": "baseline", "arguments": args}
                )["result"]

            handle = flat(one, "plan_assign_role", {"role": "advisor"})["lifecycle"]["plan_handle"]
            assert flat(one, "apply_assign_role", handle)["ok"]

            def role(client):
                return flat(client, "inspect_evidence", {"mechanism": "G01_FINAL_RESULT"})["data"][
                    "role"
                ]

            assert role(one) == "advisor" and role(two) == "observer"
            assert one(base + "reset", {})["reset"] and role(one) == "observer"
        finally:
            server.shutdown()
            thread.join()


def test_replay_and_public_safe(tmp_path):
    export(tmp_path)
    first = (tmp_path / "bundle.json").read_bytes()
    export(tmp_path)
    assert (tmp_path / "bundle.json").read_bytes() == first
    bundle = json.loads(first)
    assert len(bundle["products"]) >= 5
    assert all(r["mode"] == "RECORDED_REPLAY" for r in bundle["runs"].values())
    assert b'data-replay="yes"' in (tmp_path / "index.html").read_bytes()
    assert not check_hygiene() and not scan_public_safe()


def test_cold_start_and_opt_in(monkeypatch):
    monkeypatch.delenv("S0_ALLOW_PAID", raising=False)
    with pytest.raises(SystemExit):
        s0_harness.benchmark("live-openai-compat")
    rows = s0_harness.benchmark()["rows"]
    assert {r["product"] for r in rows} == {task[0] for task in s0_harness.TASKS}
    for a, b in zip(rows[::2], rows[1::2], strict=True):
        assert a["task"] == b["task"]
        assert not a["feedback_receipt"] and b["feedback_receipt"]
        assert all(t["name"] not in a["task"] for t in Probe(factories()[a["product"]]()).tools())
    assert sum(r["error_recovery"] is True for r in rows) == 2
    assert [r["product"] for r in rows if not r["passed"]] == ["shadowpacer"] * 2


def test_live_transport_offline(monkeypatch):
    # Exercise the multi-turn transport in memory only. Never persist test responses.
    monkeypatch.setenv("S0_CHAT_URL", "https://example.invalid/chat/completions")
    monkeypatch.setenv("S0_KEY", "unused")
    requests = []

    def respond(request, timeout):
        requests.append(json.loads(request.data))
        msg = {"role": "assistant", "content": "hold"}
        if len(requests) == 1:
            msg = {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "call",
                        "function": {
                            "name": "review_checks",
                            "arguments": json.dumps({"failures": 2}),
                        },
                    }
                ],
            }
        reply = BytesIO(json.dumps({"choices": [{"message": msg}]}).encode())
        reply.headers = {"x-request-id": "unit"}
        return reply

    monkeypatch.setattr(s0_harness, "urlopen", respond)
    probe = Probe(factories()["quickstart_release_gate"](), "baseline")
    result = s0_harness.live(probe, probe.tools(), "Review a release", "unit")
    assert result["tool_calls"] == 1 and len(result["requests"]) == 2
    assert result["requests"][0]["request_id"] == "unit"
    assert result["human_value_accepted"] is None
    assert json.loads(requests[1]["messages"][-1]["content"])["data"]["decision"] == "hold"


def test_http_server_handles_idle_preconnect_sockets():
    import socket
    from urllib.request import urlopen

    server = serve("127.0.0.1", 0)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    idle_sockets = []
    try:
        for _ in range(3):
            idle_sockets.append(socket.create_connection(("127.0.0.1", port), timeout=2))
        with urlopen(f"http://127.0.0.1:{port}/api/products", timeout=2) as response:
            assert response.status == 200
            assert response.headers.get("Connection") == "close"
            assert len(json.loads(response.read())) >= 5
    finally:
        for sock in idle_sockets:
            sock.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
