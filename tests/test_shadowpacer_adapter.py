"""Cold discovery and deterministic replay of the public execution boundary."""

import pytest
from playground.discovery import Probe, discover, factories
from playground.runner import run

from examples.adapters._shadowpacer_sandbox import WEEK, rollup
from examples.adapters.shadowpacer_adapter import build_app
from sobol_agentx import CallerContext, canonical_json_bytes

WRITER = CallerContext(
    subject="operator", permissions=frozenset({"control:write", "economics:write"})
)
PROHIBITED = {
    "auto_classify_task_complexity_or_downgrade_model",
    "override_weekly_pacing_strategy",
    "extract_or_pool_native_harness_credentials",
    "fabricate_usd_or_tokens_from_unknown_or_percent",
}


def test_cold_contract_and_all_index_budgets():
    sizes = {
        key: len(canonical_json_bytes(make().build_capability_index()))
        for key, make in factories().items()
    }
    assert len(sizes) >= 8 and max(sizes.values()) <= 2048
    spec = discover(build_app())
    stories = spec["scenarios"]
    assert len(stories) == 14
    assert {s["id"] for s in stories if s["status"] == "gated"} == {
        "execute_policy_change_safely",
        "attribute_multi_turn_work_unit",
    }
    assert {s["id"] for s in stories if s["status"] == "unsupported"} == PROHIBITED
    assert [sum(tag in s["tags"] for s in stories) for tag in ("P0", "P1", "P2")] == [5, 3, 2]
    verification = spec["verification"]
    assert verification["status"] == "NOT_RUN" and not verification["evidence"]
    assert {c["scenario"] for c in verification["comparisons"]} == {
        s["id"] for s in stories
    } - PROHIBITED
    assert all(
        c["status"] == "NOT_RUN" and c["repetitions"] is None for c in verification["comparisons"]
    )
    writer = build_app(caller=WRITER)
    for story in discover(writer)["scenarios"]:
        key = story["id"]
        if key in PROHIBITED:
            assert story["status"] == "unsupported" and not story["capability_refs"]
            assert Probe(writer).call(key, {})["code"] == "E_TOOL_NOT_FOUND"
            continue
        assert story["status"] == "supported"
        assert story["guidance"]["gap_policy"]
        for step in story["guidance"]["steps"]:
            assert all(step.values())
        for i in range(len(story["examples"])):
            result = run(build_app(caller=WRITER), key, example=i)
            assert result["passed"] and result["receipt"]["recorded"], result["checks"]


def test_probe_health_rollup_and_uncertain_holds():
    p = Probe(build_app())
    data = p.call("quota_forecast", {})["data"]
    assert data["weekly_rollup"]["used"] == WEEK == 10080
    assert rollup([1] * 500)["used"] is None
    assert rollup(range(WEEK))["used"] == sum(range(WEEK))
    windows = data["windows"]
    assert {w["period"] for w in windows if w["probe"] == "official_usage"} == {
        "rolling",
        "monthly",
        "weekly",
    }
    assert all(w["limit_source"] == "provider_observed" for w in windows)
    for status in ("COLLECTOR_OFFLINE", "STALE"):
        w = next(w for w in windows if w["status"] == status)
        assert w["remaining"] is w["used"] is None and not w["quota_exhausted"]
    assert any(w["quota_exhausted"] and w["remaining"] == 0 for w in windows)
    assert p.call("list_uncertain_holds", {})["data"][0]["state"] == "UNCERTAIN"
    assert p.call("ledger_doctor", {})["data"]["auto_released"] == 0
    assert (
        p.call("export_calibration_pack", {"as_of_utc": "2026-01-07T00:00:00Z", "window_days": 7})[
            "data"
        ]["completed"]
        == 1
    )


