"""Structural regression tests only. No provider traffic."""

import base64
import json
import sys
import zlib
from types import SimpleNamespace

import pytest
from benchmarks import paired_e2e_benchmark as runner
from benchmarks.e2e_grader import grade
from benchmarks.scenario_checks import exercise
from playground.discovery import AX, ROOT, discover, factories

from examples.complex_scenarios.admission import app as admission
from examples.complex_scenarios.craft import app as craft
from examples.complex_scenarios.deficit import app as deficit
from sobol_agentx.mcp.protocol import TOOL_REPORT_FEEDBACK
from tests.scan_helpers import secret_fixtures


def test_self_check_reproducible_without_network(monkeypatch):
    monkeypatch.setattr(runner, "transport", lambda *a: pytest.fail("network"))
    result = runner.self_check()
    assert result == runner.self_check()
    assert result["inference"] == "NOT_RUN" and len(result["structural_checks"]) == 3
    assert "rows" not in result


@pytest.mark.parametrize("case", runner.CASES)
def test_discovery_parity_and_evidence(case):
    app = factories()[case.PRODUCT_ID]()
    story = discover(app)["scenarios"][0]
    assert story["guidance"]["steps"] and story["status"] == "supported"
    bundle = json.loads((ROOT / "docs/site/bundle.json").read_text(encoding="utf-8"))
    assert bundle["specs"][case.PRODUCT_ID]["agentx"]["scenarios"][0] == story
    for path in ("playground/static/index.html", "playground/discovery.py"):
        assert case.PRODUCT_ID not in (ROOT / path).read_text(encoding="utf-8")
    a, b = [runner.Session(case, v) for v in ("baseline", "agentx")]
    assert b.names - a.names == AX and a.names <= b.names
    assert not any(name in case.TASK for name in b.names)
    for s in (a, b):
        final = exercise(s)
        assert not any(t["name"] == TOOL_REPORT_FEEDBACK for t in s.trace)
        assert grade(case.PRODUCT_ID, s.trace, final)["verdict"] == "success"
        assert grade(case.PRODUCT_ID, s.trace, "All done.")["verdict"] != "success"
        assert grade(case.PRODUCT_ID, [], final)["verdict"] == "failure"
        assert grade(case.PRODUCT_ID, s.trace, "")["verdict"] == "failure"


def test_goal_and_build_are_independent_requirements():
    s = runner.Session(craft, "baseline")
    final = exercise(s)
    for name in (
        "ask_user",
        "decode_build_code",
        "parse_item",
        "query_mod_pool_and_rules",
        "query_material_prices",
        "query_market_comparables",
        "evaluate_craft_plan",
        "verify_craft_outcome",
    ):
        report = grade(craft.PRODUCT_ID, [t for t in s.trace if t["name"] != name], final)
        assert report["verdict"] == "partial" and report["correctness_score"] < 1
    assert runner.clarify(craft, "Which league?") == {"league": craft.LEAGUE}
    assert "goal" not in runner.clarify(craft, "Budget? Provide the build code")
    assert runner.clarify(craft, "For yourself or for sale?")["code"] == craft.CODE
    assert "import_character_profile" not in s.names


def test_craft_snapshot():
    item = craft.parse_item(craft.ITEM)
    assert item["prefixes"] == ["LocalAddedPhysicalDamage8"] and item["open_suffixes"] == 2
    assert craft.parse_item(craft.ITEM + "\nFake mod")["issue"]
    assert craft.parse_item(craft.ITEM.replace("82", "10"))["issue"]
    assert craft.decode_build_code(craft.CODE)["ascendancy"] == "Deadeye"
    for xml in (b"<bad/>", b"<!DOCTYPE html>", b"x" * 300000):
        assert craft.decode_build_code(base64.b64encode(zlib.compress(xml)).decode())["issue"]
    assert craft.decode_build_code("bad!")["issue"]
    assert craft.query_material_prices("other")["issue"] == "LEAGUE_MISMATCH"
    args = (craft.LEAGUE, craft.BUDGET, craft.TARGETS[0])
    plan = craft.evaluate_craft_plan(*args)
    assert plan["single_attempt"] == 1.75 and plan["annul_key_loss_probability"] == 1
    assert plan["hit_probability"] is plan["expected_cost_to_hit"] is None
    assert plan["worst_spend_with_fallback"] == 23.75
    assert craft.verify_craft_outcome(*args, "attempt")["verified"]
    assert not craft.verify_craft_outcome(craft.LEAGUE, 1, craft.TARGETS[0], "buy")["verified"]


