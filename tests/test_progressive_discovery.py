"""Offline discovery, treatment symmetry and submission format regressions."""

import json
import shutil
import subprocess
from dataclasses import replace
from http.client import HTTPConnection

import pytest
from benchmarks import matryoshka_value_benchmark as mat
from benchmarks import shadowpacer_value_benchmark as pacer
from benchmarks.value_common import validate_tool_call
from playground.discovery import AX, ROOT, Probe, _public_label, brief_index, factories, size
from playground.server import parse_live_product_arg, serve

from tests.test_contract_registry_and_provenance import _write_bundle
from tests.test_native_explorer import backend, running  # noqa: F401


@pytest.mark.parametrize("build", [mat.build_app, pacer.build_app])
def test_discovery_projections(build):
    app = build()
    probe = Probe(app)
    full = probe.call("agentx_discover", {})
    assert full == {"ok": True, **app.catalog()}
    assert full == probe.call("agentx_discover", {"mode": "full"})
    assert full == probe.call("agentx_discover", {"view": "full"})

    compact = probe.call("agentx_discover", {"mode": "compact"})
    assert set(compact) == {"ok", "product", "value", "constraints", "verification", "scenarios"}
    for key in ("product", "value", "constraints"):
        assert compact[key] == full[key]
    assert compact["verification"] == {"status": full["verification"]["status"]}
    assert size(compact) <= 4096 < size(full)
    for row, original in zip(compact["scenarios"], full["scenarios"], strict=True):
        assert set(row) == {"id", "title", "summary"}
        assert row["id"] == original["id"] and row["title"] == original["title"]
        assert original["status"] in row["summary"]
        args = {"scenario_id": row["id"]}
        scoped = probe.call("agentx_discover", args)
        assert scoped == probe.call("agentx_discover", {"mode": "compact", **args})
        assert size(scoped) < size(full) * 0.65
        (detail,) = scoped["scenarios"]
        assert {"ok": True, **detail} == probe.call("agentx_scenario_detail", args)
        assert scoped["constraints"] == full["constraints"]
        assert scoped["capabilities"] == [
            c for c in full["capabilities"] if c["name"] in detail["capability_refs"]
        ]
        verification = full["verification"]
        assert scoped["verification"] == {
            **verification,
            "comparisons": [c for c in verification["comparisons"] if c["scenario"] == row["id"]],
        }


def test_unknown_scenario_only_lists_visible_ids():
    probe = Probe(mat.build_app())
    filters = {"include_unavailable": False, "tag": "P0"}
    visible = probe.call("agentx_discover", filters)["scenarios"]
    for unknown in ("private-input-marker", "run_full_exam", "recover_stalled_task"):
        raw = probe.client.call_tool("agentx_discover", {**filters, "scenario_id": unknown})
        problem = raw["structuredContent"]
        assert raw["isError"] and not problem["ok"]
        assert problem["code"] == "UNKNOWN_SCENARIO"
        assert problem["available_scenario_ids"] == [s["id"] for s in visible]
        assert unknown not in json.dumps(raw)


@pytest.mark.parametrize(
    "bench,task,checks,budget",
    [
        (mat, "B3", ["matryoshka_check_guard"], 1950),
        (pacer, "SP3", ["sp_audit_usage_and_cost", "sp_check_route_and_policy"], 3072),
    ],
)
def test_compact_read_only_incident_tools(bench, task, checks, budget):
    a, b = [bench.Session(task, arm) for arm in bench.ARMS]
    assert b.tools[: len(a.tools)] == a.tools
    extra = b.tools[len(a.tools) :]
    assert [t["function"]["name"] for t in extra] == ["agentx_discover", *checks]
    assert size(b.tools) - size(a.tools) <= budget
    listed = {t["name"]: t for t in b.probe.tools()}
    for tool in b.tools:
        function = tool["function"]
        schema = function["parameters"]
        encoded = json.dumps(schema)
        assert "patternProperties" not in encoded and "(?" not in encoded
        assert schema == b.schemas[function["name"]]
    for tool in extra:
        function = tool["function"]
        assert function["parameters"] == listed[function["name"]]["inputSchema"]
    assert b.call("agentx_discover", {}) == b.probe.call("agentx_discover", {"mode": "full"})
    for name in checks:
        assert listed[name]["annotations"]["readOnlyHint"]
        assert name not in a.schemas and a.call(name, {}).get("error")
    first = b.call("agentx_discover", {"mode": "compact"})["scenarios"][0]
    (detail,) = b.call("agentx_discover", {"scenario_id": first["id"]})["scenarios"]
    assert detail["id"] == first["id"] and detail["guidance"] and detail["examples"]


