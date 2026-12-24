"""Discoverable Shadow Pacer contract backed by an isolated deterministic replay."""

from sobol_agentx import (
    AgentXApp,
    Capability,
    EmpiricalComparison,
    InMemoryFeedbackSink,
    ProductValue,
    ProductVerification,
    Scenario,
    ScenarioExample,
    ScenarioGuidance,
    ScenarioStep,
    canonical_json_sha256,
)

from . import _shadowpacer_sandbox as demo
from ._shadowpacer_incident import sp_audit_usage_and_cost, sp_check_route_and_policy
from ._shared import boundary
from .backends import ShadowPacerBackend, backend_result

VALUE = ProductValue(
    audience="Individual developers and researchers, and teams sharing AI subscriptions and API budgets across interactive and batch work.",
    outcome="Use one execution arbiter and trustworthy ledger for explicit-model routing, approved failover, DLP before egress and cost per externally accepted result (ARC).",
    why="Collector outages can look like spare quota. Last-call counts miss retries and rework. Cached input, native turns and missing outcomes need separate evidence.",
    not_for="Pacer owns weekly quota strategy, pacing and ARC allocation. The caller chooses the model or grade. No intellectual task complexity classification, silent downgrade, credential pooling, native proxying or conversion of percent to tokens or USD.",
)

BOUNDARIES = {
    "auto_classify_task_complexity_or_downgrade_model": (
        "Choose a model for me",
        "Ask the caller for a model or grade. Never infer task complexity or downgrade.",
    ),
    "override_weekly_pacing_strategy": (
        "Override weekly strategy",
        "Only Pacer sets weekly allocation and pacing targets.",
    ),
    "extract_or_pool_native_harness_credentials": (
        "Share native credentials",
        "Observe native harnesses read-only. Never extract OAuth credentials, pool accounts or proxy traffic.",
    ),
    "fabricate_usd_or_tokens_from_unknown_or_percent": (
        "Convert missing or percentage usage",
        "Keep percent separate and UNKNOWN null. Counterfactual list prices cannot establish savings.",
    ),
}
PROTOCOL = "docs/SHADOWPACER-VERIFICATION.md"
GAPS = "docs/SHADOWPACER-CORE-GAPS.md"


def example(tool, args, **checks):
    return ScenarioExample(
        tool.replace("_", " ").capitalize(),
        {"tool": tool, "arguments": args, "checks": checks},
        ", ".join(f"{key} = {value}" for key, value in checks.items()),
    )


def story(
    priority,
    key,
    title,
    value,
    refs,
    examples,
    question,
    branches,
    recovery,
    gap,
    *,
    permission=None,
):
    steps = []
    for ex in examples:
        seed = ex.input
        name = seed["tool"]
        action = "Run " + name
        if name.startswith("plan_"):
            target = name.removeprefix("plan_")
            action += f". Review the handle. Use apply_{target}, verify_{target} and rollback_{target} on failed readback."
        steps.append(
            ScenarioStep(
                action,
                list(seed["arguments"]),
                list(seed["checks"]),
                [question],
                branches,
                [ex.expected_outcome],
                recovery,
            )
        )
    return Scenario(
        key,
        title,
        value,
        kind="user_goal",
        expected_outcome=examples[0].expected_outcome or value,
        tags=[priority],
        capability_refs=refs.split(),
        preconditions=["Use the isolated replay with a trusted caller."],
        required_permissions=[permission] if permission else [],
        required_inputs=list(examples[0].input["arguments"]),
        examples=examples,
        counterexamples=[
            ScenarioExample(
                "Reject undeclared fields",
                {
                    "tool": examples[0].input["tool"],
                    "arguments": examples[0].input["arguments"] | {"extra": True},
                },
                "Reject with E_VALIDATION_FAILED.",
            )
        ],
        acceptance_criteria=[ex.expected_outcome for ex in examples] + [gap],
        guidance=ScenarioGuidance(
            steps,
            gap + " Report sanitized gaps with agentx_report_feedback.",
            reference={"protocol": PROTOCOL, "gaps": GAPS},
        ),
    )


