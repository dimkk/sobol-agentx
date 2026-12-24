"""Unit tests for WP-ACC-1 schema and validator hardening."""

from __future__ import annotations

from copy import deepcopy

import pytest
from jsonschema import Draft202012Validator

from sobol_agentx import TelemetryEvent, load_bundled_schema, validate_document
from sobol_agentx._validation import supported
from sobol_agentx.schema import _independent_acceptance_violations
from tests.test_l1_schemas import POSITIVE
from tests.test_runtime_evidence import event as make_event

CONTRACT_SCHEMA = "agentx-contract.v2"
TELEMETRY_SCHEMA = "telemetry-event"

CANONICAL_STATUSES = (
    "PASSED",
    "FAILED",
    "PARTIAL",
    "BLOCKED",
    "UNKNOWN",
    "NOT_RUN",
    "NOT_PROVEN",
    "STALE",
    "INVALID",
)
HUMAN_CHANNELS = (
    "direct_chat",
    "telegram",
    "publication_channel",
    "dashboard_ui",
    "external_mcp",
    "customer_output",
    "email_or_digest",
)
CHANNEL_KINDS = ("standard", "alert", "digest", "publication", "response")
FRESHNESS = {"observed_at": "2026-12-24T00:00:00Z", "ttl_seconds": 3600}


def _runtime_fixture() -> dict:
    return {
        "runtime_artifact_id": "catalog",
        "artifact_digest": "sha256:abc",
        "loaded_revision_digest": "sha256:abc",
        "config_digest": "sha256:def",
        "schema_version": "2",
        "attestation_mode": "in_memory_digest",
        "freshness": dict(FRESHNESS),
        "drift_status": "CONVERGED",
        "goal_scope_ids": ["A"],
        "observed_summary": {
            "total_instances": 1,
            "converged_instances": 1,
            "anomalous_instances": 0,
            "instances_truncated": False,
        },
    }


def _attestation_fixture(scenario_id: str = "check_health") -> dict:
    return {
        "attestation_id": "att_001",
        "scenario_id": scenario_id,
        "evidence_class": "live_acceptance",
        "user_goal_attainment": {"status": "PASSED"},
        "provenance": "independent_review",
        "method": "readback",
        "runtime_digest": "sha256:abc",
    }


def _user_goal_contract(**scenario_overrides) -> dict:
    contract = deepcopy(POSITIVE[CONTRACT_SCHEMA])
    contract["scenarios"][0] = {
        "id": "notify_owner",
        "title": "Notify owner in plain language",
        "kind": "user_goal",
        "human_facing": True,
        "channel": "telegram",
        "channel_kind": "alert",
        "status": "supported",
        "expected_outcome": "Human receives a clear, actionable message with no internal leaks.",
        "acceptance_criteria": ["Starts with plain-language summary and required action."],
        **scenario_overrides,
    }
    return contract


def _dual_telemetry(**acceptance_overrides) -> dict:
    data = make_event("A").to_dict()
    data["independent_acceptance"] = {
        "status": "ACCEPTED",
        "verifier_role": "dual_acceptor",
        "verifier_id": "ta-instance-01",
        "ta_verifier_id": "ta-instance-01",
        "ba_verifier_id": "ba-instance-02",
        "model_family": "antigravity/gemini-helium",
        "performer_id": "executor-01",
        "self_acceptance_blocked": True,
        **acceptance_overrides,
    }
    return data


def test_updated_schemas_satisfy_draft202012_and_closed_profile() -> None:
    for name in (CONTRACT_SCHEMA, TELEMETRY_SCHEMA):
        schema = load_bundled_schema(name)
        Draft202012Validator.check_schema(schema)
        assert supported(schema), name


@pytest.mark.parametrize("channel", HUMAN_CHANNELS)
@pytest.mark.parametrize("channel_kind", CHANNEL_KINDS)
def test_valid_user_goal_with_human_facing_channels(channel: str, channel_kind: str) -> None:
    contract = _user_goal_contract(channel=channel, channel_kind=channel_kind)
    Draft202012Validator(load_bundled_schema(CONTRACT_SCHEMA)).validate(contract)
    assert not validate_document(contract, CONTRACT_SCHEMA).errors


