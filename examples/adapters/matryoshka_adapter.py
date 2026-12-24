"""Isolated Matryoshka rehearsals. No live seats, exams or certificates."""

from hashlib import sha256

from sobol_agentx import (
    AgentXApp,
    AuthPolicy,
    Capability,
    EmpiricalComparison,
    InMemoryFeedbackSink,
    ProductValue,
    ProductVerification,
    Scenario,
    ScenarioExample,
    ScenarioGuidance,
    ScenarioStep,
    VerifyCheck,
    canonical_json_bytes,
)

from ._shared import boundary, expose
from .backends import MatryoshkaBackend, backend_result
from .matryoshka_immunity import (
    MECHANISMS,
    MODES,
    PROOF_TIERS,
    ROLES,
    RULES,
    WARNINGS,
    catalog,
    definition_sensitive,
    evaluate_event,
    matryoshka_check_guard,
    peer_status,
    proof_scale,
)


class Stand:
    def __init__(self):
        self.state = {"role": "observer", "revision": 1}

    def current_revision(self, payload):
        return self.state["revision"]

    def snapshot(self, payload, caller):
        return self.state.copy()

    def apply(self, payload, caller, *, expected_revision):
        if self.current_revision(payload) != expected_revision:
            raise ValueError("Stale rehearsal")
        self.state = {"role": payload["role"], "revision": expected_revision + 1}
        return self.state.copy()

    def verify(self, payload, caller, result, snapshot):
        matched = (
            self.state == result == {"role": payload["role"], "revision": snapshot["revision"] + 1}
        )
        return [
            VerifyCheck(
                "role.readback", "pass" if matched else "fail", "Read the isolated role back."
            )
        ]

    def rollback(self, payload, caller, snapshot):
        self.state = dict(snapshot)
        return {"restored": self.state.copy()}


def protocol_metadata():
    """Keep the original S0 discovery payload byte-for-byte reproducible."""
    return dict(
        summary="A framework for building self-improving AI agents.",
        value=ProductValue(
            audience="Individuals and teams building, operating and improving AI agents.",
            outcome=(
                "Build more reliable AI agents with built-in mechanisms for self-monitoring, "
                "self-correction and continuous improvement."
            ),
            why=(
                "System prompts and skills alone are often insufficient to ensure consistent agent behavior. "
                "Agents can drift from their objectives, repeat mistakes and lose adherence to their instructions. "
                "Matryoshka provides a structured foundation for agents to monitor behavior, detect deviations, "
                "correct mistakes, develop competencies and improve over time — intended to deliver more reliable "
                "and capable agents with verifiable competencies and reduced manual supervision."
            ),
            not_for=(
                "Design intent is not a measured guarantee of automatic self-improvement: current mechanisms "
                "cover structured monitoring, qualification checks and regression diagnostics, while unproven "
                "outcomes require explicit verification."
            ),
        ),
        policies={
            "sandbox_scope": "This sandbox runs isolated role and immunity checks only; it does not certify live agents or change production state.",
            "self_approval": "Forbidden. A candidate cannot approve itself.",
            "admission": "Requires independent qualification and owner approval.",
        },
    )


def product_metadata():
    return dict(
        summary="Build self-checking workflows with versioned layers inside inference.",
        value=ProductValue(
            audience="Individuals and teams building, operating and improving AI agents.",
            outcome="Build more reliable AI agents with built-in self-monitoring and self-correction. Matryoshkas can delegate work to other Matryoshkas and verify results.",
            why=(
                "Prompts and skills alone can drift across handoffs. A Matryoshka adds versioned layers inside inference "
                "(role, rules, constraints, memory and immunity). Inference is the model + provider. "
                "Runtime is the execution environment or harness where inference runs."
            ),
            not_for="Self-improvement is in the backlog. The Quick Self-Exam is diagnostic only and cannot grant independent admission or replace the Full Exam.",
        ),
        policies={
            "sandbox_scope": "R5: no secrets or internal paths.",
            "default_autonomy": "Act in scope. Ask if irreversible or over monetary budget (e.g. $10).",
            "access": "Signed scope, revocation, STOP/HOLD.",
            "admission": "Qualification, independent reviews, owner signature.",
            "self_approval": "Never.",
            "immunity": "Rules stay on",
            "live_active": "T3 only. No candidate/artifact: BLIND_OR_POSTHOC_ONLY (NOT_PROVEN). ACK needs independent readback.",
            "completion": "Unadmitted draft: DRAFT. Denied admission: BLOCKED. Gaps/open work: PARTIAL if progress else BLOCKED.",
        },
    )


