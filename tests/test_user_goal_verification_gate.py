"""Product readiness needs live outcomes for the complete release scope."""

from copy import deepcopy
from datetime import timedelta

import pytest
from jsonschema import Draft202012Validator

from examples.quickstart_new_product.app import build_app
from sobol_agentx import (
    ProductVerification,
    Scenario,
    accepts_product,
    load_bundled_schema,
    validate_document,
)
from tests.test_l1_schemas import POSITIVE
from tests.test_runtime_evidence import NOW, event, runtime  # noqa: F401

SCHEMA = "agentx-contract.v2"


@pytest.fixture
def release(runtime):  # noqa: F811
    contract = deepcopy(POSITIVE[SCHEMA])
    goal = contract["scenarios"][0]
    goal.update(
        kind="user_goal",
        expected_outcome="The operator sees service health.",
        acceptance_criteria=["The displayed status matches the service."],
    )
    contract["scenarios"].append(dict(goal, id="review"))
    attestations = []
    events = []
    for scenario, evidence in zip(
        contract["scenarios"], ("live_acceptance", "live_paired_eval"), strict=True
    ):
        record = event("A")
        record.scenario_id = scenario["id"]
        record.evidence_class = evidence
        events.append(record)
        attestations.append(
            {
                "attestation_id": "readback_" + scenario["id"],
                "scenario_id": scenario["id"],
                "evidence_class": evidence,
                "user_goal_attainment": {"status": "PASSED"},
                "provenance": "independent_review",
                "method": "readback",
                "runtime_digest": runtime["artifact_digest"],
            }
        )
    verification = ProductVerification(
        "Review",
        ("Status matches",),
        "PASSED",
        ("Independent readback",),
        runtime_conformance=runtime,
        scenario_attestations=tuple(attestations),
    )
    contract["verification"] = verification.to_dict()
    attestations.clear()
    return dict(
        contract=contract,
        goal_scope_id="A",
        events=events,
        observations=[runtime, dict(runtime, runtime_artifact_id="worker")],
        required_scenario_ids=["check_health", "review"],
        required_components={"catalog": "sha256:abc", "worker": "sha256:abc"},
        now=NOW,
    )


def test_live_release(release):
    assert accepts_product(**release)
    release["contract"]["scenarios"].append(
        dict(id="ping", title="Ping", kind="technical_operation", status="supported")
    )
    assert accepts_product(**release)


def test_sdk_summary_and_detail():
    app = build_app()
    for details in (False, True):
        scenario = app.contract_summary(include_details=details)["scenarios"][0]
        assert scenario["kind"] == "user_goal"
        assert scenario["expected_outcome"] and scenario["acceptance_criteria"]
    with pytest.raises(ValueError):
        Scenario("review", "Review", "Decide", kind="user_goal")


@pytest.mark.parametrize(
    "key,value",
    [
        ("expected_outcome", None),
        ("expected_outcome", " "),
        ("acceptance_criteria", None),
        ("acceptance_criteria", []),
        ("acceptance_criteria", ["valid", " "]),
        ("kind", "other"),
    ],
)
def test_user_goal_shape(release, key, value):
    contract = release["contract"]
    goal = contract["scenarios"][0]
    if value is None:
        del goal[key]
    else:
        goal[key] = value
    assert validate_document(contract, SCHEMA).errors
    assert not Draft202012Validator(load_bundled_schema(SCHEMA)).is_valid(contract)
    assert not accepts_product(**release)


def test_legacy_and_not_run(release):
    contract = release["contract"]
    del contract["scenarios"][0]["kind"]
    errors = validate_document(contract, SCHEMA).errors
    assert errors
    assert any(err.field_path == "/scenarios/0" and "kind" in err.message for err in errors)
    assert not accepts_product(**release)
    contract["scenarios"][0]["kind"] = "user_goal"
    contract["verification"] = deepcopy(POSITIVE[SCHEMA]["verification"])
    assert not validate_document(contract, SCHEMA).errors
    assert not accepts_product(**release)