def test_backward_compatible_scenario_without_optional_human_fields() -> None:
    contract = deepcopy(POSITIVE[CONTRACT_SCHEMA])
    assert "human_facing" not in contract["scenarios"][0]
    assert "channel" not in contract["scenarios"][0]
    assert "channel_kind" not in contract["scenarios"][0]
    Draft202012Validator(load_bundled_schema(CONTRACT_SCHEMA)).validate(contract)
    assert not validate_document(contract, CONTRACT_SCHEMA).errors


@pytest.mark.parametrize("channel", HUMAN_CHANNELS)
def test_human_channel_rejects_human_facing_false(channel: str) -> None:
    contract = _user_goal_contract(channel=channel, human_facing=False)
    schema = load_bundled_schema(CONTRACT_SCHEMA)
    draft_errors = list(Draft202012Validator(schema).iter_errors(contract))
    assert draft_errors
    assert any("human_facing" in list(err.absolute_path) for err in draft_errors)
    errors = validate_document(contract, CONTRACT_SCHEMA).errors
    assert errors
    assert any(err.field_path == "/scenarios/0/human_facing" for err in errors)


@pytest.mark.parametrize("channel", HUMAN_CHANNELS)
def test_human_channel_allows_omitted_human_facing_for_compat(channel: str) -> None:
    contract = _user_goal_contract(channel=channel)
    del contract["scenarios"][0]["human_facing"]
    Draft202012Validator(load_bundled_schema(CONTRACT_SCHEMA)).validate(contract)
    assert not validate_document(contract, CONTRACT_SCHEMA).errors


def test_scenario_missing_kind_is_rejected() -> None:
    contract = _user_goal_contract()
    del contract["scenarios"][0]["kind"]
    assert not Draft202012Validator(load_bundled_schema(CONTRACT_SCHEMA)).is_valid(contract)
    errors = validate_document(contract, CONTRACT_SCHEMA).errors
    assert errors
    assert any(err.field_path == "/scenarios/0" and "kind" in err.message for err in errors)


@pytest.mark.parametrize(
    "overrides",
    [
        {"human_facing": "yes"},
        {"channel": "sms"},
        {"channel_kind": "raw_dump"},
    ],
)
def test_invalid_human_facing_channel_fields_rejected(overrides: dict) -> None:
    contract = _user_goal_contract(**overrides)
    assert not Draft202012Validator(load_bundled_schema(CONTRACT_SCHEMA)).is_valid(contract)
    assert validate_document(contract, CONTRACT_SCHEMA).errors


@pytest.mark.parametrize("status", CANONICAL_STATUSES)
def test_verification_accepts_all_nine_canonical_statuses(status: str) -> None:
    contract = deepcopy(POSITIVE[CONTRACT_SCHEMA])
    if status == "NOT_RUN":
        contract["verification"].update(status=status, evidence=[])
    elif status == "PASSED":
        contract["verification"].update(
            status=status,
            sub_status=None,
            evidence=["live_readback_ok"],
            runtime_conformance=_runtime_fixture(),
            scenario_attestations=[_attestation_fixture()],
        )
    else:
        contract["verification"].update(
            status=status,
            evidence=[f"observed_{status.lower()}"],
            freshness=dict(FRESHNESS),
        )
    Draft202012Validator(load_bundled_schema(CONTRACT_SCHEMA)).validate(contract)
    assert not validate_document(contract, CONTRACT_SCHEMA).errors


@pytest.mark.parametrize(
    "status,sub_status",
    [
        ("INVALID", "SUSPECT"),
        ("NOT_PROVEN", "INCONCLUSIVE"),
        ("UNKNOWN", "INCONCLUSIVE"),
        ("FAILED", None),
    ],
)
def test_verification_valid_sub_status_combinations(status: str, sub_status: str | None) -> None:
    contract = deepcopy(POSITIVE[CONTRACT_SCHEMA])
    contract["verification"].update(
        status=status,
        sub_status=sub_status,
        evidence=["recorded_observation"],
        freshness=dict(FRESHNESS),
    )
    Draft202012Validator(load_bundled_schema(CONTRACT_SCHEMA)).validate(contract)
    assert not validate_document(contract, CONTRACT_SCHEMA).errors