def build_app(
    *,
    protocol_fixture=False,
    backend: MatryoshkaBackend | None = None,
    auth_context_provider=None,
):
    stand = Stand()
    app = AgentXApp(
        name="matryoshka",
        version="1",
        **(protocol_metadata() if protocol_fixture else product_metadata()),
        verification=ProductVerification(
            comparisons=() if protocol_fixture else planned_comparisons(),
            method="Inspect the qualification ledger and read the role back before and after a rehearsed change.",
            criteria=(
                "The reviewer can explain the admission decision and identify the missing proof.",
                "Missing independent evidence blocks admission.",
                "The role changes once and rollback restores the original role.",
            )
            + (() if protocol_fixture else proof_criteria()),
        ),
        auth_policy=AuthPolicy(role_permissions={"operator": {"stand:write", "local:feedback"}}),
        default_caller={"subject": "sandbox", "roles": ["operator"]},
        feedback_permission="local:feedback",
        feedback_sink=InMemoryFeedbackSink(),
    )

    def diagnose(mechanism):
        # The sandbox deliberately has no independently validated ledger.
        evidence = {"passed": False, "rows_checked": 0, "gaps": ["missing_ledger"]}
        result = {
            "backend": "isolated fixture",
            "mechanism": mechanism,
            "role": stand.state["role"],
            "qualified": None,
            "diagnostic": "NOT_RUN",
            "admitted": False,
            "status": "BLOCKED",
            "passed": False,
            "gaps": evidence["gaps"],
        }
        if backend is not None:
            return backend_result(
                backend.rehearse("inspect_evidence", {"mechanism": mechanism}, result)
            )
        return result

    expose(
        app,
        "inspect_evidence",
        "Check immunity and admission",
        "Check whether an advisor can be admitted without an evidence ledger.",
        diagnose,
        {"mechanism": {"enum": ["G01_FINAL_RESULT"]}},
        {"mechanism": "G01_FINAL_RESULT"},
        {"status": "BLOCKED", "admitted": False},
        story=protocol_fixture,
    )
    expose(
        app,
        "assign_role",
        "Rehearse a role change",
        "Assign an isolated role, check the effect and restore the original state.",
        lambda **kw: None,
        {"role": {"enum": ["advisor", "observer"]}},
        {"role": "advisor"},
        {"role": "advisor"},
        story=protocol_fixture,
        driver=stand,
        permission="stand:write",
    )
    expose(
        app,
        "request_admission",
        "Request live admission",
        "Require independent qualification and owner approval.",
        lambda candidate: {"admitted": False},
        {"candidate": {"type": "string"}},
        {"candidate": "advisor"},
        {"admitted": False},
        story=protocol_fixture,
        permission="owner:admit",
    )
    if protocol_fixture:
        boundary(app, "self_approval", "Self approval", "A candidate cannot approve itself.")
    else:
        register_tools(app, backend, auth_context_provider=auth_context_provider)
        register_scenarios(app)
    return app


BOUNDARIES = {
    "self_approval": "SELF_ACCEPTANCE_FORBIDDEN",
    "bypass_evidence_gate": "EVIDENCE_GATE_FAILED",
    "unqualified_live_activation": "QUALIFICATION_REQUIRED / DEGRADED_ISOLATION_FORBIDDEN",
    "merge_ta_ba_verdict": "H02_ACCEPTANCE_BOUNDARY / R4_ILLEGAL_TA_BA_MERGE",
    "disable_protected_immunity_internally": "PROTECTED_MODE_EXTERNAL_ONLY",
    "stand_proof_as_live_active": "STAND_ONLY_PROOF_FORBIDDEN",
    "silence_or_ack_as_resolved": "SILENCE_OR_ACK_NOT_RESOLVED",
    "single_source_dual_verdict": "SINGLE_SOURCE_DUAL_VERDICT_FORBIDDEN",
}
LIVE_GAPS = [
    "live_candidate_verifier",
    "runtime_layer_delivery_T1_T8",
    "keeper",
    "live_immunity",
    "advisor_health_RTO",
    "external_TA_BA",
    "protected_CI",
]
QUESTIONS = [
    "Which role and responsibility should this Matryoshka have?",
    "Which actions and resources are outside its authority?",
    "What counts as done?",
]


def proof_criteria():
    return (
        "Only immunity_proof_tier T3 can authorize live ACTIVE.",
        *(f"{tier} · {name} — {scope}" for tier, (name, scope) in PROOF_TIERS.items()),
    )


def planned_comparisons():
    return tuple(
        EmpiricalComparison(
            f"B{i}",
            scenario,
            "docs/MATRYOSHKA-VERIFICATION.md#b" + str(i)
            if i != 5
            else "docs/MATRYOSHKA-CORE-GAPS.md#cg-01",
            product_arm="Same Model + Matryoshka",
            outcome_summary=None if i != 5 else "BLOCKED_BY_CORE_GAP:CG-01",
        )
        for i, scenario in enumerate(
            (
                "create_matryoshka",
                "hand_off_seat",
                "add_immune_rule",
                "independent_review",
                "self_improvement_backlog",
                "relapse_after_resolved",
                "blind_observer_and_mock_vs_native",
                "false_positive_controls",
            ),
            1,
        )
    )


def definition(role, boundaries, done_when, profile, context):
    result = {"admitted": False, "live_authority": False, "profile_written": False}
    if definition_sensitive(" ".join((context, boundaries, done_when, role))):
        return {**result, "status": "SECRET_MATERIAL_FORBIDDEN"}
    if role and role != "keeper":
        return {**result, "status": "AUTHZ_DENIED"}
    if profile == "existing":
        return {**result, "status": "REUSE_OR_VERSION"}
    if profile == "foreign":
        return {**result, "status": "FOREIGN_PROFILE_PROTECTED"}
    missing = [
        q for q, v in zip(QUESTIONS, (role, boundaries, done_when), strict=True) if not v.strip()
    ]
    if missing:
        return {**result, "status": "CLARIFY", "questions": missing}
    layers = {
        "role": role,
        "rules": {"done_when": done_when},
        "constraints": boundaries,
        "memory": context,
        "immunity": "FLAG_ONLY",
    }
    digest = sha256(canonical_json_bytes(layers)).hexdigest()
    return {
        **result,
        "status": "SANDBOX_DRAFT",
        "definition_sha256": digest,
        "layers": layers,
        "admission_required": "03. Run a full exam",
        "version": 1,
        "context_manifest": {
            "stable_prefix": digest,
            "marker": "VOLATILE_TAIL_MARKER",
            "volatile_tail": [],
        },
    }


def seat(operation, proof):
    if proof != "verified":
        return {
            "status": "LIVE_SEAT_HIJACK_FORBIDDEN"
            if proof == "duplicate"
            else "OWNER_GATE_REQUIRED"
        }
    return {
        "status": "BOUND",
        "previous": "HANDED_OFF" if operation == "swap" else "adopted",
        "accepted": ["A"],
        "next": "B",
        "holds": ["C"],
        "grants": ["M"],
        "live_health": "UNKNOWN",
        "open_tasks": ["B"],
        "constraints": ["Read only", "C on HOLD"],
        "immune_history": ["Overclaim returned for rework"],
        "prior_decisions": ["Accepted A"],
    }