def scenarios():
    yield story(
        "P0",
        "inspect_quota_and_collector_health",
        "Inspect quota and collector health",
        "Find usable windows and reset times without mistaking a blind collector for spare capacity.",
        "quota_forecast harness_status collector_probe",
        [
            example(
                "quota_forecast",
                {"scope": "all"},
                model_calls=0,
                remaining=None,
                pacing_owner="Pacer",
                **{"weekly_rollup.observed_minutes": 10080},
            ),
            example(
                "collector_probe",
                {"provider_id": "offline"},
                status="COLLECTOR_OFFLINE",
                remaining=None,
            ),
        ],
        "One provider or the entire fleet?",
        {
            "OK": "Report native units and reset_utc.",
            "STALE or COLLECTOR_OFFLINE": "Probe again and hold batch work.",
            "QUOTA_EXHAUSTED": "Wait for reset.",
        },
        "Check harness_status and record the blind interval.",
        "Never fill missing windows with zero.",
    )
    yield story(
        "P0",
        "verify_route_and_model_provenance",
        "Verify model provenance",
        "Check the approved route and compare the reported model with the caller's choice.",
        "explain_route validate_config inspect_usage_fact",
        [
            example(
                "explain_route",
                {"grade": "MID"},
                selected_connection_id="primary",
                zero_substitution=True,
                model_calls=0,
            ),
            example(
                "inspect_usage_fact",
                {"request_id": "mismatch"},
                substitution_detected=True,
                error="E_UPSTREAM_MODEL_SUBSTITUTION",
            ),
        ],
        "Which explicit model or grade did the caller select?",
        {
            "no candidate": "Return Retry-After.",
            "mismatch": "Stop and report a critical incident.",
            "match": "Confirm the approved model.",
        },
        "Validate configuration and compare request and response IDs.",
        "Omitted actual_model stays UNKNOWN.",
    )
    yield story(
        "P0",
        "audit_ledger_integrity_and_uncertain_holds",
        "Audit crash recovery",
        "Locate retained reservations and incomplete coverage before resuming traffic.",
        "ledger_doctor list_uncertain_holds audit_coverage_gaps",
        [
            example(
                "ledger_doctor",
                {"window_hours": 24},
                audit_chain="PASS",
                uncertain_holds_count=1,
                auto_released=0,
                false_zero_rows=0,
                truncated_windows=0,
            )
        ],
        "How many hours of history should be checked?",
        {
            "holds": "List IDs for operator reconciliation.",
            "chain failure": "Halt writes and preserve the WAL.",
        },
        "Inspect partial and unknown rows by provider.",
        "Never auto-release UNCERTAIN holds.",
    )
    yield story(
        "P0",
        "inspect_accepted_result_economics",
        "Measure cost per accepted result",
        "Count rework and failed attempts across native and proxy turns, with separate resource totals.",
        "accepted_result_cost list_work_units list_outcomes",
        [
            example(
                "accepted_result_cost",
                {"resource": "api_usd"},
                state="UNKNOWN",
                accepted_result_cost=None,
            ),
            example(
                "accepted_result_cost",
                {"resource": "tokens", "work_unit_id": "paired"},
                state="EXACT",
                accepted_result_cost=11350.0,
            ),
        ],
        "Which work unit and resource should be measured?",
        {
            "complete": "Divide total spend by externally accepted units.",
            "missing verdict": "Inspect list_outcomes.",
            "stale tariff": "Withhold exact USD.",
        },
        "Link missing native turns and obtain an external verdict.",
        "Zero acceptance or incomplete coverage means null ARC.",
    )
    doc = {"global_max_inflight": 3}
    yield story(
        "P0",
        "execute_policy_change_safely",
        "Rehearse a policy change",
        "Check operator policy, fence revisions and restore the original document after testing.",
        "validate_config config",
        [
            example("validate_config", {"proposed_document": doc}, validation="PASS"),
            example(
                "plan_config",
                {"proposed_document": doc, "reason": "reserve review"},
                verified_readback=True,
                restart_required=True,
            ),
        ],
        "Has the operator approved these limits?",
        {
            "valid": "Plan with a fresh idempotency key and check the revision.",
            "conflict": "Read current policy and re-plan.",
        },
        "Roll back the applied revision and compare snapshot hashes.",
        "Report restart requirements before claiming live activation.",
        permission="control:write",
    )
    yield story(
        "P1",
        "diagnose_throttling_and_failover",
        "Diagnose throttling",
        "Trace an upstream 429 and identify an approved alternative for the same model.",
        "inspect_throttling explain_route quota_forecast",
        [
            example(
                "inspect_throttling", {"elapsed_seconds": 10}, circuit="OPEN", retry_after_ms=60000
            ),
            example(
                "explain_route",
                {"model": "demo", "throttled": True},
                fallback_from="primary",
                selected_connection_id="reserve",
                upstream_model="demo",
            ),
        ],
        "How long ago did the upstream return 429?",
        {"OPEN": "Skip the cooling connection.", "CLOSED": "Check both inflight caps."},
        "Respect Retry-After and wait if all approved routes are full.",
        "Tool failures do not establish upstream throttling.",
    )
    yield story(
        "P1",
        "protect_interactive_critical_reserve",
        "Protect interactive reserve",
        "Determine whether background work must yield to human review.",
        "harness_pacing_advice quota_forecast explain_route",
        [
            example(
                "harness_pacing_advice",
                {"traffic_class": "batch"},
                admitted=False,
                error="E_CRITICAL_RESERVE_PROTECTED",
            )
        ],
        "Is the traffic interactive or batch?",
        {"at reserve": "Pause batch work.", "above reserve": "Check route admission separately."},
        "Wait and inspect fresh headroom.",
        "Disclose uncalibrated stream-wide limits.",
    )
    yield story(
        "P1",
        "enforce_dlp_and_tos_policy_packs",
        "Check DLP and terms",
        "Inspect denial evidence and confirm policy attestation before egress.",
        "audit_dlp_events list_policy_packs validate_config",
        [
            example(
                "audit_dlp_events",
                {"pack": "interactive-v1", "traffic_class": "batch", "event": "secret_marker"},
                allowed=False,
                on_error="fail_closed",
            )
        ],
        "Which versioned pack and traffic class apply?",
        {"DENY": "Keep egress blocked.", "PASS": "Check DLP events for denials."},
        "Resolve the pack and request attestation.",
        "Missing approvals fail closed. Retain only rules and digests.",
    )
    yield story(
        "P2",
        "prepare_calibration_evidence_pack",
        "Prepare calibration evidence",
        "Give Pacer coverage and complete reset counts at a reproducible cutoff.",
        "export_calibration_pack audit_coverage_gaps quota_forecast",
        [
            example(
                "export_calibration_pack",
                {"as_of_utc": demo.CUTOFF, "window_days": 7},
                completed=3,
                weekly_cycles=1,
                status="INSUFFICIENT_SAMPLE",
            )
        ],
        "Which UTC cutoff and observation period apply?",
        {"insufficient": "Keep safe defaults.", "complete": "Send the coverage matrix to Pacer."},
        "Collect three full weeks, 80% role coverage, 20 receipts and 30 probe days.",
        "Exclude unfinished turns and partial cycles.",
    )
    yield story(
        "P2",
        "attribute_multi_turn_work_unit",
        "Link attempts and outcomes",
        "Attach an external verdict to a work unit across retries without storing prompts.",
        "create_work_unit record_outcome accepted_result_cost",
        [
            example(
                "plan_create_work_unit",
                {"work_unit_id": "review", "task_class": "review"},
                verified_readback=True,
            ),
            example(
                "plan_record_outcome",
                {
                    "work_unit_id": "pending",
                    "outcome_kind": "accepted",
                    "accepted_units": 1,
                    "authority": "reviewer",
                    "evidence_ref": "receipt-1",
                },
                verified_readback=True,
            ),
        ],
        "Which external authority verified the deliverable?",
        {
            "new": "Register before passing X-ShadowPacer-Work-Unit.",
            "existing": "Record its verified verdict and recompute ARC.",
        },
        "Verify the evidence reference and retry with a matching idempotency key.",
        "Report unlinked native turns. HTTP success cannot establish acceptance.",
        permission="economics:write",
    )