@pytest.mark.parametrize(
    "status,sub_status",
    [
        ("OK", None),
        ("SUSPECT", None),
        ("INCONCLUSIVE", None),
        ("INVALID", "MAYBE"),
        ("INVALID", 123),
        ("FAILED", "SUSPECT"),
        ("PASSED", "SUSPECT"),
        ("PASSED", "INCONCLUSIVE"),
        ("FAILED", "INCONCLUSIVE"),
    ],
)
def test_verification_rejects_invalid_status_or_sub_status(status: str, sub_status: object) -> None:
    contract = deepcopy(POSITIVE[CONTRACT_SCHEMA])
    verification = contract["verification"]
    verification.update(status=status, evidence=["obs"], freshness=dict(FRESHNESS))
    if sub_status is not None:
        verification["sub_status"] = sub_status
    if status == "PASSED":
        verification["runtime_conformance"] = _runtime_fixture()
        verification["scenario_attestations"] = [_attestation_fixture()]
    assert not Draft202012Validator(load_bundled_schema(CONTRACT_SCHEMA)).is_valid(contract)
    assert validate_document(contract, CONTRACT_SCHEMA).errors


@pytest.mark.parametrize("status", [s for s in CANONICAL_STATUSES if s != "NOT_RUN"])
def test_verification_requires_freshness_for_non_not_run(status: str) -> None:
    contract = deepcopy(POSITIVE[CONTRACT_SCHEMA])
    contract["verification"].update(status=status, evidence=["obs"])
    assert not Draft202012Validator(load_bundled_schema(CONTRACT_SCHEMA)).is_valid(contract)
    assert validate_document(contract, CONTRACT_SCHEMA).errors


@pytest.mark.parametrize(
    "mode",
    ["boot_file_hash_proxy", "provider_adapter_proxy", "unattested"],
)
def test_passed_verification_rejects_non_in_memory_attestation(mode: str) -> None:
    contract = deepcopy(POSITIVE[CONTRACT_SCHEMA])
    runtime = _runtime_fixture()
    runtime["attestation_mode"] = mode
    contract["verification"].update(
        status="PASSED",
        evidence=["live_readback_ok"],
        runtime_conformance=runtime,
        scenario_attestations=[_attestation_fixture()],
    )
    assert not Draft202012Validator(load_bundled_schema(CONTRACT_SCHEMA)).is_valid(contract)
    assert validate_document(contract, CONTRACT_SCHEMA).errors


@pytest.mark.parametrize(
    "bad_freshness",
    [
        {"observed_at": "2026-12-24T00:00:00Z"},
        {"observed_at": "2026-12-24T00:00:00Z", "ttl_seconds": 0},
        {"observed_at": "2026-99-99T00:00:00Z", "ttl_seconds": 60},
    ],
)
def test_verification_rejects_missing_ttl_or_bad_timestamp(bad_freshness: dict) -> None:
    contract = deepcopy(POSITIVE[CONTRACT_SCHEMA])
    contract["verification"].update(
        status="FAILED",
        evidence=["observed_failure"],
        freshness=bad_freshness,
    )
    assert validate_document(contract, CONTRACT_SCHEMA).errors

    passed = deepcopy(POSITIVE[CONTRACT_SCHEMA])
    runtime = _runtime_fixture()
    runtime["freshness"] = bad_freshness
    passed["verification"].update(
        status="PASSED",
        evidence=["live_readback_ok"],
        runtime_conformance=runtime,
        scenario_attestations=[_attestation_fixture()],
    )
    assert validate_document(passed, CONTRACT_SCHEMA).errors


def test_telemetry_dual_verifier_positive_and_legacy_compat() -> None:
    legacy = make_event("A").to_dict()
    Draft202012Validator(load_bundled_schema(TELEMETRY_SCHEMA)).validate(legacy)
    assert not validate_document(legacy, TELEMETRY_SCHEMA).errors

    dual = _dual_telemetry()
    Draft202012Validator(load_bundled_schema(TELEMETRY_SCHEMA)).validate(dual)
    assert not validate_document(dual, TELEMETRY_SCHEMA).errors
    assert TelemetryEvent.from_dict(dual).to_dict() == dual