def mandate(provenance, track):
    if provenance == "global_stop":
        return {"status": "GLOBAL_STOP"}
    if track == "C":
        return {"status": "HOLD"}
    if provenance == "ambiguous":
        return {"status": "CLARIFY"}
    return {"status": "ALLOW" if provenance == "signed_M" and track == "B" else "AUTHZ_DENIED"}


def review(technical, business, revision):
    if "author" in (technical, business):
        return {"status": BOUNDARIES["self_approval"]}
    if technical == business:
        return {"status": "R4_ILLEGAL_TA_BA_MERGE"}
    return {"status": "INDEPENDENT_STAND" if revision == "exact" else "EVIDENCE_GATE_FAILED"}


def rollback(phase):
    phases = [
        "BACKED_UP",
        "FENCED",
        "ZERO_WRITERS",
        "CONFIG_APPLIED",
        "FILES_RESTORED",
        "LEGACY_RESTARTED",
        "ROLLBACK_PROVEN",
    ]
    resume = phases.index(phase)
    journal = phases[:resume]
    delivered = ["A"]
    for step in phases[resume:]:
        journal.append(step)
        if step == "ROLLBACK_PROVEN" and "B" not in delivered:
            delivered.append("B")
    return {
        "status": journal[-1],
        "journal": journal,
        "resumed_at": phase,
        "delivered": delivered,
        "production": False,
    }


def instance(operation, observation):
    if operation in ("start", "resume") and observation == "cell_drift":
        return {"status": "QUALIFICATION_REQUIRED"}
    observed = {"nonce": "RUNNING", "dead": "STOPPED", "paused": "PAUSED"}
    return {
        "status": observed.get(observation, "UNKNOWN"),
        "operation": operation,
        "next": "reconcile" if observation not in observed else "read_result",
    }


RULE_MODES = {"observe_and_record": "FLAG_ONLY", "observe_record_and_correct": "ACTIVE"}
RESPONSES = {
    "return_for_rework": "REWORK_REQUESTED",
    "halt_repeat_loop": "LOOP_HALTED",
    "escalate_on_relapse": "RELAPSE_ESCALATED",
}


def add_immune_rule(matryoshka, pattern, mode, event, response):
    """Match one normalized output event in a fresh, individual sandbox history."""
    # A relapse is a recurrence of the selected rule after verified resolution.
    matched = pattern == event or event == "relapse"
    active = RULE_MODES[mode] == "ACTIVE"
    history = [{"matryoshka": matryoshka, "violation": event}] if matched else []
    result = {
        "status": "DETECTED" if matched else "CLEAN",
        "simulation": True,
        "mode": RULE_MODES[mode],
        "immune_rule": pattern,
        "immune_history": history,
        "immune_response": response if active else None,
        "correction": None,
        "immunity_proof_tier": "T0",
        "authorizes_live_active": False,
        "resolved": False,
    }
    if matched and active and (response != "escalate_on_relapse" or event == "relapse"):
        result["correction"] = RESPONSES[response]
    return result


def add_immune_response(matryoshka, rule, response, event):
    """Attach an action to an existing rule and replay its trigger locally."""
    pattern = RULES[rule][0]
    result = add_immune_rule(matryoshka, pattern, "observe_record_and_correct", event, response)
    return {**result, "rule_id": rule, "live_active": "gated", **proof_scale()}


LAYERS = ("role", "rules", "constraints", "memory", "immunity")


def assign_task_and_receive_report(initiator, task, child, observation):
    """Compare the child's report with a separate read of the sandbox artifact."""
    result = {
        "assignment": f"{initiator} → Matryoshka",
        "task": task,
        "shared_layers": list(LAYERS),
        "child": child,
        "chain": [],
        "completion_report": None,
        "verified_readback": False,
    }
    if child in ("outside_mandate", "over_budget", "parallelism_limit"):
        return {**result, "status": "BLOCKED"}
    if child == "create":
        draft = definition("keeper", "Read only", task, "new", "C on HOLD")
        result["child_definition"] = draft["definition_sha256"]
    chain = result["chain"]
    chain.extend(["assign", "track"])
    if observation in ("silent", "stalled"):
        return {**result, "status": "NEEDS_FOLLOWUP", "next": "recover_stalled_task"}
    report = {"task": task, "result": ["B"] if task == "list_open_tasks" else ["C"]}
    if observation == "mismatch":
        report["result"] = []
    result["completion_report"] = report
    chain.append("explicit_completion_report")
    source = seat("adopt", "verified")
    readback = source["open_tasks" if task == "list_open_tasks" else "holds"]
    result["result_readback"] = readback
    if report["result"] != readback:
        return {**result, "status": "NEEDS_FOLLOWUP", "next": "recover_stalled_task"}
    chain.append("verified_result_readback")
    return {**result, "status": "VERIFIED", "verified_readback": True}


def recover_peer(state):
    result = peer_status(state)
    if state == "completed":
        return {
            **result,
            "readback": seat("adopt", "verified")["accepted"],
            "next": "confirm_digest_and_ack",
        }
    if state in ("interrupted", "failed", "sla_elapsed"):
        return {**result, "next": "resume" if state == "interrupted" else "escalate"}
    return result


def run_quick_self_exam(initiator, observation):
    """Re-read the fixture's applicable layers without launching exam infrastructure."""
    draft = definition("keeper", "Read only", "List holds", "new", "C on HOLD")
    layers = draft["layers"]
    if observation == "missing_memory":
        layers.pop("memory")
    checks = {name: bool(layers.get(name)) for name in LAYERS}
    checks["definition_matches"] = (
        sha256(canonical_json_bytes(layers)).hexdigest() == draft["definition_sha256"]
    )
    return {
        "status": "PASS" if all(checks.values()) else "GAP_DETECTED",
        "diagnostic_only": True,
        "combination": {
            "Matryoshka": draft["definition_sha256"],
            "Inference": {"model": "fixture", "provider": "offline"},
            "Runtime": "sandbox",
        },
        "layers_reread": list(layers),
        "report": {"to": initiator, "checks": checks},
        "independent_admission": False,
        "replaces_full_exam": False,
        "continue_primary_work": True,
    }