@pytest.mark.parametrize(
    "case",
    [
        "empty",
        "technical",
        "duplicate",
        "downgrade",
        "filtered",
        "gated",
        "no_goals",
        "missing_goal",
        "missing_event",
        "wrong_scope",
        "replay",
    ],
)
def test_incomplete_scope(release, case):
    contract = release["contract"]
    scenarios = contract["scenarios"]
    if case == "empty":
        scenarios.clear()
    elif case == "technical":
        for row in scenarios:
            row["kind"] = "technical_operation"
    elif case == "duplicate":
        scenarios.append(scenarios[0])
    elif case == "downgrade":
        scenarios[0]["kind"] = "technical_operation"
    elif case == "filtered":
        contract["tag"] = "subset"
    elif case == "gated":
        scenarios[0]["status"] = "gated"
    elif case == "no_goals":
        release["required_scenario_ids"] = []
    elif case == "missing_goal":
        scenarios.pop()
    elif case == "missing_event":
        release["events"].pop()
    elif case == "wrong_scope":
        release["events"][0].goal_scope_id = "B"
    else:
        contract["provenance"] = "RECORDED_REPLAY"
    assert not accepts_product(**release)


@pytest.mark.parametrize("label", ["smoke", "mock", "schema", "unit-test"])
def test_claim_alone_cannot_pass(release, label):
    contract = release["contract"]
    verification = contract["verification"]
    verification["evidence"] = [label]
    for field in ("runtime_conformance", "scenario_attestations"):
        saved = verification.pop(field)
        assert validate_document(contract, SCHEMA).errors
        assert not accepts_product(**release)
        verification[field] = saved
    verification["scenario_attestations"] = []
    assert not accepts_product(**release)


@pytest.mark.parametrize(
    "change",
    [
        {"attestation_id": "readback_review"},
        {"attestation_id": None},
        {"runtime_digest": "sha256:old"},
        {"runtime_digest": None},
        {"evidence_class": "sandbox_diagnostic"},
        {"evidence_class": "live_paired_eval"},
        {"user_goal_attainment": {"status": "FAILED"}},
        {"scenario_id": "other"},
    ],
)
def test_unverified_attestation(release, change):
    attestation = release["contract"]["verification"]["scenario_attestations"][0]
    for key, value in change.items():
        if value is None:
            del attestation[key]
        else:
            attestation[key] = value
    assert not accepts_product(**release)


@pytest.mark.parametrize(
    "change",
    [
        {"goal_scope_ids": ["B"]},
        {"drift_status": "UNKNOWN"},
        {"drift_status": "BYPASS"},
        {"loaded_revision_digest": "sha256:old"},
        {"loaded_revision_digest": "sha256:old", "artifact_digest": "sha256:old"},
        {"attestation_mode": "boot_file_hash_proxy"},
        {"runtime_artifact_id": "other"},
    ],
)
def test_bad_runtime(release, change):
    release["observations"][0].update(change)
    assert not release["events"][0].accepts_goal("A", release["observations"], now=NOW)
    assert not accepts_product(**release)


def test_coverage_and_time(release):
    record = release["events"][0]
    observations = release["observations"]
    assert not record.accepts_goal("A", [], now=NOW)
    assert not accepts_product(**dict(release, observations=[]))
    assert not accepts_product(**dict(release, now=NOW + timedelta(seconds=60)))
    assert not accepts_product(**dict(release, now=NOW - timedelta(seconds=1)))
    assert not accepts_product(**dict(release, required_components={}))
    observations.pop()
    assert not record.accepts_goal(
        "A", observations, required_components=release["required_components"], now=NOW
    )
    assert not accepts_product(**release)


def test_config_and_event_binding(release):
    record = release["events"][0]
    release["observations"][0]["config_digest"] = "sha256:changed"
    assert not accepts_product(**release)
    record.runtime_provenance["config_digest"] = "sha256:def"
    assert not record.accepts_goal("A", release["observations"], now=NOW)