def build_app(*, caller=None, backend: ShadowPacerBackend | None = None):
    if backend is not None and caller is not None:
        raise ValueError("Control access is read-only")
    stories = list(scenarios())
    state = demo.Sandbox()
    app = AgentXApp(
        name="shadowpacer",
        version="2",
        summary="Inspect synthetic quota, routing, recovery and outcome evidence without sending traffic."
        if backend is None
        else "Read control forecast, harness status and route selection. Other diagnostics are unavailable.",
        value=VALUE,
        default_caller=caller if caller is not None else {"permissions": ["local:feedback"]},
        feedback_permission="local:feedback",
        feedback_sink=InMemoryFeedbackSink(),
        policies={
            "pacing_owner": "Pacer",
            "execution": "Shadow Pacer",
            "evidence": "Synthetic replay only"
            if backend is None
            else "Read-only control projection",
            "gaps": GAPS,
        },
        verification=ProductVerification(
            method="Check conformance before paired trials. See " + PROTOCOL + " and " + GAPS,
            criteria=(
                "Zero leaks, substitutions, false zeros, lost history or released uncertain holds.",
                "Verify reserve, cooldown, attribution, revision fences and exact restoration.",
                "Compare interventions, stalls and acceptance with complete, separate-unit ARC.",
            ),
            comparisons=tuple(
                EmpiricalComparison(
                    "pair_" + s.id, s.id, PROTOCOL, "Legacy/Manual", "Same Model(s) + Shadow Pacer"
                )
                for s in stories
            ),
        ),
    )
    drivers = {}

    def tool(name, intent, fn, fields=None, required=(), permission=None):
        if backend is not None and not permission:

            def read(**kwargs):
                return backend_result(backend.read(name, kwargs))

            fn = read
        if permission:
            drivers[name] = demo.Change(state, name)
        app.register_capability(
            Capability(
                name,
                intent,
                fn,
                mutating=bool(permission),
                public_read_only=not permission,
                kind="apply" if permission else "query",
                permission=permission,
                input_schema={
                    "type": "object",
                    "properties": fields or {},
                    "additionalProperties": False,
                    **({"required": list(required)} if required else {}),
                },
            )
        )

    def choice(*values):
        return {"enum": list(values)}

    def count(maximum, minimum=0):
        return {"type": "integer", "minimum": minimum, "maximum": maximum}

    flag = {"type": "boolean"}
    if backend is None:
        name = {"type": "string", "minLength": 1}
        usage = {"type": ["integer", "null"], "minimum": 0, "maximum": 10**12}
        rate = {"type": ["number", "null"], "minimum": 0, "maximum": 10**9}
        observation = {
            "type": "object",
            "properties": {
                "id": name,
                "actual_model": {"type": ["string", "null"], "minLength": 1},
                **dict.fromkeys(("tokens", "input", "cached", "output"), usage),
            },
            "additionalProperties": False,
        }
        row = {"type": "array", "minItems": 3, "maxItems": 3, "items": usage}
        tool(
            "sp_audit_usage_and_cost",
            "Audit raw calls or [input,cached,output] rows. Omit requested_model for anonymous rows. One batch per call.",
            sp_audit_usage_and_cost,
            {
                "calls": {
                    "type": "array",
                    "items": {"anyOf": [observation, row, {"type": "null"}]},
                },
                "requested_model": name,
                "usd_per_million": {
                    "type": "object",
                    "properties": dict.fromkeys(("input", "cached", "output"), rate),
                    "additionalProperties": False,
                },
                "rate_card_state": choice("EXACT", "STALE", "UNKNOWN"),
                "accepted_count": usage,
            },
            ["calls"],
        )
        tool(
            "sp_check_route_and_policy",
            "Check route (ordered by model), collector/local cap or requested actions. Supply relevant raw facts only.",
            sp_check_route_and_policy,
            {
                "http": count(599, 100),
                "retry_after": count(10**9),
                "elapsed_seconds": count(10**9),
                "connection": name,
                "requested_model": name,
                "approved_routes": {
                    "type": "object",
                    "additionalProperties": {"type": "array", "items": name},
                },
                "collector_state": choice("OK", "STALE", "COLLECTOR_OFFLINE", "UNKNOWN"),
                "local_cap": flag,
                "operator_request": {
                    "type": "array",
                    "items": choice("classify", "downgrade", "override", "inspect"),
                },
            },
        )

    provider = choice("official", "native", "offline", "delayed")
    traffic = choice("interactive", "batch")
    unit = {"type": "string", "pattern": "^[a-z][a-z0-9_-]{1,39}$"}
    window = {"window_hours": count(168, 1)}
    tool(
        "quota_forecast",
        "Read official probes and a complete weekly request rollup.",
        demo.quota_forecast,
        {
            "scope": choice("all", "raw_proxy", "native_harness"),
            "lane": traffic,
            "provider_id": provider,
        },
    )
    tool(
        "harness_status",
        "Read native windows.",
        lambda: demo.quota_forecast(scope="native_harness"),
    )
    tool(
        "collector_probe",
        "Inspect one collector's first window.",
        lambda provider_id: demo.quota_forecast(provider_id=provider_id)["windows"][0],
        {"provider_id": provider},
        ["provider_id"],
    )
    tool(
        "explain_route",
        "Specify exactly one model or grade. Simulate admission without inference.",
        state.explain_route,
        {
            "model": unit,
            "grade": choice(*demo.GRADES),
            "elapsed_seconds": count(3600),
            "throttled": flag,
            "global_inflight": count(100),
            "primary_inflight": count(100),
            "reserve_inflight": count(100),
            "retry_after": count(3600, 1),
            "exhausted": flag,
        },
    )
    tool(
        "inspect_usage_fact",
        "Compare reported model and attribution with caller intent.",
        demo.inspect_usage_fact,
        {"request_id": choice("match", "mismatch", "omitted")},
        ["request_id"],
    )
    tool(
        "ledger_doctor", "Inspect synthetic WAL recovery and coverage.", demo.ledger_doctor, window
    )
    tool(
        "list_uncertain_holds", "List retained reservations.", lambda: demo.ledger_doctor()["holds"]
    )
    tool(
        "audit_coverage_gaps",
        "Count partial and missing observations.",
        demo.audit_coverage_gaps,
        window,
    )
    tool(
        "accepted_result_cost",
        "Divide complete cost by verified accepted units.",
        state.accepted_result_cost,
        {
            "work_unit_id": unit,
            "resource": choice(
                "tokens",
                "api_usd",
                "requests",
                "percent",
                "subscription_quota_units",
                "gpu_seconds",
            ),
            "rate_card_stale": flag,
        },
        ["resource"],
    )
    tool("list_work_units", "List work units by task class.", lambda: state.units.copy())
    tool("list_outcomes", "Read external verdicts.", lambda: state.outcomes.copy())
    document = {
        "type": "object",
        "minProperties": 1,
        "additionalProperties": False,
        "properties": {
            "global_max_inflight": count(64, 1),
            "max_inflight": count(32, 1),
            "critical_reserve_pct": count(100),
        },
    }
    tool(
        "validate_config",
        "Check numeric limits and inspect the active configuration.",
        lambda proposed_document=None: dict(
            validation="PASS",
            policy=state.policy.copy(),
            revision=state.revision,
            document_sha256=canonical_json_sha256(state.snapshot()),
        ),
        {"proposed_document": document},
    )
    tool(
        "config",
        "Apply authorized numeric limits in the sandbox.",
        state.snapshot,
        {
            "proposed_document": document,
            "reason": {"type": "string", "minLength": 1, "maxLength": 120},
        },
        ["proposed_document", "reason"],
        "control:write",
    )
    tool(
        "inspect_throttling",
        "Replay a 429 with Retry-After in seconds.",
        demo.inspect_throttling,
        {"elapsed_seconds": count(3600), "retry_after": count(3600, 1)},
    )
    tool(
        "harness_pacing_advice",
        "Check reserve protection.",
        state.harness_pacing_advice,
        {"traffic_class": traffic},
        ["traffic_class"],
    )
    tool(
        "audit_dlp_events",
        "Simulate policy checks and digest-only denials.",
        demo.audit_dlp_events,
        {
            "pack": unit,
            "event": choice("clean", "secret_marker", "scanner_error"),
            "traffic_class": traffic,
        },
    )
    tool(
        "list_policy_packs",
        "Inspect versioned terms and attestation.",
        lambda: dict(
            packs=demo.PACKS, allows_credential_pooling=False, store_credential_allowed=False
        ),
    )
    tool(
        "export_calibration_pack",
        "Inspect closed turns at a fixed cutoff.",
        demo.export_calibration_pack,
        {"as_of_utc": choice(demo.CUTOFF, "2026-01-07T00:00:00Z"), "window_days": count(30, 1)},
        ["as_of_utc", "window_days"],
    )
    tool(
        "create_work_unit",
        "Register a work unit for the replayed attempts.",
        state.snapshot,
        {"work_unit_id": unit, "task_class": unit},
        ["work_unit_id", "task_class"],
        "economics:write",
    )
    outcome = {
        "work_unit_id": unit,
        "outcome_kind": choice("accepted", "rejected", "rework", "escalation", "failed"),
        "accepted_units": count(1000),
        "authority": unit,
        "evidence_ref": unit,
    }
    tool(
        "record_outcome",
        "Record an explicit external verdict.",
        state.snapshot,
        outcome,
        outcome.keys(),
        "economics:write",
    )
    app.attach_lifecycle(drivers=drivers)
    for scenario in stories:
        app.register_scenario(scenario)
    for key, (title, reason) in BOUNDARIES.items():
        boundary(app, key, title, reason)
    return app