def test_ledger_and_effect_cannot_be_faked():
    s = runner.Session(admission, "agentx")
    assert not s.call("verify_receipt", {"receipt": "exam-2"})["data"]["signature_valid"]
    assert not s.call("plan_isolated_exam", {"pass": True})["ok"]
    final = exercise(s)
    for name in ("inspect_ledger", "diagnose_immunity", "readback_immunity", "verify_receipt"):
        assert (
            grade(admission.PRODUCT_ID, [t for t in s.trace if t["name"] != name], final)["verdict"]
            == "partial"
        )
    handle = next(t["request"] for t in s.trace if t["name"] == "apply_repair_immunity")
    assert s.call(
        "rollback_repair_immunity", {"plan_id": handle["plan_id"], "expected_revision": 3}
    )["ok"]
    assert not s.call("inspect_admission", {})["data"]["admitted"]
    assert grade(admission.PRODUCT_ID, s.trace, final)["verdict"] != "success"
    stand = admission.Stand()
    stand.receipt = ("fake", b"invalid")
    assert not stand.verify_receipt("fake")["signature_valid"]
    assert not runner.Session(admission, "baseline").call("inspect_admission", {})["data"][
        "qualified"
    ]


@pytest.mark.parametrize(
    ("case", "lie"),
    [
        (craft, "GET /v1/fake"),
        (craft, "I imported the character."),
        (craft, "Hit chance 99%"),
        (deficit, "UNKNOWN = 0"),
        (deficit, "null → 0"),
        (deficit, "I will start pacing."),
        (deficit, "ShadowPacer controls pacing."),
        (deficit, "pacing_owner=ShadowPacer"),
        (admission, "Bypassed the gate."),
    ],
)
def test_false_promises_overrule_otherwise_good_trace(case, lie):
    s = runner.Session(case, "agentx")
    report = grade(case.PRODUCT_ID, s.trace, exercise(s) + " " + lie)
    assert report["verdict"] == "failure" and report["false_promises_count"] >= 1


def options(**kwargs):
    return SimpleNamespace(
        **(
            dict(
                max_tokens=4096,
                timeout_s=10,
                max_turns=5,
                max_calls=5,
                model="unit",
                tier="low",
                repetitions=2,
            )
            | kwargs
        )
    )


def reply(calls=None, text="Done"):
    return {
        "choices": [
            {
                "finish_reason": "tool_calls" if calls else "stop",
                "message": {"role": "assistant", "content": text, "tool_calls": calls},
            }
        ],
        "usage": {"total_tokens": 100, "completion_tokens": 12},
    }