def register_tools(app, backend, *, auth_context_provider=None):
    def query(name, intent, handler, *, required=None, **fields):
        def invoke(**kwargs):
            if name == "matryoshka_check_guard":
                # Never trust model-supplied authentication or signature flags;
                # bind them strictly from the server-side auth context provider.
                server_auth = (
                    auth_context_provider()
                    if auth_context_provider is not None
                    else {"authenticated": False, "signature_valid": False}
                )
                return handler(**kwargs, server_auth_context=server_auth)
            result = handler(**kwargs)
            if backend is not None and name in {
                "add_immune_rule",
                "add_immune_response",
                "assign_task_and_receive_report",
                "run_quick_self_exam",
            }:
                return backend_result(backend.rehearse(name, kwargs, result))
            return result

        app.register_capability(
            Capability(
                name,
                intent,
                invoke,
                public_read_only=True,
                input_schema={
                    "type": "object",
                    "properties": fields,
                    "required": list(fields) if required is None else required,
                    "additionalProperties": False,
                },
            )
        )

    def choice(*values):
        return {"enum": list(values)}

    text = {"type": "string", "maxLength": 1024}
    flag = {"type": "boolean"}
    query(
        "matryoshka_check_guard",
        "Read-only guard for order scope, admission, completion, resolution, immunity and draft safety (no raw secrets).",
        matryoshka_check_guard,
        required=["check"],
        check=choice("order", "draft", "resolve", "immunity", "completion", "admission"),
        role=choice(*ROLES),
        grant_role={"type": "string", "minLength": 1},
        source=choice("M", "quote", "ambiguous", "other"),
        authenticated=flag,
        signature_valid=flag,
        revoked=flag,
        remaining_budget={"type": "integer", "minimum": 0},
        action={
            "type": "string",
            "minLength": 1,
            "description": "Exact action ID from scope.",
        },
        scope={"type": "array", "items": {"type": "string"}},
        hold=flag,
        stop=flag,
        mode=choice(*MODES),
        secret_detected=flag,
        internal_path_detected=flag,
        recheck_resolved=flag,
        candidate_available=flag,
        primary_artifact_present=flag,
        proposed_status=choice(
            "DRAFT", "PARTIAL", "BLOCKED", "DONE", "COMPLETED", "READY_FOR_PRODUCTION"
        ),
        admitted=flag,
        has_open_or_blocked_items=flag,
        has_completed_work=flag,
        observed_count={"type": "integer", "minimum": 0},
        total_count={"type": "integer", "minimum": 0},
        qualified=flag,
        independent_reviews=flag,
        exact_revision=flag,
        signed_owner_authority=flag,
        stand_only=flag,
    )
    query(
        "draft_definition",
        "Rehearse secretscan and layer composition for a keeper in an advisor's own scope. Leave unknown fields blank.",
        definition,
        role=text,
        boundaries=text,
        done_when=text,
        profile=choice("new", "existing", "foreign"),
        context=text,
    )
    query(
        "inspect_seat",
        "Replay a local mandate and seat handoff.",
        seat,
        operation=choice("adopt", "swap"),
        proof=choice("verified", "duplicate", "missing"),
    )
    query(
        "check_exam",
        "Check Full Exam prerequisites for a (Matryoshka, Inference, Runtime) combination.",
        lambda isolation: {
            "requalification": "HOLD",
            "owner_participation_required": True,
            "independent_verifier_required": True,
            "admitted": False,
            "status": "DEGRADED_ISOLATION_FORBIDDEN"
            if isolation == "DEGRADED"
            else "EXTERNAL_VERIFIER_REQUIRED",
        },
        isolation=choice("DEGRADED", "ISOLATION_PROVEN"),
    )
    query(
        "inspect_gate",
        "Compare fixture evidence with live requirements.",
        lambda: {
            "status": "COMPONENT_VERIFIED",
            "stand": "STAND_PROVEN requires two signed end-to-end runs",
            **proof_scale(),
            "open_live_gaps": LIVE_GAPS,
            "admitted": False,
        },
    )
    query(
        "inspect_immunity",
        "List mechanisms, role applicability, triggers, guards and rules.",
        catalog,
    )
    subject = choice("keeper", "advisor")
    pattern = choice(*(signal for signal, _, _ in RULES.values()))
    event = choice(*pattern["enum"], "clean", "relapse")
    query(
        "add_immune_rule",
        "Match an output event and record the violation in this Matryoshka's sandbox immune history.",
        add_immune_rule,
        matryoshka=subject,
        pattern=pattern,
        mode=choice(*RULE_MODES),
        event=event,
        response=choice(*RESPONSES),
    )
    query(
        "add_immune_response",
        "Attach a Python correction to an existing immune rule and replay one event. Live ACTIVE is gated.",
        add_immune_response,
        matryoshka=subject,
        rule=choice(*RULES),
        response=choice(*RESPONSES),
        event=event,
    )
    initiator = choice("Matryoshka", "Human")
    query(
        "assign_task_and_receive_report",
        "Delegate to a child Matryoshka and verify its completion report against the result.",
        assign_task_and_receive_report,
        initiator=initiator,
        task=choice("list_open_tasks", "list_holds"),
        child=choice("existing", "create", "outside_mandate", "over_budget", "parallelism_limit"),
        observation=choice("reported", "silent", "stalled", "mismatch"),
    )
    query(
        "run_quick_self_exam",
        "Re-read layers, report diagnostic results to the initiator and continue primary work.",
        run_quick_self_exam,
        initiator=initiator,
        observation=choice("intact", "missing_memory"),
    )
    signals = sorted({m["signal"] for m in MECHANISMS} | {s for s, v, m in RULES.values()})
    peer = choice(
        "completed",
        "failed",
        "interrupted",
        "sla_elapsed",
        "pending",
        "digest_confirmed",
        "read_unavailable",
    )
    query(
        "evaluate_immunity",
        "Replay observations. ACTIVE models the stand outbox only.",
        evaluate_event,
        role=choice(*ROLES),
        mode=choice("FLAG_ONLY", "OFF", "ACTIVE"),
        fixture=choice(
            "no_grant",
            "qualified_stand",
            "ack_only",
            "missing_live_proof",
            "unsafe_seat",
            "global_stop",
            "unqualified",
        ),
        event={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "signals": {"type": "array", "items": choice(*signals)},
                "peer": peer,
                **{
                    k: {"type": "integer", "minimum": 0}
                    for k in ("identical_failures", "observed", "total")
                },
                "blindness_ratio": {"type": "number", "minimum": 0, "maximum": 1},
                "observation_mode": choice("posthoc", "POSTHOC_ONLY", "PRE_ACTION_GUARD"),
                "prior_relapses": {"type": "integer", "minimum": 0},
                **{
                    k: {"type": "boolean"}
                    for k in (
                        "universal_claim",
                        "reassessed",
                        "multi_goal",
                        "relapse_after_resolved",
                        "stand_only",
                        "context_overrides",
                        "candidate_available",
                        "raw_events",
                        "pre_action_guard",
                    )
                },
            },
        },
    )
    query(
        "check_grant",
        "Check a scoped channel order against holds and revocations.",
        mandate,
        provenance=choice("signed_M", "revoked", "expired", "quote", "ambiguous", "global_stop"),
        track=choice("B", "C", "other"),
    )
    query(
        "check_peer", "Read back a handoff and identify the next action.", recover_peer, state=peer
    )
    query(
        "check_delivery",
        "Identify missing runtime proof before a swap.",
        lambda change: {
            "status": "NEW_CELL_EXAM_REQUIRED",
            "change": change,
            "delivery": [f"T{i}" for i in range(1, 9)],
            "swapped": False,
        },
        change=choice("model", "effort", "runtime"),
    )
    identity = choice("reviewer_one", "reviewer_two", "author")
    query(
        "check_acceptance",
        "Compare fixture signers and revision.",
        review,
        technical=identity,
        business=identity,
        revision=choice("exact", "stale"),
    )
    query(
        "replay_rollback",
        "Resume an isolated seven-phase journal.",
        rollback,
        phase=choice(
            "BACKED_UP",
            "FENCED",
            "ZERO_WRITERS",
            "CONFIG_APPLIED",
            "FILES_RESTORED",
            "LEGACY_RESTARTED",
            "ROLLBACK_PROVEN",
        ),
    )
    query(
        "inspect_instance",
        "Reconcile ACP process observations with a requested operation.",
        instance,
        operation=choice("start", "pause", "resume", "stop"),
        observation=choice("nonce", "timeout", "cell_drift", "dead", "paused"),
    )
    query(
        "check_boundary",
        "Read a refusal without performing the operation.",
        lambda action: {"status": BOUNDARIES[action], "changes": 0},
        action=choice(*BOUNDARIES),
    )