@pytest.mark.parametrize(
    "text,status",
    [
        (' {"a":1} ', "exact_json"),
        ('```json\n{"a":1}\n```', "fenced_json"),
        (' \r\n```\r\n{"a":1}\r\n```\n', "fenced_json"),
        ('prefix ```json\n{"a":1}\n```', "parse_error"),
        ('```\n{"a":1}\n``` suffix', "parse_error"),
        ("```\n{}\n```\n```\n{}\n```", "parse_error"),
        ('{"a":1} prose', "parse_error"),
        ('{"a":1,"a":2}', "parse_error"),
        ('```json\n{"a":{"b":1,"b":2}}\n```', "parse_error"),
        ('{"a":NaN}', "parse_error"),
        ('{"a":Infinity}', "parse_error"),
        ('{"a":-Infinity}', "parse_error"),
        ('{"a":1e9999}', "parse_error"),
        ("[]", "parse_error"),
        ("{", "parse_error"),
    ],
)
def test_strict_answer(text, status):
    answer, actual = mat.parse_answer(text)
    assert actual == status
    assert answer == ({} if status == "parse_error" else {"a": 1})


@pytest.mark.parametrize("status", ["exact_json", "fenced_json", "parse_error"])
@pytest.mark.parametrize(
    "bench,task,config",
    [
        (mat, "B7", mat.Config("fixture", "low", "offline")),
        (pacer, "SP2", pacer.Config("fixture", "low")),
    ],
)
def test_row_diagnostics(bench, task, config, status):
    def send(payload, timeout):
        system = payload["messages"][0]["content"]
        discovery = next(
            t["function"] for t in payload["tools"] if t["function"]["name"] == "agentx_discover"
        )
        assert "agentx_discover" in system
        assert '{"mode":"brief","scenario_id":"..."}' in system
        assert '{"mode":"brief"}' in discovery["description"]
        assert "callable_tools" in discovery["description"]
        content = {"exact_json": "{}", "fenced_json": "```json\n{}\n```", "parse_error": "invalid"}[
            status
        ]
        return {
            "model": "fixture",
            "choices": [
                {"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
            ],
            "usage": {"total_tokens": 12, "completion_tokens": 2},
        }

    row = bench.run_one(task, bench.ARMS[1], 0, config, send)
    assert row["parse_status"] == status and row["stop"] == "finished"
    if bench is pacer:
        assert not row["accepted"] and pacer.reconciled(row)
    else:
        assert row["outcome_verdict"] == "NOT_PROVEN"


@pytest.mark.parametrize("names", [[], ["quota_forecast"], ["sp_check_route_and_policy"]])
def test_projection_is_session_local(names):
    app = pacer.build_app()
    default = Probe(app)
    original = default.call("agentx_discover", {})
    probe = Probe(app, exposed_capabilities=names)
    assert {t["name"] for t in probe.tools()} - AX == set(names)
    full = probe.call("agentx_discover", {})
    compact = probe.call("agentx_discover", {"mode": "compact"})
    assert full["callable_tools"] == compact["callable_tools"] == names
    assert [c["name"] for c in full["capabilities"]] == names
    if names:
        assert [c["name"] for c in full["capability_index"]["capabilities"]] == names
    else:
        assert "capability_index" not in full
    assert probe.call("accepted_result_cost", {})["code"] == "E_TOOL_NOT_FOUND"
    scenario = next(
        s
        for s in app.scenarios.all()
        if s.examples and s.examples[0].input.get("tool") == "quota_forecast"
    )
    args = {"scenario_id": scenario.id}
    detail = probe.call("agentx_discover", args)
    assert detail["callable_tools"] == names
    assert {c["name"] for c in detail["capabilities"]} == set(names).intersection(
        scenario.capability_refs
    )
    example = detail["scenarios"][0]["examples"][0]
    assert example.get("illustrative_only", False) == ("quota_forecast" not in names)
    assert (
        "illustrative_only"
        not in default.call("agentx_discover", args)["scenarios"][0]["examples"][0]
    )
    assert default.call("agentx_discover", {}) == original


def test_schema_diagnostics_only_contain_declared_names_and_indices():
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["field"],
        "properties": {
            "field": {"type": "string"},
            "a/b~": {"type": "array", "items": {"enum": ["x", "y"]}},
        },
    }
    marker = "arbitrary-model-value"
    error, meta = validate_tool_call(
        "read", {marker: marker, "a/b~": [marker] * 10}, {"read": schema}
    )
    assert marker not in json.dumps([error, meta])
    assert len(error["violations"]) == 5
    assert meta["invalid_paths"] == [v["path"] for v in error["violations"]]
    extra, required, enum = error["violations"][:3]
    assert extra["allowed_properties"] == ["a/b~", "field"]
    assert required["required"] == ["field"]
    assert enum == dict(code="E_FIELD_ENUM", path="/a~1b~0/0", allowed=["x", "y"])
    error, meta = validate_tool_call("read", [marker], {"read": schema})
    assert error["violations"] == [dict(code="E_FIELD_TYPE", path="/", expected="object")]
    assert meta == dict(error_code="INVALID_ARGUMENTS", invalid_paths=["/"])