def test_provenance_and_admission():
    p = Probe(build_app())
    for case, actual in (("match", "demo"), ("omitted", None), ("mismatch", "demo-small")):
        fact = p.call("inspect_usage_fact", {"request_id": case})["data"]
        assert fact["actual_model"] == actual
        assert fact["substitution_detected"] == (case == "mismatch")
        assert (
            fact["effort"] == "high"
            and fact["role_id"]
            and fact["priority_tier"]
            and fact["task_class"]
        )
    for args in ({}, {"model": "demo", "grade": "HIGH"}):
        assert p.call("explain_route", args)["code"] == "E_DOMAIN_REJECTED"

    def route(**args):
        return p.call("explain_route", {"model": "demo", **args})["data"]

    assert route(model="unavailable")["error"] == "E_NO_APPROVED_CONNECTION"
    assert route(exhausted=True)["error"] == "E_QUOTA_EXHAUSTED"
    assert route(global_inflight=4)["selected_connection_id"] is None
    assert route(primary_inflight=2)["selected_connection_id"] == "reserve"
    assert route(primary_inflight=2, reserve_inflight=2)["selected_connection_id"] is None
    for elapsed, selected in ((59, "reserve"), (60, "primary")):
        result = route(throttled=True, elapsed_seconds=elapsed)
        assert result["selected_connection_id"] == selected and result["upstream_model"] == "demo"
    assert route(throttled=True, reserve_inflight=2, elapsed_seconds=55)["Retry-After"] == 5
    assert p.call("harness_pacing_advice", {"traffic_class": "interactive"})["data"]["admitted"]
    for args in (
        {"pack": "missing"},
        {"pack": "interactive-v1"},
        {"event": "scanner_error"},
        {"event": "secret_marker"},
    ):
        assert not p.call("audit_dlp_events", args)["data"]["allowed"]


@pytest.mark.parametrize(
    "resource,expected", [("api_usd", 0.01998), ("tokens", 11350), ("requests", 2)]
)
def test_arc_coverage_and_external_acceptance(resource, expected):
    p = Probe(build_app())

    def arc(unit, stale=False):
        return p.call(
            "accepted_result_cost",
            {"resource": resource, "work_unit_id": unit, "rate_card_stale": stale},
        )["data"]

    for unit in ("partial", "pending"):
        result = arc(unit)
        assert result["state"] == "UNKNOWN" and result["accepted_result_cost"] is None
        assert not result["accepted_inferred_from_http_status"]
    assert arc("paired")["accepted_result_cost"] == pytest.approx(expected)
    assert arc("paired", True)["accepted_result_cost"] == (
        None if resource == "api_usd" else expected
    )


def test_policy_fence_and_outcome_receipts():
    p = Probe(build_app(caller=WRITER))
    args = {"proposed_document": {"max_inflight": 1}, "reason": "limit"}
    assert Probe(build_app()).call("plan_config", args)["status"] == 403
    assert not p.call("plan_config", args | {"proposed_document": {"password": "invalid"}})["ok"]

    def plan(name, params):
        return p.call("plan_" + name, params)["lifecycle"]["plan_handle"]

    before = p.call("validate_config", {})["data"]["document_sha256"]
    first, stale = plan("config", args), plan("config", args)
    assert p.call("apply_config", first)["data"]["verified_readback"]
    assert p.call("apply_config", stale)["code"] == "E_REVISION_CONFLICT"
    assert (
        p.call("rollback_config", {"plan_id": first["plan_id"], "expected_revision": 1})["data"][
            "document_sha256"
        ]
        == before
    )
    unit = {"work_unit_id": "review"}
    assert p.call(
        "apply_create_work_unit", plan("create_work_unit", unit | {"task_class": "review"})
    )["ok"]
    event = unit | {
        "authority": "reviewer",
        "evidence_ref": "receipt-1",
        "outcome_kind": "accepted",
        "accepted_units": 1,
    }
    for bad in ({"accepted_units": 0}, {"outcome_kind": "rework"}):
        assert not p.call("plan_record_outcome", event | bad)["ok"]
    handle = plan("record_outcome", event)
    assert p.call("apply_record_outcome", handle)["ok"]
    assert p.call("apply_record_outcome", handle)["idempotent_replay"]
    assert (
        p.call("accepted_result_cost", unit | {"resource": "requests"})["data"][
            "accepted_result_cost"
        ]
        == 2
    )