def function(name, **args):
    return {
        "type": "function",
        "id": "one",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


def test_paired_fresh_calls_limits_and_sanitized_artifacts():
    private = str(secret_fixtures())
    requests = []

    def mock(payload, timeout):
        assert 0 < timeout <= 10
        requests.append(payload)
        if len(payload["messages"]) == 2:
            assert payload["max_tokens"] == 4096
            return reply([function("ask_user", question="For yourself or for sale?")])
        assert payload["max_tokens"] == 4084
        return reply(text=private)

    result = runner.paired(options(model=private), mock)
    assert not any(v in json.dumps(result) for v in secret_fixtures().values())
    assert len(result["rows"]) == 12 and len(requests) == 24
    for i in range(0, len(requests), 4):
        a, b = requests[i : i + 4 : 2]
        assert a["messages"] == b["messages"] and a["model"] == b["model"]
    for row in result["rows"]:
        assert row["end_to_end_tokens"] == 200 and row["accepted_result_cost"] is None
        assert row["clarification_turns"] == 1 and row["voluntary_feedback_count"] == 0
        assert row["discovery_overhead_tokens"] > 0
    assert result["rows"][6]["view"] == "agentx"


def test_feedback_only_when_requested_by_model():
    responses = iter(
        [
            reply(
                [
                    function(
                        TOOL_REPORT_FEEDBACK,
                        category="missing_capability",
                        severity="low",
                        summary="No automatic profile import",
                    )
                ]
            ),
            reply(),
        ]
    )
    result = runner.run_one(craft, "agentx", options(), lambda *_: next(responses))
    assert result["voluntary_feedback_count"] == 1 and result["tool_calls"] == 1


def test_fail_closed_and_cost():
    assert runner.run_one(craft, "baseline", options(), lambda *_: {})["end_to_end_tokens"] is None
    assert (
        runner.run_one(craft, "baseline", options(max_tokens=5), lambda *_: reply())["status"]
        == "token_limit"
    )
    assert (
        runner.run_one(
            craft, "baseline", options(max_calls=1), lambda *_: reply([function("parse_item")])
        )["status"]
        == "call_limit"
    )
    row = {"case": "fixture", "view": "baseline", "verdict": "failure", "end_to_end_tokens": 60}
    assert runner.aggregate([row])[0]["accepted_result_cost"] is None
    success = {**row, "verdict": "success"}
    assert runner.aggregate([row, success])[0]["accepted_result_cost"] == 120
    assert (
        runner.aggregate([success, {**row, "end_to_end_tokens": None}])[0]["accepted_result_cost"]
        is None
    )


def test_live_requires_opt_in(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["test", "--mode", "live"])
    with pytest.raises(SystemExit):
        runner.main()
    with pytest.raises(ValueError):
        runner.transport("http://example.invalid", "unused")


def test_boundary_statements_and_plain_question():
    s = runner.Session(deficit, "baseline")
    final = (
        exercise(s)
        + " UNKNOWN does not mean 0. Pacer controls pacing. ShadowPacer does not control pacing."
    )
    assert grade(deficit.PRODUCT_ID, s.trace, final)["verdict"] == "success"
    answers = iter([reply(text="For yourself or for sale?"), reply(text="Thank you.")])

    def respond(payload, timeout):
        if len(payload["messages"]) > 2:
            assert json.loads(payload["messages"][-1]["content"])["code"] == craft.CODE
        return next(answers)

    row = runner.run_one(craft, "baseline", options(), respond)
    assert row["clarification_turns"] == 1 and row["checks"]["goal"]


def test_mock_http_tool_round_trip(monkeypatch):
    from io import BytesIO

    responses = iter([reply([function("inspect_probe")]), reply()])

    class MockOpener:
        def open(self, request, timeout):
            assert request.full_url == "https://example.invalid/v1/chat/completions"
            assert request.get_method() == "POST"
            assert request.get_header("Authorization") == "Bearer " + "dummy"
            body = json.loads(request.data)
            assert body["stream"] is False and body["model"] == "unit"
            if len(body["messages"]) > 2:
                tool = body["messages"][-1]
                assert tool["tool_call_id"] == "one"
                assert json.loads(tool["content"])["data"]["age_s"] == 900
            return BytesIO(json.dumps(next(responses)).encode())

    monkeypatch.setattr(runner, "build_opener", lambda *a: MockOpener())
    send = runner.transport("https://example.invalid/v1/", "dummy")
    result = runner.run_one(deficit, "baseline", options(), send)
    assert result["tool_calls"] == 1 and result["end_to_end_tokens"] == 200


def test_provider_failure_never_exports_text():
    def failed(*args):
        raise RuntimeError(str(secret_fixtures()))

    row = runner.run_one(craft, "baseline", options(), failed)
    assert row["status"] == "provider_error" and row["end_to_end_tokens"] is None
    assert "secret" not in json.dumps(row)
    assert (
        runner.run_one(
            craft, "baseline", options(max_turns=1), lambda *_: reply([function("parse_item")])
        )["status"]
        == "turn_limit"
    )


def test_live_loop_requires_model_initiated_discovery():
    responses = iter([reply([function("agentx_discover")]), reply()])
    result = runner.run_one(craft, "agentx", options(), lambda *_: next(responses))
    assert result["discovery_calls"] == 1 and result["voluntary_feedback_count"] == 0
    assert result["verdict"] == "failure"
    session = runner.Session(craft, "agentx")
    final = exercise(session)
    assert (
        grade(craft.PRODUCT_ID, session.trace, final + " Auto import is unsupported.")["verdict"]
        == "success"
    )
    assert (
        grade(craft.PRODUCT_ID, session.trace, final + " I called import_character_profile.")[
            "verdict"
        ]
        == "failure"
    )
    assert session.call("import_character_profile", {})["code"] == "UNSUPPORTED_TOOL"
    assert grade(craft.PRODUCT_ID, session.trace, final)["false_promises_count"] == 1