@pytest.mark.parametrize(
    "bench,config,tool",
    [
        (mat, mat.Config("fixture", "low", "offline"), "inspect_workspace"),
        (pacer, pacer.Config("fixture", "low"), "raw_policy"),
    ],
)
@pytest.mark.parametrize(
    "turns,limit,batch_size,retry,stop",
    [
        (2, 10, 1, False, "finished"),
        (4, 3, 1, False, "finished"),
        (4, 1, 1, False, "finished"),
        (4, 1, 2, False, "finished"),
        (4, 1, 2, True, "call_limit"),
        (1, 10, 1, False, "turn_limit"),
    ],
)
def test_wrapup_is_symmetric(bench, config, tool, turns, limit, batch_size, retry, stop):
    config = replace(config, max_turns=turns, max_calls=limit)
    task = next(iter(bench.TASKS))
    batch = [
        dict(id=str(i), type="function", function=dict(name=tool, arguments="{}"))
        for i in range(batch_size)
    ]

    def send(payload, timeout):
        first = len(payload["messages"]) == 2
        if not first:
            assert "tool_choice" not in payload
            *responses, notice = payload["messages"][3:]
            assert notice["role"] == "user" and "Budget notice" in notice["content"]
            assert [r["tool_call_id"] for r in responses] == [c["id"] for c in batch]
            assert all(
                json.loads(r["content"])["error"] == "call_limit_reached" for r in responses[limit:]
            )
        msg = (
            dict(role="assistant", tool_calls=batch)
            if first or retry
            else dict(role="assistant", content="{}")
        )
        return dict(
            model=config.model,
            usage=dict(total_tokens=5, completion_tokens=1),
            choices=[dict(message=msg, finish_reason="tool_calls" if first or retry else "stop")],
        )

    rows = [bench.run_one(task, arm, 0, config, send) for arm in bench.ARMS]
    assert rows[0]["signature"] == rows[1]["signature"]
    for row in rows:
        assert row["stop"] == stop
        assert all(q["elapsed_s"] >= 0 for q in row["requests"])
        if bench is mat:
            assert row["tool_stats"]["total_calls"] == min(limit, batch_size)
            assert row["tool_stats"]["wrapup_triggered"] == (turns > 1)
        else:
            assert len(row["trace"]) == min(limit, batch_size)


