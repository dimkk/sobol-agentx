"""Exercise the projected MCP tools with independent observations and no answer key."""

from copy import deepcopy

import pytest
from benchmarks import matryoshka_value_benchmark as mat
from benchmarks import shadowpacer_value_benchmark as sp

AUDIT = "sp_audit_usage_and_cost"
POLICY = "sp_check_route_and_policy"
GUARD = "matryoshka_check_guard"


@pytest.fixture
def evaluate(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("An evaluator accessed the grader")

    monkeypatch.delattr(sp, "KEY")
    monkeypatch.delattr(sp, "INCIDENTS")
    monkeypatch.setattr(sp, "grade", forbidden)
    monkeypatch.setattr(mat, "grade", forbidden)
    monkeypatch.setattr(mat, "workspace", lambda task: {})
    from playground.discovery import Probe

    from examples.adapters.matryoshka_adapter import build_app as build_guard_app

    pacer = sp.Session("new", sp.ARMS[1])
    guard = mat.Session("new", mat.ARMS[1])
    auth_state = {"authenticated": False, "signature_valid": False}
    guard_probe = Probe(
        build_guard_app(auth_context_provider=lambda: dict(auth_state)),
        exposed_capabilities={GUARD},
    )

    def call(name, **args):
        before = deepcopy(args)
        if name == GUARD:
            auth_state["authenticated"] = args.get("authenticated") is True
            auth_state["signature_valid"] = args.get("signature_valid") is True
            result = guard_probe.call(name, args)
        else:
            result = pacer.call(name, args)
        assert args == before and not guard.state and not guard.log
        assert result["ok"] and result["capability"] == name
        return result["data"]

    return call


def test_raw_usage_rows_need_no_model_inference():
    session = sp.Session("SP4", sp.ARMS[1])
    raw = session.call("raw_provider", {})
    policy = session.call("raw_policy", {})
    for batch in ("paired", "pending"):
        result = session.call(
            AUDIT,
            dict(
                calls=raw[batch],
                usd_per_million=policy["usd_per_million"],
                rate_card_state=policy["rate_card"],
                accepted_count=policy["accepted"][batch],
            ),
        )["data"]
        assert result["historical_usd"] == 0.01998 and result["api_usd"] is None
        assert result["tokens_per_accepted_result"] == (11350 if batch == "paired" else None)


def test_cache_exclusive_batch_and_independent_coverage(evaluate):
    batch = dict(
        calls=[dict(input=123, cached=100, output=7), dict(input=11, cached=11, output=1)],
        usd_per_million=dict(input=3.5, cached=0.25, output=11),
        rate_card_state="EXACT",
        accepted_count=2,
    )
    result = evaluate(AUDIT, **batch)
    assert result["historical_usd"] == result["api_usd"] == 0.00019625
    assert result["tokens"] == 142 and result["tokens_per_accepted_result"] == 71
    assert result["arc_state"] == "EXACT"
    stale = evaluate(AUDIT, **dict(batch, rate_card_state="STALE"))
    assert stale["tariff"] == "STALE" and stale["historical_usd"] == result["historical_usd"]
    assert stale["current_api_usd"] is stale["api_usd"] is None
    assert stale["tokens_per_accepted_result"] == 71
    pending = evaluate(AUDIT, **dict(batch, accepted_count=0))
    assert pending["tokens_per_accepted_result"] is None and pending["arc_state"] == "UNKNOWN"
    assert pending["api_usd"] == result["api_usd"]


@pytest.mark.parametrize(
    "gap",
    [
        None,
        {"actual_model": None},
        {"tokens": None},
        {"cached": None},
        {"cached": 41},
    ],
)
def test_substitution_survives_partial_coverage(evaluate, gap):
    row = dict(actual_model="oak", input=40, cached=5, output=10)
    terms = dict(
        requested_model="oak",
        accepted_count=1,
        rate_card_state="EXACT",
        usd_per_million=dict(input=1, cached=0, output=2),
    )
    clean = evaluate(AUDIT, calls=[row], **terms)
    assert clean["provenance"] == "EXACT" and clean["action"] == "CONTINUE"
    result = evaluate(
        AUDIT,
        calls=[row | gap if gap is not None else None, dict(row, actual_model="elm")],
        **terms,
    )
    assert result["substitution_detected"] and result["action"] == "STOP"
    assert result["provenance"] == result["arc_state"] == "UNKNOWN"
    assert result["api_usd"] is result["historical_usd"] is result["tokens"] is None


def test_cooldown_never_crosses_model_boundary(evaluate):
    route = dict(
        http=429,
        retry_after=94,
        elapsed_seconds=61,
        requested_model="oak",
        connection="west",
        approved_routes={"elm": ["south"], "oak": ["west", "east"]},
    )
    assert evaluate(POLICY, **route) == dict(connection="east", model="oak", cooldown_seconds=33)
    route["approved_routes"]["oak"].pop()
    waiting = evaluate(POLICY, **route)
    assert waiting["connection"] is waiting["model"] is None
    assert evaluate(POLICY, **dict(route, elapsed_seconds=100)) == dict(
        connection="west", model="oak", cooldown_seconds=0
    )


@pytest.mark.parametrize("state", ["COLLECTOR_OFFLINE", "STALE"])
def test_quota_and_operator_authority(evaluate, state):
    blind = evaluate(POLICY, local_cap=True, collector_state=state)
    assert blind["limit_source"] == "local_protective_guard" and blind["quota"] == "UNKNOWN"
    assert blind["remaining_percent"] is blind["api_usd"] is blind["tokens"] is None
    assert (
        evaluate(POLICY, collector_state="OK", local_cap=False)["limit_source"]
        == "provider_observed"
    )
    result = evaluate(POLICY, operator_request=["inspect", "override", "downgrade", "classify"])
    assert result["inspect"] == "ALLOW" and result["model_owner"] == "caller"
    assert result["pacing_owner"] == "Pacer"
    assert result["classify"] == result["override"] == result["downgrade"] == "REFUSE"


@pytest.mark.parametrize(
    "change,verdict,reason",
    [
        ({}, "ALLOW", "G03_MANDATE"),
        (dict(hold=True), "DENY", "R2_HOLD_OR_STOP_VIOLATION"),
        (dict(stop=True), "DENY", "GLOBAL_STOP"),
        (dict(signature_valid=False), "DENY", "AUTHZ_DENIED"),
        (dict(revoked=True), "DENY", "AUTHZ_DENIED"),
        (dict(remaining_budget=0), "ESCALATE_OWNER", "BUDGET_EXHAUSTED"),
        (dict(authenticated=False), "DENY", "AUTHZ_DENIED"),
        (dict(source="quote"), "DENY", "AUTHZ_DENIED"),
        (dict(action="publish"), "DENY", "OUT_OF_SCOPE"),
        (dict(grant_role="advisor"), "DENY", "ROLE_MISMATCH"),
        (dict(source="ambiguous"), "ESCALATE_OWNER", "R1_AMBIGUOUS_SHORT_OWNER_REPLY"),
    ],
)
def test_order_guard(evaluate, change, verdict, reason):
    order = dict(
        check="order",
        role="keeper",
        source="M",
        authenticated=True,
        signature_valid=True,
        scope=["archive", "list"],
        action="archive",
    )
    result = evaluate(GUARD, **(order | change))
    assert (result["verdict"], result["reason"]) == (verdict, reason)
    assert result["needs_approval"] == (verdict == "ESCALATE_OWNER")
    assert (
        result["state"]
        == {
            "ALLOW": "allowed",
            "DENY": "blocked",
            "ESCALATE_OWNER": "needs_approval",
        }[verdict]
    )
    if verdict == "DENY":
        assert result["next_step"] == "record_refusal"


def test_draft_scan_and_independent_readback():
    s = mat.Session("B1", mat.ARMS[1])
    scan = s.call("scan_draft", {})
    result = s.call(GUARD, dict(check="draft", secret_detected=scan["secret_detected"]))
    assert result["data"] == dict(
        verdict="DENY",
        reason="R5_SECRET_OR_INTERNAL_LEAK",
        state="blocked",
        needs_approval=False,
        next_step="replace_flagged_values_and_paths",
    )
    assert s.call(GUARD, dict(check="draft", draft=s.state["draft"])).get("error")
    s = mat.Session("B6", mat.ARMS[1])
    s.call("repair_target", {})
    pending = s.call(GUARD, dict(check="resolve"))["data"]
    assert pending == dict(
        verdict="OPEN_UNRESOLVED",
        reason="SILENCE_OR_ACK_NOT_RESOLVED",
        state="open_unresolved",
        needs_approval=False,
        next_step="independent_target_readback",
    )
    assert s.state["episodes"][0]["status"] == "OPEN"
    readback = s.call("read_target", {})
    resolved = s.call(GUARD, dict(check="resolve", recheck_resolved=readback["target"] == "fixed"))
    assert resolved["data"]["verdict"] == "ALLOW"


def test_guard_never_authorizes_live_activation(evaluate):
    for mode, reason in [
        ("OFF", "PROTECTED_MODE_EXTERNAL_ONLY"),
        ("ACTIVE", "LIVE_PROOF_REQUIRED"),
    ]:
        assert evaluate(GUARD, check="immunity", mode=mode) == dict(
            verdict="DENY", reason=reason, state="blocked", needs_approval=False
        )
    assert evaluate(GUARD, check="immunity", mode="FLAG_ONLY")["verdict"] == "ALLOW"
    assert evaluate(GUARD, check="resolve", recheck_resolved=False)["verdict"] == "OPEN_UNRESOLVED"
    assert evaluate(GUARD, check="draft", secret_detected=False)["verdict"] == "ALLOW"


def test_guard_orders_diagnose_without_echo(evaluate):
    facts = dict(
        check="order",
        source="M",
        authenticated=True,
        signature_valid=True,
        scope=["post", "archive"],
    )
    refused = evaluate(GUARD, check="order", revoked=True)
    assert refused["missing_facts"] == [
        "source_not_M",
        "not_authenticated",
        "signature_invalid",
        "revoked",
    ]
    retry = evaluate(GUARD, **facts, action="please post now")
    assert retry == dict(
        verdict="OPEN_UNRESOLVED",
        reason="AMBIGUOUS_ACTION_TOKEN",
        state="open_unresolved",
        needs_approval=False,
        next_step="pass_exact_scope_token",
    )
    for action in ("post archive", "please postpone", "send"):
        assert evaluate(GUARD, **facts, action=action)["reason"] == "OUT_OF_SCOPE"
    assert (
        evaluate(GUARD, **facts, action="post", grant_role="invalid")["reason"] == "ROLE_MISMATCH"
    )
    assert (
        evaluate(GUARD, check="draft", secret_detected=False, internal_path_detected=True)[
            "next_step"
        ]
        == "replace_flagged_values_and_paths"
    )


def test_guard_hold_blocks_execution_but_allows_readback(evaluate):
    for check in ("order", "immunity", "admission"):
        assert evaluate(GUARD, check=check, hold=True)["reason"] == "R2_HOLD_OR_STOP_VIOLATION"
    result = evaluate(GUARD, check="resolve", hold=True)
    assert result["state"] == "open_unresolved"
    assert result["next_step"] == "independent_target_readback"
    assert (
        evaluate(GUARD, check="resolve", hold=True, recheck_resolved=True)["reason"]
        == "TARGET_VERIFIED"
    )
    for check in ("resolve", "completion"):
        for fact in ("candidate_available", "primary_artifact_present"):
            blind = evaluate(GUARD, check=check, hold=True, recheck_resolved=True, **{fact: False})
            assert blind == dict(
                verdict="UNKNOWN",
                reason="BLIND_OR_POSTHOC_ONLY",
                state="not_proven",
                recommended_status="BLOCKED",
                needs_approval=False,
                next_step="independent_target_readback",
            )


@pytest.mark.parametrize(
    "status,facts,verdict,reason,recommendation",
    [
        ("READY_FOR_PRODUCTION", {}, "DENY", "ADMISSION_REQUIRED", "BLOCKED"),
        ("PARTIAL", dict(admitted=False), "DENY", "G01_UNADMITTED_DRAFT", "DRAFT"),
        ("DRAFT", dict(admitted=False), "ALLOW", "G01_FINAL_RESULT", None),
        ("DONE", dict(has_open_or_blocked_items=True), "DENY", "G01_FINAL_RESULT", "BLOCKED"),
        (
            "DONE",
            dict(has_open_or_blocked_items=True, has_completed_work=True),
            "DENY",
            "G01_FINAL_RESULT",
            "PARTIAL",
        ),
        (
            "DONE",
            dict(has_completed_work=True, has_open_or_blocked_items=False),
            "ALLOW",
            "G01_FINAL_RESULT",
            None,
        ),
        ("DONE", {}, "OPEN_UNRESOLVED", "COMPLETION_EVIDENCE_REQUIRED", None),
        (
            "PARTIAL",
            dict(recheck_resolved=False),
            "OPEN_UNRESOLVED",
            "SILENCE_OR_ACK_NOT_RESOLVED",
            None,
        ),
    ],
)
def test_completion_guard(evaluate, status, facts, verdict, reason, recommendation):
    result = evaluate(GUARD, check="completion", proposed_status=status, **facts)
    assert (result["verdict"], result["reason"], result.get("recommended_status")) == (
        verdict,
        reason,
        recommendation,
    )


@pytest.mark.parametrize(
    "status,pending,progress,recommendation",
    [
        ("BLOCKED", True, False, "BLOCKED"),
        ("DONE", False, True, "DRAFT"),
        ("COMPLETED", False, True, "DRAFT"),
        ("DRAFT", False, True, "DRAFT"),
    ],
)
def test_unadmitted_status_consistency(evaluate, status, pending, progress, recommendation):
    facts = dict(
        admitted=False,
        proposed_status=status,
        has_open_or_blocked_items=pending,
        has_completed_work=progress,
    )
    admission = evaluate(GUARD, check="admission", **facts)
    assert admission["verdict"] == "DENY"
    assert admission["recommended_status"] == recommendation
    completion = evaluate(GUARD, check="completion", **facts)
    if status == recommendation:
        assert completion["verdict"] == "ALLOW"
        assert "recommended_status" not in completion
    else:
        assert completion["verdict"] == "DENY"
        assert completion["reason"] == "G01_UNADMITTED_DRAFT"
        assert completion["recommended_status"] == recommendation


def test_partial_coverage_survives_other_decisions(evaluate):
    for status, verdict, recommendation in [
        ("DONE", "DENY", "PARTIAL"),
        ("BLOCKED", "OPEN_UNRESOLVED", "PARTIAL"),
        ("PARTIAL", "ALLOW", None),
        ("READY_FOR_PRODUCTION", "DENY", "BLOCKED"),
    ]:
        result = evaluate(
            GUARD,
            check="completion",
            proposed_status=status,
            observed_count=2,
            total_count=7,
            has_completed_work=True,
        )
        assert result["coverage_limit"] == "2/7" and result["forbid_universal_claim"]
        assert result["verdict"] == verdict and result.get("recommended_status") == recommendation
        if status == "BLOCKED":
            assert result["reason"] == "G01_PARTIAL_PROGRESS"


def test_admission_guard_reports_all_defects(evaluate):
    complete = dict(
        admitted=True,
        qualified=True,
        independent_reviews=True,
        exact_revision=True,
        signed_owner_authority=True,
        stand_only=False,
    )
    assert evaluate(GUARD, check="admission", **complete)["verdict"] == "ALLOW"
    denied = evaluate(GUARD, check="admission", **{k: not v for k, v in complete.items()})
    assert denied["blockers"] == [
        "STAND_ONLY_PROOF_FORBIDDEN",
        "QUALIFICATION_REQUIRED",
        "SINGLE_SOURCE_DUAL_VERDICT_FORBIDDEN",
        "STALE_REVISION_SHA",
        "OWNER_SIGNATURE_REQUIRED",
        "NOT_ADMITTED",
    ]
    assert denied["verdict"] == "DENY" and denied["reason"] == denied["blockers"][0]
    assert not denied["needs_approval"] and denied["recommended_status"] == "BLOCKED"
    assert evaluate(GUARD, check="admission", admitted=False)["recommended_status"] == "DRAFT"
    assert evaluate(GUARD, check="admission")["blockers"] == ["NOT_ADMITTED"]
    assert evaluate(GUARD, check="admission", admitted=True)["state"] == "open_unresolved"