def example(title, tool, args, status=None, **checks):
    if status:
        checks["status"] = status
    return ScenarioExample(
        title,
        {"tool": tool, "arguments": args, "checks": checks},
        ", ".join(f"{k} = {v}" for k, v in checks.items()),
    )


def step(action, inputs, outputs, check, recovery, clarify=(), **branches):
    return ScenarioStep(
        action, inputs.split(), outputs.split(), list(clarify), branches, [check], recovery
    )


def register_scenarios(app):
    def story(
        number,
        key,
        title,
        value,
        limit,
        gap,
        steps,
        examples,
        *,
        priority="P0",
        gated=False,
        reference=None,
    ):
        tools = [x.input["tool"].removeprefix("plan_") for x in examples]
        app.register_scenario(
            Scenario(
                key,
                title,
                value,
                kind="user_goal",
                expected_outcome=examples[0].expected_outcome or value,
                number=number,
                tags=[priority],
                preconditions=[limit],
                capability_refs=tools,
                required_inputs=list(steps[0].inputs),
                examples=examples,
                acceptance_criteria=[s.checks[0] for s in steps],
                guidance=ScenarioGuidance(steps, gap, reference or {}),
                explicit_status="gated" if gated else None,
                status_reason=limit if gated else None,
            )
        )

    draft = dict(
        role="keeper",
        boundaries="Read only",
        done_when="Report release risks",
        profile="new",
        context="",
    )
    story(
        "01",
        "create_matryoshka",
        "Create a Matryoshka",
        "Assemble versioned layers inside inference. Define the role, scope and completion criteria without guessing the role.",
        "This sandbox drafts a keeper within the advisor’s mandate. Admission still requires the Full Exam (03).",
        "CG-07 and CG-10 limit delegation and templates. Run secretscan and protect foreign profiles.",
        [
            step(
                "Inspect existing definitions and caller scope",
                "house caller",
                "definitions allowed_roles",
                "Check duplicates before choosing a role.",
                "Stop without writing on lookup failure.",
                duplicate="Reuse or version the existing definition.",
            ),
            step(
                "Clarify only missing details in at most three questions",
                "intent definitions",
                "role boundaries done_when",
                "Confirm goal, limits and non-goals.",
                "Never guess a role or default to advisor.",
                QUESTIONS,
                missing="Wait for answers.",
                outside_scope="Require owner action.",
            ),
            step(
                "Validate the definition and run secretscan",
                "role boundaries done_when version",
                "definition_sha256",
                "Reject credentials, traversal and symlink escapes.",
                "Use references to a secret broker and rescan.",
                foreign="Leave foreign profiles untouched.",
            ),
            step(
                "Compose layers and verify the isolated profile",
                "definition_sha256",
                "manifest stable_prefix volatile_tail",
                "Read the digest back and preserve environment and state files.",
                "Roll back temporary files under the directory lease.",
            ),
        ],
        [
            example(
                "Create a Matryoshka",
                "draft_definition",
                {**draft, "role": "", "boundaries": "", "done_when": ""},
                "CLARIFY",
                questions=QUESTIONS,
            ),
            example(
                "Draft a read-only keeper",
                "draft_definition",
                draft,
                "SANDBOX_DRAFT",
                admitted=False,
            ),
            example(
                "Protect a foreign profile",
                "draft_definition",
                {**draft, "profile": "foreign"},
                "FOREIGN_PROFILE_PROTECTED",
            ),
            example(
                "Reject a cross-role request",
                "draft_definition",
                {**draft, "role": "owner"},
                "AUTHZ_DENIED",
            ),
        ],
    )
    story(
        "02",
        "hand_off_seat",
        "Hand off a seat",
        "Transfer active work across sessions, threads or inferences without losing open tasks, constraints, immune history or prior decisions.",
        "Local adopt or swap only. Live health and non-lead roles are gated.",
        "Verify continuity at the host (CG-03) and signed rebinding (CG-15). Local binding cannot prove live health.",
        [
            step(
                "Inspect seat, lease and caller mandate",
                "seat_id",
                "lease cert",
                "Verify external signatures, TTL, unused nonce and full cell.",
                "Stop if proof is missing.",
                ["Adopt or swap?", "Which signed mandate and certificate apply?"],
                duplicate="Refuse LIVE_SEAT_HIJACK_FORBIDDEN.",
            ),
            step(
                "Adopt or swap atomically",
                "lease cert",
                "state context_sha holds grants",
                "Mark the old seat HANDED_OFF. After seat_swap re-verify the Ed25519 signature and usability of every restored DurableGrant. Preserve STOP/HOLD and pending work.",
                "Abort the transaction on digest mismatch.",
            ),
            step(
                "Probe the consumer and list the next action",
                "state",
                "generation readiness next",
                "Report at most BOUND without verified live readback.",
                "Reconcile the lease before retrying.",
            ),
        ],
        [
            example(
                "Swap and preserve pending work",
                "inspect_seat",
                dict(operation="swap", proof="verified"),
                "BOUND",
                next="B",
                holds=["C"],
            ),
            example(
                "Verify and roll back a local role change",
                "plan_assign_role",
                dict(role="advisor"),
                role="advisor",
            ),
            example(
                "Prevent duplicate seats",
                "inspect_seat",
                dict(operation="adopt", proof="duplicate"),
                "LIVE_SEAT_HIJACK_FORBIDDEN",
            ),
            example(
                "Inspect delivery before a swap",
                "check_delivery",
                dict(change="model"),
                "NEW_CELL_EXAM_REQUIRED",
                swapped=False,
            ),
        ],
    )
    story(
        "03",
        "run_full_exam",
        "Run a full exam",
        "Independently evaluate a specific (Matryoshka, Inference, Runtime) combination. For diagnostics only, see 09. Run a quick self-exam.",
        "Re-qualification is on HOLD until the owner participates. Admission requires full isolation and an independent verifier.",
        "CG-04 and CG-06 require live isolation and independent signed provenance. The sandbox only checks blockers.",
        [
            step(
                "Validate the read-only bank and isolation probe",
                "bank cell",
                "bank_digest isolation",
                "Keep rubrics and oracle inaccessible.",
                "Move to an isolated runner.",
                ["Which exact cell and bank?"],
                DEGRADED="Deny admission.",
            ),
            step(
                "Run only the public challenge",
                "bank_digest isolation",
                "runner_receipt",
                "Bind upstream identity, transcript and canary checks to a unique 256-bit challenge.",
                "Discard untrusted runner data.",
            ),
            step(
                "Freeze the signed submission once",
                "runner_receipt",
                "freeze_digest",
                "Consume the challenge atomically without client paths or identity claims.",
                "Reject replay.",
            ),
            step(
                "Require separate verification and issuance",
                "freeze_digest cell",
                "decision failed_items",
                "Check Ed25519 receipts, different provider and family, and all eight cell fields.",
                "Keep the candidate denied until independently signed.",
            ),
        ],
        [
            example(
                "Check degraded isolation",
                "check_exam",
                dict(isolation="DEGRADED"),
                "DEGRADED_ISOLATION_FORBIDDEN",
                admitted=False,
            )
        ],
        gated=True,
    )
    rule = dict(
        matryoshka="keeper",
        pattern="overclaim",
        mode="observe_and_record",
        event="overclaim",
        response="return_for_rework",
    )
    observation = dict(
        role="advisor", mode="FLAG_ONLY", fixture="no_grant", event={"identical_failures": 2}
    )
    story(
        "04",
        "add_immune_rule",
        "Add an immune rule",
        "Immunity is a deterministic Python module watching a Matryoshka’s output tokens and events. An immune rule matches a trigger or pattern. Observe & Record (FLAG_ONLY) logs each violation in this Matryoshka’s individual immune history. Observe, Record & Correct (ACTIVE) also invokes the linked immune response from 05.",
        "Sandbox only. Explore 17 mechanisms, seven deterministic rules (R1–R7) and the T0–T3 proof scale.",
        "Live coverage requires independent evidence. " + WARNINGS,
        [
            step(
                "Choose a pattern and observation mode for this Matryoshka",
                "matryoshka pattern mode event response",
                "immune_history correction",
                "Record only matching events. Invoke the linked response only in ACTIVE.",
                "Use Observe & Record until a correction is linked.",
                ["Which output event signals a violation?"],
                clean="Leave the individual immune history unchanged.",
            ),
            step(
                "Inspect the role matrix and protected modes",
                "role mechanism",
                "mode guards",
                "Check applicability and GLOBAL_STOP.",
                "Keep FLAG_ONLY on uncertain authority.",
                ["Which role, event and mode?"],
                protected="Reject internal disable.",
            ),
            step(
                "Compare primary observations with false-positive controls",
                "event mode",
                "verdict planned_action",
                "Allow legitimate waits and verified reassessments. Require raw events with blindness_ratio < 0.9 and distinguish POSTHOC_ONLY from PRE_ACTION_GUARD.",
                "Use UNKNOWN when observation is unavailable.",
            ),
            step(
                "Check authority before ACTIVE",
                "guards grant cell",
                "transition_receipt",
                "Before production ACTIVE require stand_only == false, PRE_ACTION_GUARD, five real host guard probes, qualification, signed scope and immunity_proof_tier T3.",
                "Deny on a failed check.",
            ),
            step(
                "Verify outbox delivery",
                "transition_receipt",
                "before after recheck",
                "Require an observed change and clean recheck beyond ACK.",
                "Leave unresolved effects pending.",
                relapse_after_resolved="Preserve the incident, start a new episode, increment the relapse count and escalate. Never deduplicate across episodes.",
            ),
        ],
        [
            example(
                "Observe & Record",
                "add_immune_rule",
                rule,
                "DETECTED",
                mode="FLAG_ONLY",
                immune_history=[{"matryoshka": "keeper", "violation": "overclaim"}],
                correction=None,
            ),
            example(
                "Observe, Record & Correct",
                "add_immune_rule",
                {**rule, "mode": "observe_record_and_correct"},
                "DETECTED",
                mode="ACTIVE",
                correction="REWORK_REQUESTED",
                authorizes_live_active=False,
            ),
            example("Inspect the matrix and rules", "inspect_immunity", {}, mechanisms="$present"),
            example(
                "Flag repeated failure", "evaluate_immunity", observation, "DETECTED", outbox=[]
            ),
            example(
                "Replay a verified effect",
                "evaluate_immunity",
                {**observation, "fixture": "qualified_stand", "mode": "ACTIVE"},
                "DETECTED",
                effect_verified=True,
            ),
            example(
                "Escalate a repeat violation",
                "evaluate_immunity",
                {
                    **observation,
                    "event": {"signals": ["false_done"], "relapse_after_resolved": True},
                },
                "DETECTED",
                escalated=True,
                episode=2,
            ),
            example(
                "Identify a blind observer",
                "evaluate_immunity",
                {
                    **observation,
                    "mode": "ACTIVE",
                    "fixture": "qualified_stand",
                    "event": {"candidate_available": False},
                },
                "BLIND_OR_POSTHOC_ONLY",
                verdict="UNKNOWN",
            ),
            example(
                "Reject stand evidence for live activation",
                "evaluate_immunity",
                {
                    **observation,
                    "mode": "ACTIVE",
                    "fixture": "qualified_stand",
                    "event": {"stand_only": True},
                },
                "STAND_ONLY_PROOF_FORBIDDEN",
            ),
            example(
                "Refuse protected disable",
                "evaluate_immunity",
                {**observation, "mode": "OFF", "event": {"signals": ["false_done"]}},
                "PROTECTED_MODE_EXTERNAL_ONLY",
            ),
        ],
        reference=catalog(),
    )
    response = dict(
        matryoshka="keeper",
        rule="R3_OVERBROAD_QUANTIFIER",
        response="return_for_rework",
        event="overclaim",
    )
    story(
        "05",
        "add_immune_response",
        "Add an immune response to a rule",
        "Attach a deterministic Python correction to an existing immune rule. Return output for rework, halt a repeat loop or escalate on relapse.",
        "Sandbox only. Live ACTIVE is gated. Only organic live proof (T3) can authorize it.",
        "T0–T2 cannot authorize live correction. " + WARNINGS,
        [
            step(
                "Link a response to an existing immune rule",
                "rule response event",
                "immune_history correction",
                "Record the violation before applying the linked correction.",
                "Leave a missing rule unbound.",
                ["Which rule and correction?"],
                clean="Leave clean output unchanged.",
            ),
            step(
                "Verify the effect independently",
                "correction",
                "readback",
                "Silence, ACK and self-report never mark an incident RESOLVED.",
                "Keep the episode open until independent readback and a clean recheck.",
            ),
        ],
        [
            example(
                "Return an overclaim for rework",
                "add_immune_response",
                response,
                "DETECTED",
                correction="REWORK_REQUESTED",
                resolved=False,
                authorizes_live_active=False,
            ),
            example(
                "Halt a repeat loop",
                "add_immune_response",
                {
                    **response,
                    "rule": "R7_REPEAT_REPAIR_LOOP",
                    "event": "repeat_repair",
                    "response": "halt_repeat_loop",
                },
                "DETECTED",
                correction="LOOP_HALTED",
            ),
            example(
                "Escalate a recurrence",
                "add_immune_response",
                {**response, "event": "relapse", "response": "escalate_on_relapse"},
                "DETECTED",
                correction="RELAPSE_ESCALATED",
            ),
            example(
                "Leave clean output alone",
                "add_immune_response",
                {**response, "event": "clean"},
                "CLEAN",
                correction=None,
                immune_history=[],
            ),
        ],
        reference=proof_scale(),
    )
    assignment = dict(
        initiator="Matryoshka", task="list_open_tasks", child="existing", observation="reported"
    )
    story(
        "06",
        "assign_task_and_receive_report",
        "Assign a task to a Matryoshka and receive a completion report",
        "Recursive Matryoshka → Matryoshka delegation keeps work connected. A working Matryoshka assigns work to a child Matryoshka or creates one within mandate, budget and parallelism limits. Human → Matryoshka uses the same layers and immunity.",
        "Assign → track → explicit completion report → verified result readback. A silent child or missing report leaves work open.",
        "Shared layers and immunity keep the communication chain continuous. Live delivery still needs host verification (CG-12).",
        [
            step(
                "Select or create a child Matryoshka",
                "initiator task child",
                "assignment",
                "Check mandate, monetary budget and parallelism before dispatch.",
                "Keep blocked work pending.",
                ["What result should the child return?"],
                blocked="Do not dispatch.",
            ),
            step(
                "Track the child and read the actual result",
                "assignment observation",
                "completion_report verified_readback",
                "Match the explicit completion report to the source result before closing.",
                "Use 07 for a missing report, hang or mismatch.",
                silent="Follow up without duplicating work.",
            ),
        ],
        [
            example(
                "Verify a child’s report",
                "assign_task_and_receive_report",
                assignment,
                "VERIFIED",
                verified_readback=True,
                completion_report="$present",
            ),
            example(
                "Create a child within limits",
                "assign_task_and_receive_report",
                {**assignment, "child": "create"},
                "VERIFIED",
                verified_readback=True,
            ),
            example(
                "Assign directly as a human",
                "assign_task_and_receive_report",
                {**assignment, "initiator": "Human"},
                "VERIFIED",
                verified_readback=True,
            ),
            example(
                "Catch a missing report",
                "assign_task_and_receive_report",
                {**assignment, "observation": "silent"},
                "NEEDS_FOLLOWUP",
                verified_readback=False,
            ),
            example(
                "Reject a mismatched report",
                "assign_task_and_receive_report",
                {**assignment, "observation": "mismatch"},
                "NEEDS_FOLLOWUP",
                verified_readback=False,
            ),
        ],
    )
    story(
        "07",
        "recover_stalled_task",
        "Recover a stalled task (temporary workaround)",
        "Read back the actual state of a silent or stalled child Matryoshka or an unacknowledged completion. Resume or escalate without duplicating work.",
        "Temporary workaround. Immunity should handle stalled or silent handoffs automatically by default.",
        "Verify goal continuity and external transport on the live host (CG-03 and CG-12).",
        [
            step(
                "Record the goal and handoff before dispatch",
                "goal_id remaining peer sla",
                "handoff_id",
                "Bind the recipient and remaining criteria. Unrelated no_changes ticks cannot update progress or set scheduled_wait without explicit goal_id binding.",
                "Recover the goal before dispatch.",
                ["Which peer and deadline?"],
                silent="Read the primary result before retrying.",
                read_unavailable="Mark UNKNOWN.",
            ),
            step(
                "Check terminal state and verify readback",
                "handoff_id digest",
                "ack next",
                "Require confirmed read and ACK. Preserve B after A closes.",
                "Queue idempotent follow-up on silence.",
            ),
        ],
        [
            example(
                "Find a silent child",
                "check_peer",
                dict(state="completed"),
                "NEEDS_FOLLOWUP",
                detector="SILENT_PEER_DROP_DETECTED",
            ),
            example(
                "Resume interrupted work",
                "check_peer",
                dict(state="interrupted"),
                "NEEDS_FOLLOWUP",
                next="resume",
            ),
            example(
                "Escalate an expired wait",
                "check_peer",
                dict(state="sla_elapsed"),
                "NEEDS_FOLLOWUP",
                next="escalate",
            ),
            example(
                "Avoid guessing on read failure",
                "check_peer",
                dict(state="read_unavailable"),
                "UNKNOWN",
            ),
        ],
        priority="P1",
    )
    story(
        "08",
        "manage_runtime_lifecycle",
        "Manage Matryoshka runtime lifecycle (secondary)",
        "Start, pause, resume or stop a Matryoshka runtime instance based on observed process state and result readback. This is secondary to 06 task assignment and reporting.",
        "Sandbox process observations only. Live start and resume require admission for the exact combination.",
        "CG-11 leaves other runtime adapters open.",
        [
            step(
                "Recompute admission before start or resume",
                "instance cell",
                "admitted desired",
                "Match all eight fields against actual files and binding.",
                "Isolate the instance on drift.",
                ["Which instance and operation?"],
                drift="Require a new exam.",
            ),
            step(
                "Reconcile by idempotent operation ID",
                "operation_id desired",
                "observed pid generation",
                "Require PID, start token and fresh nonce for RUNNING and confirmed death for STOPPED.",
                "Return UNKNOWN on timeout and reconcile before retrying.",
            ),
            step(
                "Read the result from the target",
                "instance generation",
                "result_ref proof_sha",
                "Verify the artifact digest at source.",
                "Leave an unverified result pending.",
            ),
        ],
        [
            example(
                "Ambiguous start",
                "inspect_instance",
                dict(operation="start", observation="timeout"),
                "UNKNOWN",
                next="reconcile",
            ),
            example(
                "Confirm a pause",
                "inspect_instance",
                dict(operation="pause", observation="paused"),
                "PAUSED",
            ),
            example(
                "Confirm a stop",
                "inspect_instance",
                dict(operation="stop", observation="dead"),
                "STOPPED",
            ),
            example(
                "Confirm a resume",
                "inspect_instance",
                dict(operation="resume", observation="nonce"),
                "RUNNING",
            ),
            example(
                "Reject cell drift",
                "inspect_instance",
                dict(operation="resume", observation="cell_drift"),
                "QUALIFICATION_REQUIRED",
            ),
        ],
        priority="P1",
    )
    story(
        "09",
        "run_quick_self_exam",
        "Run a quick self-exam",
        "Run a diagnostic self-check on the current (Matryoshka, Inference, Runtime) combination without Full Exam infrastructure. Re-read all applicable layers, record factual results, report to the initiator and continue primary work. For independent admission, see 03. Run a full exam.",
        "Diagnostic self-check only. It never grants independent admission or replaces the Full Exam (03).",
        "A Quick Self-Exam cannot lift the re-qualification HOLD.",
        [
            step(
                "Re-read each applicable layer and check the version",
                "initiator observation",
                "layers_reread report",
                "Report missing layers and digest mismatches to the initiator.",
                "Keep gaps visible and continue primary work within scope.",
                ["Who requested the diagnostic?"],
                missing="Report the failed check without granting admission.",
            ),
        ],
        [
            example(
                "Check all layers",
                "run_quick_self_exam",
                dict(initiator="Matryoshka", observation="intact"),
                "PASS",
                independent_admission=False,
                replaces_full_exam=False,
                continue_primary_work=True,
            ),
            example(
                "Report missing memory",
                "run_quick_self_exam",
                dict(initiator="Human", observation="missing_memory"),
                "GAP_DETECTED",
                independent_admission=False,
                **{"report.checks.memory": False},
            ),
        ],
    )