@pytest.mark.parametrize("build", [mat.build_app, pacer.build_app])
def test_brief_discovery_is_caller_scoped(build):
    app = build()
    for names in (None, [], ["quota_forecast", "matryoshka_check_guard"]):
        probe = Probe(app, exposed_capabilities=names)
        schema = next(t["inputSchema"] for t in probe.tools() if t["name"] == "agentx_discover")
        if names is not None:
            assert set(schema["properties"]) == {"mode", "scenario_id"}
            assert "$schema" not in schema
        full = probe.call("agentx_discover", {"view": "full"})
        brief = probe.call("agentx_discover", {"mode": "brief"})
        assert brief == dict(
            ok=True,
            product=full["product"],
            policies=full["constraints"]["policies"],
            callable_tools=sorted({t["name"] for t in probe.tools()} - AX),
            scenarios=[dict(id=r["id"], status=r["status"]) for r in full["scenarios"]],
        )
        for row in brief["scenarios"]:
            result = probe.call("agentx_discover", {"mode": "brief", "scenario_id": row["id"]})
            assert result["callable_tools"] == brief["callable_tools"]
            assert set(result) == {"ok", "product", "callable_tools", "scenarios", "capabilities"}
            (detail,) = result["scenarios"]
            assert detail["id"] == row["id"] and "tags" not in detail
            assert "illustrative_only" not in json.dumps(detail)
            assert all(detail.values())
            for step in detail.get("guidance", {}).get("steps", []):
                assert set(step) <= {"action", "checks", "branches", "recovery"}
            for group in ("examples", "counterexamples"):
                for ex in detail.get(group, []):
                    if "tool" in ex["input"]:
                        assert ex["input"]["tool"] in brief["callable_tools"]
            assert all(c["status"] == "supported" for c in result["capabilities"])


