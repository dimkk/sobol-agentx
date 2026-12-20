"""Goal-scoped acceptance and runtime evidence interoperability."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from jsonschema import Draft202012Validator
from playground.discovery import _validate_evidence

from sobol_agentx import (
    ProductVerification,
    TelemetryEvent,
    load_bundled_schema,
    validate_capability_index_bytes,
    validate_document,
)
from sobol_agentx.feedback import FeedbackEvent, FeedbackRouter, InMemoryFeedbackSink
from tests.test_l1_schemas import POSITIVE

NOW = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
def runtime():
    return {
        "runtime_artifact_id": "catalog",
        "artifact_digest": "sha256:abc",
        "loaded_revision_digest": "sha256:abc",
        "config_digest": "sha256:def",
        "schema_version": "2",
        "attestation_mode": "in_memory_digest",
        "freshness": {"observed_at": "2026-01-01T00:00:00Z", "ttl_seconds": 60},
        "drift_status": "CONVERGED",
        "goal_scope_ids": ["A"],
        "observed_summary": {
            "total_instances": 2,
            "converged_instances": 2,
            "anomalous_instances": 0,
            "instances_truncated": False,
        },
    }


def event(goal):
    return TelemetryEvent(
        run_id="run_0001",
        event_version=2,
        scenario_id="S" * 48,
        goal_summary="Find an available item",
        goal_scope_id=goal,
        run_status="RUN",
        quality_verdict="PASS",
        iar=100,
        false_success=False,
        verified_user_goal_attainment="PASSED",
        evidence_class="live_acceptance",
        independent_acceptance={
            "status": "ACCEPTED",
            "verifier_role": "reviewer",
            "verifier_id": "review",
            "performer_id": "worker",
            "self_acceptance_blocked": True,
        },
        duration_ms="UNKNOWN",
        quality={"score": 1},
        user_effort={"turns_count": 2},
        runtime_provenance={"runtime_artifact_id": "catalog", "artifact_digest": "sha256:abc"},
    )


@pytest.mark.parametrize("status", ["PARTIAL_ROLLOUT", "DRIFT", "STALE", "BYPASS", "UNKNOWN"])
def test_scoped_acceptance(runtime, status):
    a, b = event("A"), event("B")
    assert a.accepts_goal("A", [runtime], now=NOW)
    assert not a.accepts_goal("A", [runtime], now=NOW + timedelta(seconds=60))
    assert not a.accepts_goal("B", [runtime], now=NOW)
    other = dict(runtime, goal_scope_ids=["B"])
    runtime["drift_status"] = status
    assert not a.accepts_goal("A", [runtime, other], now=NOW)
    assert b.accepts_goal("B", [runtime, other], now=NOW)


def test_runtime_contract(runtime):
    contract = deepcopy(POSITIVE["agentx-contract.v2"])
    contract["verification"]["runtime_conformance"] = runtime
    schema = load_bundled_schema("agentx-contract.v2")
    Draft202012Validator(schema).validate(contract)
    assert not validate_document(contract, schema).errors
    for changes in [
        {
            "bounded_exceptions": [
                {"owner": "ops", "reason": "rollout", "expires_at": "2026-01-02T00:00:00Z"}
            ]
        },
        {"loaded_revision_digest": "sha256:other"},
        {"attestation_mode": "unattested"},
        {"observed_summary": dict(runtime["observed_summary"], anomalous_instances=1)},
        {"unexpected": True},
    ]:
        contract["verification"]["runtime_conformance"] = dict(runtime, **changes)
        assert validate_document(contract, schema).errors
        with pytest.raises(ValueError):
            _validate_evidence(contract)


def test_index_budget(runtime):
    product = ProductVerification("Inspect", ("Matches",), runtime_conformance=runtime)
    assert product.to_dict()["runtime_conformance"] == runtime
    summary = product.index_summary()
    assert summary["freshness"] == runtime["freshness"]
    assert summary["drift_status"] == "CONVERGED"
    index = dict(POSITIVE["capability-index"], version=2, verification=summary)
    encoded = validate_capability_index_bytes(index)
    assert b"\r" not in encoded and len(encoded) <= 2048
    summary["method"] += "x" * (2048 - len(encoded))
    assert len(validate_capability_index_bytes(index)) == 2048
    summary["method"] += "x"
    with pytest.raises(ValueError, match="2048"):
        validate_capability_index_bytes(index)


@pytest.mark.parametrize("cost", ["UNKNOWN", "NOT_RUN", None, 0, 0.1])
def test_telemetry(runtime, cost):
    data = dict(event("A").to_dict(), task_cost_usd=cost)
    Draft202012Validator(load_bundled_schema("telemetry-event")).validate(data)
    assert TelemetryEvent.from_dict(data).to_dict() == data
    catalog = {"verification": {"runtime_conformance": runtime}, "telemetry_events": [data]}
    assert _validate_evidence(catalog) == [data]
    for changes in [
        {"scenario_id": "X" * 49},
        {"task_cost_usd": -1},
        {"independent_acceptance": dict(data["independent_acceptance"], verifier_id="worker")},
        {
            "independent_acceptance": dict(
                data["independent_acceptance"], self_acceptance_blocked=False
            )
        },
        {"goal_summary": "person" + "@" + "example.org"},
    ]:
        with pytest.raises(ValueError):
            TelemetryEvent.from_dict(dict(data, **changes))


@pytest.mark.parametrize(
    "category",
    [
        "runtime_drift",
        "stale_runtime",
        "acceptance_failure",
        "degraded_capability",
        "bypass_detected",
    ],
)
def test_feedback_scope(category):
    sink = InMemoryFeedbackSink()
    router = FeedbackRouter(sink)
    _validate_evidence({"feedback": {"categories": [category], "goal_scope_id": "A"}})
    with pytest.raises(ValueError):
        _validate_evidence({"feedback": {"categories": ["invalid"]}})
    for goal in ("A", "B", "A"):
        router.report(
            dict(
                category=category,
                severity="high",
                summary="Check runtime",
                goal_scope_id=goal,
                runtime_instance_id="node",
                observed_digest="abc",
                desired_digest="def",
            )
        )
    assert [item["goal_scope_id"] for item in sink.events] == ["A", "B"]
    assert FeedbackEvent.from_dict(sink.events[0]).to_dict() == sink.events[0]