@pytest.mark.parametrize(
    "overrides,expected_terms",
    [
        ({"ta_verifier_id": "ba-instance-02"}, ("ta_verifier_id", "ba_verifier_id")),
        ({"ta_verifier_id": "executor-01"}, ("ta_verifier_id", "performer_id")),
        ({"ba_verifier_id": "executor-01"}, ("ba_verifier_id", "performer_id")),
        ({"verifier_id": "executor-01"}, ("verifier_id", "performer_id")),
        ({"ta_verifier_id": "TA-01", "ba_verifier_id": "ta-01"}, ("ta_verifier_id", "ba_verifier_id")),
        ({"ta_verifier_id": "EXEC-01", "performer_id": "exec-01"}, ("ta_verifier_id", "performer_id")),
        ({"ba_verifier_id": "Exec-01", "performer_id": "exec-01"}, ("ba_verifier_id", "performer_id")),
        ({"verifier_id": "EXEC-01", "performer_id": "exec-01"}, ("verifier_id", "performer_id")),
    ],
)
def test_telemetry_rejects_self_or_duplicate_verifier_ids(
    overrides: dict, expected_terms: tuple[str, str]
) -> None:
    data = _dual_telemetry(**overrides)
    errors = validate_document(data, TELEMETRY_SCHEMA).errors
    assert errors
    msg = errors[0].message
    for term in expected_terms:
        assert term in msg
    with pytest.raises(ValueError):
        TelemetryEvent.from_dict(data)


def test_independent_acceptance_strips_and_casefolds_without_mutating_ids() -> None:
    violations = _independent_acceptance_violations(
        {
            "verifier_id": " VERIFIER-01 ",
            "ta_verifier_id": " TA-01 ",
            "ba_verifier_id": "ta-01",
            "performer_id": "verifier-01",
        }
    )
    messages = [v.message for v in violations]
    assert "verifier_id must differ from performer_id." in messages
    assert "ta_verifier_id must differ from ba_verifier_id." in messages

    dual = _dual_telemetry(
        verifier_id="TA-Instance-01",
        ta_verifier_id="TA-Instance-01",
        ba_verifier_id="BA-Instance-02",
        performer_id="Executor-01",
    )
    serialized = TelemetryEvent.from_dict(dual).to_dict()["independent_acceptance"]
    assert serialized["ta_verifier_id"] == "TA-Instance-01"
    assert serialized["ba_verifier_id"] == "BA-Instance-02"
    assert serialized["performer_id"] == "Executor-01"


@pytest.mark.parametrize(
    "missing_keys",
    [
        ("ta_verifier_id",),
        ("ba_verifier_id",),
        ("model_family",),
        ("ta_verifier_id", "ba_verifier_id", "model_family"),
    ],
)
def test_telemetry_dual_acceptor_role_requires_pair_and_model_family(
    missing_keys: tuple[str, ...],
) -> None:
    data = _dual_telemetry()
    for key in missing_keys:
        del data["independent_acceptance"][key]
    assert not Draft202012Validator(load_bundled_schema(TELEMETRY_SCHEMA)).is_valid(data)
    errors = validate_document(data, TELEMETRY_SCHEMA).errors
    assert errors
    for key in missing_keys:
        assert any(key in err.message for err in errors)
    with pytest.raises(ValueError):
        TelemetryEvent.from_dict(data)


@pytest.mark.parametrize("missing_key", ["ta_verifier_id", "ba_verifier_id", "model_family"])
def test_telemetry_dual_fields_paired_even_without_dual_role(missing_key: str) -> None:
    data = _dual_telemetry(verifier_role="reviewer")
    del data["independent_acceptance"][missing_key]
    assert not Draft202012Validator(load_bundled_schema(TELEMETRY_SCHEMA)).is_valid(data)
    errors = validate_document(data, TELEMETRY_SCHEMA).errors
    assert errors
    assert any(missing_key in err.message for err in errors)


def test_telemetry_rejects_blank_model_family_and_disabled_self_block() -> None:
    blank = _dual_telemetry(model_family="   ")
    assert validate_document(blank, TELEMETRY_SCHEMA).errors
    unblocked = _dual_telemetry(self_acceptance_blocked=False)
    assert validate_document(unblocked, TELEMETRY_SCHEMA).errors