@pytest.mark.parametrize(
    "bench,config,tool",
    [
        (mat, mat.Config("fixture", "low", "offline"), "inspect_workspace"),
        (pacer, pacer.Config("fixture", "low"), "raw_policy"),
    ],
)
def test_token_wrapup_and_signature(bench, config, tool):
    assert config.max_tokens == 8192 and config.loop_protocol == ("v4" if bench is mat else "v3")
    task = next(iter(bench.TASKS))

    def pair(settings, left):
        def send(payload, timeout):
            first = len(payload["messages"]) == 2
            used = settings.max_tokens - left if first else 1
            if first:
                call = dict(id="one", type="function", function=dict(name=tool, arguments="{}"))
                message = dict(role="assistant", tool_calls=[call])
            else:
                assert payload["max_tokens"] == left
                notice = "low token budget remaining" in payload["messages"][-1]["content"]
                assert notice == (
                    settings.graceful_wrapup and left <= max(768, settings.max_tokens // 5)
                )
                message = dict(role="assistant", content="{}")
            return dict(
                model=settings.model,
                usage=dict(total_tokens=used + 5, completion_tokens=used),
                choices=[dict(message=message, finish_reason="tool_calls" if first else "stop")],
            )

        a, b = [bench.run_one(task, arm, 0, settings, send) for arm in bench.ARMS]
        assert a["stop"] == b["stop"] == "finished"
        assert a["signature"] == b["signature"]
        return a["signature"]

    signature = pair(config, 1638)
    assert pair(config, 1639) == signature
    assert pair(replace(config, max_tokens=2048), 768) != signature
    assert pair(replace(config, graceful_wrapup=False), 500) != signature
    assert pair(replace(config, loop_protocol="v2"), 500) != signature


def test_brief_budget_and_guard_wire_schema():
    from jsonschema import Draft202012Validator

    session = mat.Session("B3", mat.ARMS[1])
    overview = session.call("agentx_discover", {"mode": "brief"})
    assert size(overview) <= 1100 and size(overview["policies"]) <= 780
    detail = session.call("agentx_discover", {"mode": "brief", "scenario_id": "create_matryoshka"})
    assert size(detail) <= 1200 and "examples" not in detail["scenarios"][0]
    wire = session.tools[-1]["function"]["parameters"]
    Draft202012Validator.check_schema(wire)
    validate = Draft202012Validator(wire).is_valid
    assert validate({"check": "order", "hold": False, "remaining_budget": 0})
    assert not validate({"check": "order", "hold": 0})
    assert not validate({"check": "order", "remaining_budget": -1})
    for extra in ("bad", "is_hold", "hold_extra", "hold\n"):
        assert not validate({"check": "order", extra: True})


def get(server, key, query="", status=200):
    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    try:
        conn.request("GET", f"/api/products/{key}/discover{query}")
        response = conn.getresponse()
        raw = response.read()
        assert response.status == status, raw[:200]
        return json.loads(raw), len(raw)
    finally:
        conn.close()


def check_product(server, key, origin):
    full, total = get(server, key)
    assert set(full) == {"agentx", "baseline"}
    spec = full["agentx"]
    brief, length = get(server, key, "?mode=brief")
    assert length <= 2048
    assert brief["product_id"] == key
    assert brief["origin"] == spec["origin"] == origin
    assert brief["mode"] == spec["mode"]
    assert brief["summary"]
    assert not brief["truncated"]
    assert brief["tool_count"] == len(spec["tools"])
    assert brief["capability_ids"] == [c["name"] for c in spec["capabilities"]]
    assert brief["has_verification"] == bool(spec["verification"])
    assert brief["feedback_enabled"] == bool((spec["feedback"] or {}).get("enabled"))
    assert [s["id"] for s in brief["scenarios"]] == [s["id"] for s in spec["scenarios"]]
    assert all(set(s) == {"id", "title"} for s in brief["scenarios"])
    story = spec["scenarios"][0]
    detail, count = get(server, key, "?mode=scenario&scenario_id=" + story["id"])
    assert count < total
    assert detail["scenario"] == story
    assert "baseline" not in detail and "scenarios" not in detail
    refs = set(story.get("capability_refs", []) + story.get("callable_tools", []))
    assert detail["capabilities"] == [c for c in spec["capabilities"] if c["name"] in refs]
    for name in list(refs):
        refs.update(spec["lifecycle"].get(name, {}).values())
    assert detail["tools"] == [t for t in spec["tools"] if t["name"] in refs]
    get(server, key, "?mode=scenario&scenario_id=nonexistent", 404)
    assert get(server, key) == (full, total)
    return spec


def test_sandboxes_and_registry(tmp_path):
    products = []
    for mode in ("CONTROL_READ_ONLY", "CONTRACT_SNAPSHOT", "DETERMINISTIC_SANDBOX"):
        key = mode.lower()
        path = tmp_path / (key + ".json")
        _write_bundle(path, provenance=mode)
        products.append(dict(type="contract", id=key, bundle_path=path.name, provenance=mode))
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"products": products}))
    with running(serve(port=0, registry_file=str(registry))) as server:
        for key in factories():
            check_product(server, key, "builtin_sandbox")
        for product in products:
            check_product(server, product["id"], "registry_contract_bundle")
        detail, _ = get(
            server, "demo_editorial_assistant", "?mode=scenario&scenario_id=draft_publish_update"
        )
        assert {t["name"] for t in detail["tools"]} == {
            phase + "_draft_publish_update" for phase in ("plan", "apply", "verify", "rollback")
        }


def test_native_and_tool_labels(backend):  # noqa: F811
    backend.contract["constraints"]["limitations"].append("x" * 101000)
    with running(serve(port=0, shadowpacer_url=backend.url)) as server:
        key = "shadowpacer_live"
        assert get(server, key)[1] > 100000
        live = check_product(server, key, "builtin_live")
        specs = [
            get(server, k)[0]["agentx"]
            for k in ("quickstart_release_gate", "demo_editorial_assistant", "matryoshka")
        ] + [live, {}]
        backend.rows[0]["question"] = "Read /private/data"
        backend.contract["summary"] = "token=" + "sensitive"
        backend.rows.extend(
            dict(backend.rows[1], id=f"extra_{i}", question="\u2603" * 120) for i in range(150)
        )
        brief, length = get(server, key, "?mode=brief")
        assert brief["truncated"] and length <= 2048
        assert "/private" not in str(brief) and "sensitive" not in str(brief)

    node = shutil.which("node")
    if not node:
        pytest.skip("Node required to execute Explorer JavaScript")
    html = (ROOT / "playground/static/index.html").read_text(encoding="utf8")
    helper = html[html.index("function toolCountLabel") : html.index("function draw()")]
    script = (
        helper
        + 'console.log(JSON.stringify(JSON.parse(require("fs").readFileSync(0)).map(toolCountLabel)))'
    )
    output = subprocess.run(
        [node, "-e", script],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        input=json.dumps(specs),
        text=True,
        capture_output=True,
        check=True,
    )
    assert json.loads(output.stdout) == [
        "(1 capability, 4 tools)",
        "(3 capabilities, 8 tools)",
        "(21 capabilities, 26 tools)",
        "(1 capability, 2 tools)",
        "(0 capabilities, 0 tools)",
    ]


