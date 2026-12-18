"""Offline discovery, treatment symmetry and submission format regressions."""

import json

import pytest
from benchmarks import matryoshka_value_benchmark as mat
from benchmarks import shadowpacer_value_benchmark as pacer
from playground.discovery import Probe, size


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
        (mat, "B3", ["matryoshka_check_guard"], 1792),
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
    assert extra[0]["function"]["parameters"] == listed["agentx_discover"]["inputSchema"]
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
        for text in (system, discovery["description"]):
            assert 'Start with {"mode": "compact"}' in text and '{"scenario_id": "..."}' in text
            assert "Use {} only if you need the full catalog" in text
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
