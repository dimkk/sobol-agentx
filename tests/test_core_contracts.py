"""Unit tests for canon, redaction, errors, schema, scenarios, capabilities, lifecycle, feedback, metrics."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from sobol_agentx import (
    AgentXError,
    AuthPolicy,
    BudgetExceeded,
    BudgetGuard,
    CallbackFeedbackSink,
    CallerContext,
    Capability,
    CapabilityRegistry,
    ErrorEnvelope,
    ErrorItem,
    FeedbackRouter,
    GraphQLPolicy,
    InMemoryFeedbackSink,
    InMemoryMcpClient,
    JsonlFileFeedbackSink,
    LifecycleResult,
    MetricsCollector,
    MutationLifecycle,
    PatchOp,
    ProblemDetail,
    Scenario,
    ScenarioExample,
    ScenarioRegistry,
    TelemetryEvent,
    Tokens,
    VerifyCheck,
    VerifyReport,
    canonical_json,
    canonical_json_sha256,
    json_pointer,
    load_bundled_schema,
    p50,
    p95,
    percentile,
    redact_text,
    redact_value,
    validate_document,
)
from tests.scan_helpers import secret_fixtures


# --------------------------------------------------------------------------- canon
def test_canon_pointer_and_sha() -> None:
    assert json_pointer("a/b", "c~d", 0) == "/a~1b/c~0d/0"
    assert json_pointer() == ""
    left = {"b": 1, "a": {"z": 2, "y": [1, 2]}}
    right = {"a": {"y": [1, 2], "z": 2}, "b": 1}
    assert canonical_json(left) == canonical_json(right) == '{"a":{"y":[1,2],"z":2},"b":1}'
    assert canonical_json_sha256(left) == canonical_json_sha256(right)
    assert len(canonical_json_sha256(left)) == 64


# -------------------------------------------------------------------------- redact
def test_redact_text_removes_secrets_and_paths() -> None:
    secrets = secret_fixtures()
    text = " | ".join(secrets.values())
    redacted = redact_text(text)
    for key, value in secrets.items():
        assert value not in redacted, key
    assert redacted.count("[REDACTED]") >= len(secrets)
    assert "MIIBOgIBAAJBAK" not in redacted
    assert "alice" not in redacted
    assert "bob" not in redacted
    assert "example" not in redacted


def test_redact_value_recursive() -> None:
    secrets = secret_fixtures()
    payload = {"summary": secrets["bearer"], "items": [secrets["email"], 5], "nested": {"p": secrets["windows_path"]}}
    result = redact_value(payload)
    assert secrets["bearer"] not in result["summary"]
    assert secrets["email"] not in result["items"][0]
    assert result["items"][1] == 5
    assert "alice" not in result["nested"]["p"]


# -------------------------------------------------------------------------- errors
def test_error_envelope_sorting_limit_and_truncation() -> None:
    items = [
        ErrorItem(
            code="E_FIELD_INVALID",
            field_path=f"/fields/{index:02d}",
            message=f"Bad field {index}.",
            retryable=False,
        )
        for index in range(25)
    ]
    items.append(
        ErrorItem(
            code="E_FIELD_TYPE",
            field_path="/a",
            message="Wrong type.",
            retryable=False,
        )
    )
    envelope = ErrorEnvelope.from_items("E_VALIDATION_FAILED", "Request contains invalid fields.", items)
    assert envelope.truncated is True
    assert envelope.total == 26
    assert len(envelope.errors) == 20
    keys = [(item.field_path, item.code, item.message) for item in envelope.errors]
    assert keys == sorted(keys)
    assert keys[0] == ("/a", "E_FIELD_TYPE", "Wrong type.")
    assert not validate_document(envelope.to_dict(), "error-envelope").errors
    assert ErrorEnvelope.from_dict(envelope.to_dict()).to_dict() == envelope.to_dict()


def test_error_item_bounds_and_redaction() -> None:
    secrets = secret_fixtures()
    item = ErrorItem(
        code="e field invalid!",
        field_path="filter/limit",
        message=("Problem " + secrets["bearer"]) + "x" * 200,
        retryable=False,
        recovery_hint="y" * 300,
        next_step="correct_input",
        suggested_patch=[PatchOp(op="replace", path="/filter/limit", value=50)],
    )
    data = item.to_dict()
    assert data["code"] == "E_FIELD_INVALID"
    assert data["field_path"] == "/filter/limit"
    assert len(data["message"]) <= 160
    assert secrets["bearer"] not in data["message"]
    assert len(data["recovery_hint"]) <= 200
    assert data["suggested_patch"][0] == {"op": "replace", "path": "/filter/limit", "value": 50}
    patch = PatchOp(op="remove", path="/x")
    assert "value" not in patch.to_dict()


def test_problem_detail_rfc9457() -> None:
    envelope = ErrorEnvelope.from_items(
        "E_VALIDATION_FAILED",
        "Request contains invalid fields.",
        [
            ErrorItem(
                code="E_FIELD_TYPE",
                field_path="/filter/limit",
                message="Expected integer.",
                retryable=False,
            )
        ],
    )
    problem = ProblemDetail.from_envelope(
        envelope,
        status=422,
        correlation_id="corr_test_0001",
        recovery_hints=["Correct /filter/limit."],
    )
    data = problem.to_dict()
    assert data["type"] == "urn:agentx:problem:e-validation-failed"
    assert data["title"] == "Request contains invalid fields."
    assert data["status"] == 422
    assert data["detail"] == "Request contains invalid fields."
    assert data["code"] == "E_VALIDATION_FAILED"
    assert data["retryable"] is False
    assert data["recovery_hints"] == ["Correct /filter/limit."]
    assert data["correlation_id"] == "corr_test_0001"
    assert data["errors"][0]["field_path"] == "/filter/limit"
    assert data["truncated"] is False and data["total"] == 1
    roundtrip = problem.to_envelope()
    assert roundtrip.code == envelope.code and len(roundtrip.errors) == 1


def test_agentx_error_carries_problem() -> None:
    envelope = ErrorEnvelope.from_items("E_PERMISSION_DENIED", "Denied.", [], retryable=False)
    problem = ProblemDetail.from_envelope(envelope, status=403, title="Permission denied")
    error = AgentXError(problem)
    assert error.status == 403 and error.code == "E_PERMISSION_DENIED"
    assert error.to_dict()["status"] == 403


# -------------------------------------------------------------------------- schema
def test_schema_loader_and_validation_errors() -> None:
    for name in ("error-envelope", "capability-index", "tool-metadata", "lifecycle-result", "telemetry-event", "elicitation-request"):
        schema = load_bundled_schema(name)
        version = 2 if name == "telemetry-event" else 1
        assert schema["$id"] == f"urn:agentx:schema:{name}:{version}"
        assert load_bundled_schema(f"urn:agentx:schema:{name}:1")["$id"] == schema["$id"]
    with pytest.raises(FileNotFoundError):
        load_bundled_schema("unknown-schema")

    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["limit", "name"],
        "properties": {
            "limit": {"type": "integer", "minimum": 1},
            "name": {"type": "string", "minLength": 1},
        },
    }
    valid = validate_document({"limit": 5, "name": "ok"}, schema)
    assert valid.errors == [] and valid.total == 0
    invalid = validate_document({"limit": 0, "extra": True}, schema)
    assert invalid.total == 3
    assert invalid.code == "E_VALIDATION_FAILED"
    paths = sorted((item.field_path, item.code) for item in invalid.errors)
    assert ("", "E_ADDITIONAL_PROPERTY") in paths
    assert ("", "E_REQUIRED_FIELD") in paths
    assert ("/limit", "E_FIELD_RANGE") in paths
    for item in invalid.errors:
        assert item.next_step == "correct_input"
        assert item.recovery_hint


# -------------------------------------------------------------------- capabilities
def test_capability_metadata_and_index() -> None:
    registry = CapabilityRegistry()
    registry.register(
        Capability(
            name="query_catalog",
            intent="Read catalog entries with explicit coverage.",
            handler=lambda **kwargs: {"ok": True},
            kind="query",
            input_schema_ref="urn:agentx:schema:query-catalog:1",
        )
    )
    registry.register(
        Capability(
            name="archive_entries",
            intent="Archive entries in bulk.",
            handler=lambda **kwargs: {"ok": True},
            kind="apply",
            mutating=True,
            idempotency="idempotent",
            side_effects=["destructive"],
            permission="catalog:admin",
        )
    )
    registry.register(
        Capability(
            name="disabled_tool",
            intent="Disabled capability.",
            handler=lambda **kwargs: {"ok": True},
            enabled=False,
        )
    )
    index = registry.build_capability_index(product="example-svc", surface="mcp")
    assert len(json.dumps(index).encode("utf-8")) <= 2048
    assert not validate_document(index, "capability-index").errors
    names = [entry["name"] for entry in index["capabilities"]]
    assert names == ["archive_entries", "query_catalog"]
    assert index["truncated"] is False and index["total"] == 2

    metadata = registry.tool_metadata("query_catalog")
    assert metadata == {
        "metadata_version": 1,
        "name": "query_catalog",
        "intent": "Read catalog entries with explicit coverage.",
        "mutability": "read_only",
        "idempotency": "idempotent",
        "risk_class": "low",
        "preconditions": [],
        "side_effects": ["none"],
        "requires_confirmation": False,
    }
    assert not validate_document(metadata, "tool-metadata").errors
    archive = registry.get("archive_entries")
    assert archive is not None
    archive_meta = archive.to_tool_metadata()
    assert archive_meta["risk_class"] == "high"
    assert archive_meta["requires_confirmation"] is True
    assert not validate_document(archive_meta, "tool-metadata").errors
    assert archive.to_annotations()["destructiveHint"] is True
    assert archive.to_annotations()["readOnlyHint"] is False

    with pytest.raises(ValueError):
        Capability(
            name="bad_reader",
            intent="x",
            handler=lambda **kwargs: None,
            mutating=False,
            side_effects=["local_write"],
        )
    with pytest.raises(ValueError):
        Capability(name="Bad Name", intent="x", handler=lambda **kwargs: None)


def test_capability_index_truncates_to_budget() -> None:
    registry = CapabilityRegistry()
    for index in range(30):
        registry.register(
            Capability(
                name=f"query_item_{index:02d}",
                intent="Read catalog entries with explicit coverage and provenance.",
                handler=lambda **kwargs: {},
                kind="query",
            )
        )
    index_doc = registry.build_capability_index(product="example-svc", surface="mcp", max_bytes=1024)
    assert len(json.dumps(index_doc).encode("utf-8")) <= 1024
    assert index_doc["truncated"] is True
    assert index_doc["total"] == 30
    assert not validate_document(index_doc, "capability-index").errors


def test_auth_policy_and_caller_resolution() -> None:
    policy = AuthPolicy(role_permissions={"reader": frozenset({"catalog:read"}), "editor": frozenset({"catalog:read", "catalog:write"})})
    read_cap = Capability(
        name="read_cap",
        intent="Read.",
        handler=lambda **kwargs: {},
        permission="catalog:read",
    )
    write_cap = Capability(
        name="write_cap",
        intent="Write.",
        handler=lambda **kwargs: {},
        mutating=True,
        permission="catalog:write",
    )
    reader = policy.resolve_caller({"subject": "r", "roles": ["reader"]})
    assert reader.permissions == frozenset({"catalog:read"})
    assert policy.authorize(reader, read_cap).allowed is True
    denied = policy.authorize(reader, write_cap)
    assert denied.allowed is False
    assert denied.reason == "missing_permission:catalog:write"
    editor = policy.resolve_caller(CallerContext(subject="e", roles=frozenset({"editor"})))
    assert policy.authorize(editor, write_cap).allowed is True
    flag_cap = Capability(
        name="flag_cap",
        intent="Flagged.",
        handler=lambda **kwargs: {},
        public_read_only=True,
        required_flags=["live_feed"],
    )
    assert policy.authorize(reader, flag_cap).reason == "feature_flag_disabled:live_feed"
    assert policy.authorize(
        CallerContext(subject="r", roles=frozenset({"reader"}), permissions=frozenset({"catalog:read"}), feature_flags=frozenset({"live_feed"})),
        flag_cap,
    ).allowed is True
    unscoped_cap = Capability(name="unscoped_cap", intent="Unscoped.", handler=lambda **kwargs: {})
    assert policy.authorize(reader, unscoped_cap).allowed is False
    assert policy.authorize(reader, unscoped_cap).reason == "unscoped_capability_denied"


# ----------------------------------------------------------------------- scenarios
def _scenario_fixtures():
    caps = CapabilityRegistry()
    caps.register(Capability(name="read_cap", intent="Read.", handler=lambda **kwargs: {}, public_read_only=True))
    caps.register(Capability(name="write_cap", intent="Write.", handler=lambda **kwargs: {}, mutating=True, permission="catalog:write"))
    caps.register(Capability(name="off_cap", intent="Off.", handler=lambda **kwargs: {}, enabled=False, public_read_only=True))
    caps.register(Capability(name="flag_cap", intent="Flagged.", handler=lambda **kwargs: {}, required_flags=["live_feed"], public_read_only=True))
    policy = AuthPolicy(role_permissions={"reader": frozenset({"catalog:read"}), "editor": frozenset({"catalog:read", "catalog:write"})})
    registry = ScenarioRegistry()
    registry.register(Scenario(id="supported_scn", title="Supported", human_value="Works.", capability_refs=["read_cap"], tags=["a"], examples=[ScenarioExample("ex", {"x": 1}, "works")], counterexamples=[ScenarioExample("cex", {"x": 2}, "fails")], acceptance_criteria=["Has coverage."]))
    registry.register(Scenario(id="missing_cap_scn", title="Missing", human_value="Missing cap.", capability_refs=["absent_cap"]))
    registry.register(Scenario(id="disabled_scn", title="Disabled", human_value="Disabled.", capability_refs=["off_cap"]))
    registry.register(Scenario(id="flag_scn", title="Flag", human_value="Flagged.", capability_refs=["read_cap"], required_flags=["live_feed"], tags=["b"]))
    registry.register(Scenario(id="perm_scn", title="Perm", human_value="Perm.", capability_refs=["write_cap"], required_permissions=["catalog:write"]))
    registry.register(Scenario(id="unsupported_scn", title="Unsupported", human_value="No.", explicit_status="unsupported", status_reason="no_capability"))
    registry.register(Scenario(id="explicit_gated_scn", title="Gated", human_value="Gated.", capability_refs=["read_cap"], explicit_status="gated", status_reason="manual_gate"))
    return caps, policy, registry


def test_scenario_dynamic_status_resolution() -> None:
    caps, policy, registry = _scenario_fixtures()
    reader = policy.resolve_caller({"subject": "r", "roles": ["reader"]})
    resolutions = {item.scenario.id: item for item in registry.resolve_all(caps, policy, reader)}
    assert (resolutions["supported_scn"].status, resolutions["supported_scn"].reason) == ("supported", None)
    assert (resolutions["missing_cap_scn"].status, resolutions["missing_cap_scn"].reason) == ("unsupported", "missing_capability:absent_cap")
    assert (resolutions["disabled_scn"].status, resolutions["disabled_scn"].reason) == ("gated", "capability_disabled:off_cap")
    assert (resolutions["flag_scn"].status, resolutions["flag_scn"].reason) == ("gated", "feature_flag_disabled:live_feed")
    assert resolutions["perm_scn"].status == "gated"
    assert resolutions["perm_scn"].reason == "permission_denied:missing_permission:catalog:write"
    assert (resolutions["unsupported_scn"].status, resolutions["unsupported_scn"].reason) == ("unsupported", "no_capability")
    assert (resolutions["explicit_gated_scn"].status, resolutions["explicit_gated_scn"].reason) == ("gated", "manual_gate")

    editor = policy.resolve_caller({"subject": "e", "roles": ["editor"], "feature_flags": ["live_feed"]})
    editor_resolutions = {item.scenario.id: item for item in registry.resolve_all(caps, policy, editor)}
    assert editor_resolutions["flag_scn"].status == "supported"
    assert editor_resolutions["perm_scn"].status == "supported"

    catalog = registry.catalog(caps, policy, reader)
    assert catalog["counts"] == {"supported": 1, "gated": 4, "unsupported": 2}
    assert len(catalog["scenarios"]) == 7
    available_only = registry.catalog(caps, policy, reader, include_unavailable=False)
    assert [item["id"] for item in available_only["scenarios"]] == ["supported_scn"]
    tagged = registry.catalog(caps, policy, reader, tag="b")
    assert [item["id"] for item in tagged["scenarios"]] == ["flag_scn"]

    detail = registry.detail("supported_scn", caps, policy, reader)
    assert detail["examples"][0]["title"] == "ex"
    assert detail["counterexamples"][0]["title"] == "cex"
    assert detail["acceptance_criteria"] == ["Has coverage."]
    examples = registry.examples("flag_scn", caps, policy, reader)
    assert examples["status"] == "gated"

    instructions = registry.instructions(caps, policy, reader, max_chars=400, header="Example product")
    assert len(instructions) <= 400
    assert "supported_scn" in instructions
    assert "flag_scn" in instructions
    assert "auto" not in instructions
    with pytest.raises(KeyError):
        registry.detail("nope", caps, policy, reader)


# ----------------------------------------------------------------------- lifecycle
class _CounterDriver:
    def __init__(self) -> None:
        self.count = 0
        self.revision = 1
        self.verify_override: list[VerifyCheck] | None = None
        self.apply_calls = 0

    def current_revision(self, payload: dict) -> int:
        del payload
        return self.revision

    def snapshot(self, payload: dict, caller: CallerContext) -> dict:
        del payload, caller
        return {"count": self.count, "revision": self.revision}

    def apply(self, payload: dict, caller: CallerContext, *, expected_revision: int) -> dict:
        del caller
        assert expected_revision == self.revision
        self.apply_calls += 1
        self.count += int(payload["delta"])
        self.revision += 1
        return {"count": self.count, "revision": self.revision}

    def verify(self, payload: dict, caller: CallerContext, result: dict, snapshot: dict) -> list[VerifyCheck]:
        del caller, snapshot
        if self.verify_override is not None:
            return self.verify_override
        return [
            VerifyCheck(
                id="counter.delta_applied",
                status="pass" if result["count"] == int(payload["start"]) + int(payload["delta"]) else "fail",
                detail="Counter reflects the planned delta.",
            )
        ]

    def rollback(self, payload: dict, caller: CallerContext, snapshot: dict) -> dict:
        del payload, caller
        self.count = int(snapshot["count"])
        self.revision = int(snapshot["revision"])
        return {"count": self.count, "revision": self.revision}


def _lifecycle_setup(budget_factory=None):
    caps = CapabilityRegistry()
    caps.register(
        Capability(
            name="counter_update",
            intent="Update a counter with a guarded mutation.",
            handler=lambda **kwargs: {},
            kind="apply",
            mutating=True,
            idempotency="idempotent",
            permission="counter:write",
            input_schema={
                "type": "object",
                "additionalProperties": False,
                "required": ["start", "delta"],
                "properties": {"start": {"type": "integer"}, "delta": {"type": "integer"}},
            },
        )
    )
    policy = AuthPolicy(role_permissions={"editor": frozenset({"counter:write"})})
    driver = _CounterDriver()
    lifecycle = MutationLifecycle(
        capabilities=caps,
        policy=policy,
        drivers={"counter_update": driver},
        budget_factory=budget_factory,
    )
    caller = policy.resolve_caller({"subject": "editor-1", "roles": ["editor"]})
    return lifecycle, driver, caller


def test_budget_guard_and_aborted_budget() -> None:
    guard = BudgetGuard(max_steps=2, max_retries=0, wall_time_s=10.0)
    assert guard.exhausted() == "none"
    guard.consume_step()
    assert guard.exhausted() == "none"
    guard.consume_step()
    assert guard.exhausted() == "steps"
    with pytest.raises(Exception) as exc_info:
        guard.consume_step()
    assert getattr(exc_info.value, "reason", None) == "steps"
    with pytest.raises(BudgetExceeded):
        guard.consume_retry()
    assert guard.to_dict()["steps_used"] == 2

    lifecycle, driver, caller = _lifecycle_setup(budget_factory=lambda: BudgetGuard(max_steps=1))
    result = lifecycle.plan("counter_update", {"start": 0, "delta": 2}, caller)
    assert result.status == "aborted_budget"
    assert result.evaluation == "evaluated"
    assert result.budget["exhausted"] == "steps"
    assert result.error is not None and result.error.code == "E_BUDGET_STEPS"
    assert not validate_document(result.to_dict(), "lifecycle-result").errors
    assert driver.apply_calls == 0


def test_lifecycle_plan_apply_verify_rollback() -> None:
    lifecycle, driver, caller = _lifecycle_setup()
    plan = lifecycle.plan("counter_update", {"start": 0, "delta": 5}, caller)
    assert plan.status == "ok" and plan.phase == "plan"
    assert plan.plan_handle is not None
    handle = plan.plan_handle
    assert handle.expected_revision == 1
    assert not validate_document(plan.to_dict(), "lifecycle-result").errors
    assert driver.count == 0

    apply_args = handle.to_dict()
    applied = lifecycle.apply("counter_update", apply_args, caller)
    assert applied.status == "ok" and applied.phase == "apply"
    assert applied.replayed is False
    assert applied.data == {"count": 5, "revision": 2}
    assert not validate_document(applied.to_dict(), "lifecycle-result").errors
    assert driver.apply_calls == 1

    replay = lifecycle.apply("counter_update", apply_args, caller)
    assert replay.replayed is True
    assert replay.data == {"count": 5, "revision": 2}
    assert driver.apply_calls == 1
    assert validate_document(replay.to_dict(), "lifecycle-result").errors == []

    verify = lifecycle.verify("counter_update", {"plan_id": handle.plan_id}, caller)
    assert verify.status == "ok" and verify.phase == "verify"
    assert verify.verify_report is not None and verify.verify_report.passed is True
    assert verify.verify_report.not_run == 0
    assert not validate_document(verify.to_dict(), "lifecycle-result").errors

    rollback = lifecycle.rollback(
        "counter_update", {"plan_id": handle.plan_id, "expected_revision": 2}, caller
    )
    assert rollback.status == "ok" and rollback.phase == "rollback"
    assert driver.count == 0 and driver.revision == 1
    assert not validate_document(rollback.to_dict(), "lifecycle-result").errors


def test_lifecycle_conflicts_and_permission_denied() -> None:
    lifecycle, driver, caller = _lifecycle_setup()
    reader = CallerContext(subject="reader", roles=frozenset({"reader"}))
    with pytest.raises(AgentXError) as denied:
        lifecycle.plan("counter_update", {"start": 0, "delta": 1}, reader)
    assert denied.value.status == 403 and denied.value.code == "E_PERMISSION_DENIED"

    plan_a = lifecycle.plan("counter_update", {"start": 0, "delta": 1}, caller)
    plan_b = lifecycle.plan("counter_update", {"start": 0, "delta": 2}, caller)
    assert plan_a.plan_handle is not None and plan_b.plan_handle is not None
    lifecycle.apply("counter_update", plan_b.plan_handle.to_dict(), caller)
    assert driver.count == 2
    with pytest.raises(AgentXError) as conflict:
        lifecycle.apply("counter_update", plan_a.plan_handle.to_dict(), caller)
    assert conflict.value.status == 409 and conflict.value.code == "E_REVISION_CONFLICT"
    assert conflict.value.problem.recovery_hints
    assert driver.count == 2

    plan_c = lifecycle.plan("counter_update", {"start": 2, "delta": 1}, caller)
    assert plan_c.plan_handle is not None
    bad_sha = dict(plan_c.plan_handle.to_dict())
    bad_sha["document_sha256"] = "0" * 64
    with pytest.raises(AgentXError) as doc_conflict:
        lifecycle.apply("counter_update", bad_sha, caller)
    assert doc_conflict.value.status == 409 and doc_conflict.value.code == "E_DOCUMENT_CONFLICT"

    wrong_plan = dict(plan_c.plan_handle.to_dict())
    wrong_plan["plan_id"] = "plan_missing_0001"
    with pytest.raises(AgentXError) as missing:
        lifecycle.apply("counter_update", wrong_plan, caller)
    assert missing.value.status == 404 and missing.value.code == "E_PLAN_NOT_FOUND"


def test_verify_report_fail_closed() -> None:
    report = VerifyReport.build(
        [VerifyCheck(id="check.pass", status="pass"), VerifyCheck(id="check.not_run", status="not_run")]
    )
    assert report.passed is False and report.not_run == 1
    forced = VerifyReport(passed=True, checks=[VerifyCheck(id="check.not_run", status="not_run")], not_run=1)
    assert forced.passed is False
    empty = VerifyReport.build([])
    assert empty.passed is False and empty.not_run == 1 and empty.checks[0].status == "not_run"

    lifecycle, driver, caller = _lifecycle_setup()
    plan = lifecycle.plan("counter_update", {"start": 0, "delta": 1}, caller)
    assert plan.plan_handle is not None
    lifecycle.apply("counter_update", plan.plan_handle.to_dict(), caller)
    driver.verify_override = [VerifyCheck(id="counter.check", status="not_run", detail="Not checked.")]
    result = lifecycle.verify("counter_update", {"plan_id": plan.plan_handle.plan_id}, caller)
    assert result.status == "error"
    assert result.verify_report is not None and result.verify_report.passed is False
    assert result.error is not None and result.error.code == "E_VERIFY_FAILED"
    assert not validate_document(result.to_dict(), "lifecycle-result").errors


def test_lifecycle_result_not_run_semantics() -> None:
    result = LifecycleResult.build(
        phase="validate",
        status="not_run",
        budget=BudgetGuard(),
    )
    assert result.evaluation == "not_evaluated"
    assert not validate_document(result.to_dict(), "lifecycle-result").errors
    try:
        LifecycleResult.build(phase="plan", status="ok", budget=BudgetGuard())
    except ValueError:
        pass
    else:  # pragma: no cover
        raise AssertionError("plan/ok requires plan_handle")


# ------------------------------------------------------------------------ feedback
class _FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


def test_feedback_redaction_dedup_and_receipt(tmp_path: Path) -> None:
    secrets = secret_fixtures()
    sink = InMemoryFeedbackSink()
    router = FeedbackRouter(sink, product_version="0.1.0")
    assert router.enabled is True
    payload = {
        "category": "bug",
        "severity": "high",
        "summary": "Failed with " + secrets["bearer"] + " and " + secrets["api_key"],
        "scenario_id": "item_lookup",
        "tool_name": "graphql_execute",
        "input_excerpt": "path=" + secrets["windows_path"] + " email=" + secrets["email"],
    }
    receipt = router.report(payload, correlation_id="corr_feedback_0001")
    assert receipt.receipt_id.startswith("rcpt_")
    assert receipt.recorded is True and receipt.deduplicated is False
    assert receipt.sink == "memory"
    assert len(sink.events) == 1
    event = sink.events[0]
    assert secrets["bearer"] not in json.dumps(event)
    assert secrets["api_key"] not in json.dumps(event)
    assert "alice" not in json.dumps(event)
    assert "[REDACTED]" in event["summary"]
    assert "[REDACTED]" in event["input_excerpt"]
    assert event["product_version"] == "0.1.0"

    duplicate = router.report(
        {
            "category": "bug",
            "severity": "low",
            "summary": "FAILED WITH " + secrets["bearer"] + "   and " + secrets["api_key"],
            "scenario_id": "item_lookup",
            "tool_name": "graphql_execute",
        }
    )
    assert duplicate.deduplicated is True
    assert duplicate.receipt_id == receipt.receipt_id
    assert duplicate.recorded is False
    assert len(sink.events) == 1


def test_feedback_payload_limits() -> None:
    sink = InMemoryFeedbackSink()
    router = FeedbackRouter(sink, product_version="0.1.0")
    receipt = router.report(
        {
            "category": "other",
            "severity": "low",
            "summary": "s" * 1500,
            "input_excerpt": "e" * 800,
        }
    )
    assert receipt.recorded is True
    event = sink.events[0]
    assert len(event["summary"]) <= 1000
    assert len(event.get("input_excerpt", "")) <= 500
    assert len(json.dumps(dict(event), separators=(",", ":")).encode("utf-8")) <= 4096

    huge_unicode = router.report(
        {
            "category": "other",
            "severity": "medium",
            "summary": "\u2603" * 1000,
            "input_excerpt": "\u2603" * 500,
        }
    )
    assert huge_unicode.recorded is True
    event2 = sink.events[1]
    assert len(json.dumps(dict(event2), separators=(",", ":")).encode("utf-8")) <= 4096

    with pytest.raises(AgentXError) as invalid:
        router.report({"category": "nope", "severity": "low", "summary": "x"})
    assert invalid.value.status == 422 and invalid.value.code == "E_FEEDBACK_INVALID"
    with pytest.raises(AgentXError) as invalid_severity:
        router.report({"category": "bug", "severity": "urgent", "summary": "x"})
    assert invalid_severity.value.status == 422


def test_feedback_rate_limit_and_windows() -> None:
    clock = _FakeClock(1000.0)
    sink = InMemoryFeedbackSink()
    router = FeedbackRouter(
        sink,
        max_events=2,
        window_s=60.0,
        dedup_window_s=300.0,
        clock=clock,
    )
    first = router.report({"category": "bug", "severity": "low", "summary": "issue one"})
    second = router.report({"category": "bug", "severity": "low", "summary": "issue two"})
    assert first.recorded and second.recorded
    with pytest.raises(AgentXError) as limited:
        router.report({"category": "bug", "severity": "low", "summary": "issue three"})
    assert limited.value.status == 429
    assert limited.value.code == "E_FEEDBACK_RATE_LIMITED"
    assert limited.value.problem.retryable is True
    assert limited.value.problem.recovery_hints
    clock.now += 61.0
    third = router.report({"category": "bug", "severity": "low", "summary": "issue three"})
    assert third.recorded is True
    # Dedup still active within dedup_window_s even after the rate window moves.
    dedup = router.report({"category": "bug", "severity": "low", "summary": "issue three"})
    assert dedup.deduplicated is True and dedup.receipt_id == third.receipt_id
    clock.now += 301.0
    fresh = router.report({"category": "bug", "severity": "low", "summary": "issue three"})
    assert fresh.deduplicated is False
    assert fresh.receipt_id != third.receipt_id


def test_feedback_sinks_and_gated(tmp_path: Path, monkeypatch) -> None:
    gated = FeedbackRouter(None)
    assert gated.enabled is False
    with pytest.raises(AgentXError) as exc_info:
        gated.report({"category": "bug", "severity": "low", "summary": "x"})
    assert exc_info.value.code == "E_FEEDBACK_GATED"

    collected: list[dict] = []
    callback_router = FeedbackRouter(CallbackFeedbackSink(collected.append))
    callback_router.report({"category": "other", "severity": "low", "summary": "callback event"})
    assert len(collected) == 1 and collected[0]["summary"] == "callback event"

    path = tmp_path / "nested" / "feedback.jsonl"
    import sobol_agentx.feedback as feedback_module

    fsync_calls: list[int] = []
    real_fsync = os.fsync

    def spy_fsync(fd: int) -> None:
        fsync_calls.append(fd)
        real_fsync(fd)

    monkeypatch.setattr(feedback_module.os, "fsync", spy_fsync)
    file_router = FeedbackRouter(JsonlFileFeedbackSink(path), product_version="0.1.0")
    receipt = file_router.report(
        {"category": "bug", "severity": "medium", "summary": "persisted event"},
        correlation_id="corr_file_0001",
    )
    assert receipt.sink == "jsonl_file"
    assert path.exists()
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["receipt_id"] == receipt.receipt_id
    assert record["summary"] == "persisted event"
    assert record["correlation_id"] == "corr_file_0001"
    assert len(fsync_calls) >= 1
    if os.name != "nt":
        mode = stat.S_IMODE(path.stat().st_mode)
        assert mode == 0o600


# ------------------------------------------------------------------------- metrics
def test_metrics_quantiles_and_fail_closed() -> None:
    assert percentile([], 50) is None
    assert p50([1, 2, 3, 4]) == 2.5
    assert p95(list(range(1, 101))) == pytest.approx(95.05)
    assert p95([5]) == 5.0

    collector = MetricsCollector()
    assert collector.failure_share is None
    assert collector.cpao is None
    assert collector.iar is None
    assert collector.latency_p50() is None

    collector.record_outcome("s1", "accepted", rounds=2, latency_ms=100.0, tokens=500, cost_usd=0.10, human_interventions=1)
    collector.record_outcome("s2", "accepted", rounds=4, latency_ms=300.0, tokens=1500, cost_usd=0.30)
    collector.record_outcome("s3", "rejected", rounds=6, latency_ms=500.0, tokens=2500, cost_usd=0.20, errors=1)
    collector.record_outcome("s4", "not_run")
    summary = collector.to_summary()
    assert summary["accepted_outcomes"] == 2
    assert summary["rejected_outcomes"] == 1
    assert summary["not_evaluated_count"] == 1
    assert summary["failure_share"] == pytest.approx(1 / 3)
    assert summary["iar"] == pytest.approx(200 / 3)
    assert summary["cpao"] == pytest.approx((0.10 + 0.30 + 0.20) / 2)
    assert summary["total_cost_usd"] == pytest.approx(0.60)
    assert summary["latency_p50"] == pytest.approx(300.0)
    assert summary["latency_p95"] == pytest.approx(480.0)
    assert summary["rounds_p50"] == pytest.approx(4.0)
    assert summary["human_interventions"] == 1

    disabled = MetricsCollector(enabled=False)
    disabled.record_outcome("s1", "accepted", cost_usd=1.0)
    assert disabled.samples == [] and disabled.cpao is None


def test_telemetry_event_fail_closed_schema() -> None:
    event = TelemetryEvent.not_run("run_2026_0001", grade="MID", scenario_id="S1")
    data = event.to_dict()
    assert data["run_status"] == "NOT_RUN"
    assert data["quality_verdict"] == "NOT_EVALUATED"
    assert data["iar"] is None and data["false_success"] is None
    assert data["effort_supported"] is False and data["effort_actual"] == "not_supported"
    assert not validate_document(data, "telemetry-event").errors
    assert TelemetryEvent.from_dict(data).to_dict() == data

    passed = TelemetryEvent(
        run_id="run_2026_0002",
        run_status="RUN",
        quality_verdict="PASS",
        grade="HIGH",
        reasoning_effort_requested="high",
        effort_supported=True,
        effort_actual="high",
        tokens=Tokens(input=100, output=50, cached=10, reasoning=5),
        task_cost_usd=0.01,
        iar=100.0,
        false_success=False,
        scenario_id="S2",
    )
    assert not validate_document(passed.to_dict(), "telemetry-event").errors

    with pytest.raises(ValueError):
        TelemetryEvent(
            run_id="run_2026_0003",
            run_status="RUN",
            quality_verdict="NOT_EVALUATED",
        )
    with pytest.raises(ValueError):
        TelemetryEvent(
            run_id="run_2026_0004",
            run_status="RUN",
            quality_verdict="PASS",
            effort_supported=True,
            effort_actual="not_supported",
            iar=100,
            false_success=False,
        )
    with pytest.raises(ValueError):
        TelemetryEvent(
            run_id="bad",
            run_status="NOT_RUN",
        )


# --------------------------------------------------------------------- mcp basics
def test_in_memory_client_ping_and_errors() -> None:
    from sobol_agentx import AgentXApp

    app = AgentXApp(name="unit-app", version="0.1.0", summary="Unit test app.")
    client = InMemoryMcpClient(app)
    init = client.initialize()
    assert init["serverInfo"] == {"name": "unit-app", "version": "0.1.0"}
    assert client.request("ping", {}) == {}
    try:
        client.request("does/not/exist", {})
    except Exception as exc:  # noqa: BLE001
        data = getattr(exc, "data", None)
        assert data and data["code"] == "E_METHOD_NOT_FOUND"
    else:  # pragma: no cover
        raise AssertionError("unknown method must fail")
    tool = client.call_tool("missing_tool", {})
    assert tool["isError"] is True
    assert tool["structuredContent"]["status"] == 404
    assert tool["structuredContent"]["code"] == "E_TOOL_NOT_FOUND"
    assert ToolOptions.policy_defaults_check() is True


class ToolOptions:
    @staticmethod
    def policy_defaults_check() -> bool:
        policy = GraphQLPolicy()
        return policy.allow_mutations is False and policy.max_depth == 6


def test_feedback_json_redaction_unicode_restart_and_linear_cost(tmp_path: Path) -> None:
    import time

    from sobol_agentx.redact import redact_text

    # P0: JSON-quoted secrets (including escaped quotes) & Windows paths with spaces.
    escaped_win_path = "D:" + "\\" + "First Last" + "\\" + "Private Folder" + "\\" + "NoteProbe.txt"
    serialized = json.dumps(
        {
            "password": 'prefix"TailProbe',
            "api_key": 'abc"KeyProbe',
            "cookie": 'id="CookieProbe"',
            "local_file": escaped_win_path,
        }
    )
    cleaned = redact_text(serialized)
    assert "TailProbe" not in cleaned
    assert "KeyProbe" not in cleaned
    assert "CookieProbe" not in cleaned
    assert "NoteProbe.txt" not in cleaned
    assert "Private Folder" not in cleaned

    # P0-2 & P0-3: Truncated PEM block, truncated JSON secret, and truncated quoted path fail closed.
    pem_prefix = "-----BEGIN " + "PRIV" + "ATE KEY-----"
    truncated_pem = f"header {pem_prefix}\nBodyProbeSecretLine" + ("A" * 5000)
    cleaned_trunc = redact_text(truncated_pem[:4096])
    assert "BodyProbeSecretLine" not in cleaned_trunc
    assert pem_prefix not in cleaned_trunc

    long_json_secret = json.dumps({"password": "SyntheticLongProbe" + ("a" * 5000)})
    trunc_router = FeedbackRouter(JsonlFileFeedbackSink(tmp_path / "trunc.jsonl"), product_version="0.1.0")
    trunc_router.report(
        {
            "category": "bug",
            "severity": "high",
            "summary": "long truncated json secret",
            "input_excerpt": long_json_secret,
        }
    )
    trunc_router.report(
        {
            "category": "bug",
            "severity": "high",
            "summary": "long truncated quoted path",
            "input_excerpt": json.dumps(
                {"path": "D:" + "\\" + "First Last" + "\\" + "TruncPathProbe" + ("b" * 5000)}
            ),
        }
    )
    trunc_raw = (tmp_path / "trunc.jsonl").read_text(encoding="utf-8")
    assert "SyntheticLongProbe" not in trunc_raw
    assert "TruncPathProbe" not in trunc_raw

    # Truncation right on a lone trailing backslash inside an escape sequence.
    assert "TrailEscProbe" not in redact_text('{"password": "TrailEscProbe\\\\'[:-1])
    assert "TrailPathProbe" not in redact_text('{"path": "D:\\\\First Last\\\\TrailPathProbe\\\\'[:-1])

    # P1-2: Strictly linear cost on repeated PEM markers AND plain long ASCII text.
    adversarial = pem_prefix * 400
    t0 = time.perf_counter()
    redact_text(adversarial)
    assert time.perf_counter() - t0 < 0.1
    t1 = time.perf_counter()
    redact_text("a" * 8192)
    redact_text(("a" * 8192) + "@example.com")
    assert time.perf_counter() - t1 < 0.05

    # P1-1 & P1-3: U+2028/U+2029 escaping + restart hydration of dedup & rate-limit.
    path = tmp_path / "feedback.jsonl"
    router1 = FeedbackRouter(
        JsonlFileFeedbackSink(path),
        product_version="0.1.0",
        max_events=2,
        window_s=60.0,
        dedup_window_s=300.0,
    )
    r1 = router1.report(
        {
            "category": "bug",
            "severity": "medium",
            "summary": "line1\u2028line2\u2029end",
            "input_excerpt": serialized,
        }
    )
    assert r1.recorded is True
    raw_file = path.read_text(encoding="utf-8")
    assert "\u2028" not in raw_file and "\u2029" not in raw_file
    assert "TailProbe" not in raw_file
    assert "KeyProbe" not in raw_file
    assert "CookieProbe" not in raw_file
    assert "NoteProbe.txt" not in raw_file
    assert "Private Folder" not in raw_file
    assert len(raw_file.splitlines()) == 1

    # Simulate process restart with a fresh router pointing at the same JSONL sink.
    router2 = FeedbackRouter(
        JsonlFileFeedbackSink(path),
        product_version="0.1.0",
        max_events=2,
        window_s=60.0,
        dedup_window_s=300.0,
    )
    dup = router2.report(
        {
            "category": "bug",
            "severity": "medium",
            "summary": "line1\u2028line2\u2029end",
        }
    )
    assert dup.deduplicated is True and dup.recorded is False
    assert dup.receipt_id == r1.receipt_id

    r2 = router2.report({"category": "other", "severity": "low", "summary": "second distinct event"})
    assert r2.recorded is True
    with pytest.raises(AgentXError) as limited:
        router2.report({"category": "other", "severity": "low", "summary": "third hits rate limit"})
    assert limited.value.status == 429 and limited.value.code == "E_FEEDBACK_RATE_LIMITED"


def test_instructions_utf8_byte_budget_and_verify_all_skipped_fail_closed() -> None:
    from sobol_agentx import (
        AuthPolicy,
        CallerContext,
        CapabilityRegistry,
        Scenario,
        ScenarioRegistry,
    )

    caps = CapabilityRegistry()
    policy = AuthPolicy()
    registry = ScenarioRegistry()
    for idx in range(12):
        registry.register(
            Scenario(
                id=f"scn_{idx:02d}",
                title=f"Scenario {idx}",
                human_value=(
                    "Verify strict UTF-8 byte limits for multibyte instructions — " * 3
                    + f"and a long scenario description for case {idx}."
                ),
                capability_refs=[],
            )
        )
    rendered = registry.instructions(
        caps,
        policy,
        CallerContext(subject="tester", roles=frozenset({"reader"})),
        header="UTF-8 heading — café.",
        max_chars=2048,
    )
    assert len(rendered.encode("utf-8")) <= 2048

    # P2-3: all-skipped VerifyReport must fail closed.
    all_skipped = VerifyReport.build(
        [VerifyCheck(id="check.only", status="skipped", detail="Skipped check.")]
    )
    assert all_skipped.passed is False
    forced = VerifyReport(
        passed=True,
        checks=[VerifyCheck(id="check.only", status="skipped", detail="Skipped check.")],
        not_run=0,
    )
    assert forced.passed is False