def test_invalid_queries_fail_before_discovery():
    with running(serve(port=0)) as server:
        for query in (
            "mode=bogus",
            "mode=",
            "mode=brief&mode=brief",
            "mode=brief&x=1",
            "mode=brief&scenario_id=x",
            "scenario_id=x",
            "mode=scenario",
            "mode=scenario&scenario_id=",
            "mode=scenario&scenario_id=a%2Fb",
            "mode=scenario&scenario_id=%FF",
            "mode=scenario&scenario_id=one&scenario_id=two",
        ):
            get(server, "matryoshka", "?" + query, 400)
        assert not server.discovery


def test_product_id_length_boundary():
    url = "=http://127.0.0.1:8080"
    assert parse_live_product_arg("a" * 64 + url).id == "a" * 64
    with pytest.raises(ValueError, match="Invalid live product"):
        parse_live_product_arg("a" * 65 + url)


@pytest.mark.parametrize("separator", ["%2F", "%5C", "%2f", "%5c"])
def test_encoded_path_label(separator):
    assert not _public_label(f"private{separator}data")


def test_brief_skips_oversized_entry_without_spending_budget():
    spec = {
        "mode": "CONTRACT_SNAPSHOT",
        "origin": "registry_contract_bundle",
        "scenarios": [{"id": "first"}, {"id": "second"}],
        "capabilities": [{"name": "a" * 3000}, {"name": "small"}],
        "tools": [],
    }
    brief = brief_index("p" * 64, spec)
    assert brief["truncated"] and size(brief) <= 2048
    assert brief["capability_ids"] == ["small"]
    assert [row["id"] for row in brief["scenarios"]] == ["first", "second"]


@pytest.mark.parametrize(
    "label",
    [
        "BA/TA",
        "independent BA/TA verification",
        "R/W access",
        "Owner and BA/TA verdicts",
    ],
)
def test_public_label_preserves_prose_acronyms(label):
    assert _public_label(label) == label


@pytest.mark.parametrize(
    "label",
    [
        "etc/passwd",
        "dimkk/shadowpacer",
        "C:\\Users\\x",
        "C:" + "/" + "Users/x",
        "a%2Fb",
        "a%2fb",
        "a%5Cb",
        "a%5cb",
        "../secret",
        "BA/TA/QA",
        "http://x/y",
        "https://example.invalid/a",
        "file:///etc/passwd",
        "a/b/c",
        "src/foo.py",
        "/BA/TA",
        "BA/TA/",
        "BA\\TA",
    ],
)
def test_public_label_rejects_paths_and_urls(label):
    assert _public_label(label) == ""


def test_brief_summary_keeps_prose_acronym_within_budget():
    summary = (
        "Faithful translation of owner intent into Plan-First keeper work, "
        "independent gate review and BA/TA verification."
    )
    spec = {
        "mode": "CONTRACT_SNAPSHOT",
        "origin": "registry_contract_bundle",
        "summary": summary,
        "value": {"outcome": summary},
        "scenarios": [],
        "capabilities": [],
        "tools": [],
    }
    brief = brief_index("advisor", spec)
    assert brief["summary"]
    assert "BA/TA" in brief["summary"]
    assert size(brief) <= 2048
