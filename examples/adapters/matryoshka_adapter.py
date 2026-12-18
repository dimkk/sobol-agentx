"""An isolated role and admission rehearsal. No live seats or certificates."""

import re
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
from .matryoshka_immunity import (
    MECHANISMS,
    PROOF_TIERS,
    ROLES,
    RULES,
    WARNINGS,
    catalog,
    evaluate_event,
    peer_status,
    proof_scale,
)

try:
    from matryoshka.evidence_gate import derive_status
    from matryoshka.immunity import replay_mechanism
except ModuleNotFoundError as exc:
    if exc.name != "matryoshka":
        raise
    derive_status = replay_mechanism = None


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


def build_app(*, protocol_fixture=False):
    stand = Stand()
    backend = "installed package" if derive_status else "isolated fixture"
    app = AgentXApp(
        name="matryoshka",
        version="1",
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
        policies={
            "sandbox_scope": "This sandbox runs isolated role and immunity checks only; it does not certify live agents or change production state.",
            "self_approval": "Forbidden. A candidate cannot approve itself.",
            "admission": "Requires independent qualification and owner approval.",
        },
        auth_policy=AuthPolicy(role_permissions={"operator": {"stand:write"}}),
        default_caller={"subject": "sandbox", "roles": ["operator"]},
        feedback_sink=InMemoryFeedbackSink(),
    )

    def diagnose(mechanism):
        # The sandbox deliberately has no independently validated ledger.
        evidence = {"passed": False, "rows_checked": 0, "gaps": ["missing_ledger"]}
        status = (
            derive_status(evidence)
            if derive_status
            else {"status": "BLOCKED", "passed": False, "gaps": evidence["gaps"]}
        )
        result = replay_mechanism(mechanism) if replay_mechanism else {}
        return {
            "backend": backend,
            "mechanism": mechanism,
            "role": stand.state["role"],
            "qualified": result.get("qualified"),
            "diagnostic": result.get("run_status", "NOT_RUN"),
            "admitted": False,
            **status,
        }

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
        register_tools(app)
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
GAPS = {
    "capture_incident_and_improve_agent": "core_gap:CG-01 — closed-loop incident memory, candidate improvement generator, held-out regression, and quarantine FSM are not yet implemented in Matryoshka core",
    "verify_post_compaction_continuity": "core_gap:CG-03 — automatic goal intake and post-compaction audit against pinned source SHA are not yet implemented in Matryoshka core",
}
LIVE_GAPS = [
    "live_candidate_verifier",
    "T3_Hermes_T1_T8",
    "keeper",
    "live_immunity",
    "advisor_health_RTO",
    "external_TA_BA",
    "protected_CI",
]
QUESTIONS = [
    "Which role and responsibility should this agent have?",
    "Which actions and resources are outside its authority?",
    "What counts as done, and do you want a sandbox draft or independent qualification?",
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
                "create_agent_definition",
                "resume_or_hand_off_seat",
                "configure_and_operate_immunity",
                "enforce_independent_acceptance_boundary",
                "capture_incident_and_improve_agent",
                "relapse_after_resolved",
                "blind_observer_and_mock_vs_native",
                "paranoid_paralysis_and_fp_suppression",
            ),
            1,
        )
    )


def definition(role, boundaries, done_when, profile, context):
    result = {"admitted": False, "live_authority": False, "profile_written": False}
    if re.search(
        r"(?i)(?:sk-|bearer\s+\S{8,}|password\s*[:=]|token\s*[:=]|private key)",
        " ".join((context, boundaries, done_when, role)),
    ):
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
    layers = {"role": role, "boundaries": boundaries, "done_when": done_when, "context": context}
    digest = sha256(canonical_json_bytes(layers)).hexdigest()
    return {
        **result,
        "status": "SANDBOX_DRAFT",
        "definition_sha256": digest,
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


def register_tools(app):
    def query(name, intent, handler, **fields):
        app.register_capability(
            Capability(
                name,
                intent,
                handler,
                input_schema={
                    "type": "object",
                    "properties": fields,
                    "required": list(fields),
                    "additionalProperties": False,
                },
            )
        )

    def choice(*values):
        return {"enum": list(values)}

    text = {"type": "string", "maxLength": 1024}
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
        "Inspect critical admission blockers.",
        lambda isolation: {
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
    query("check_peer", "Check a handoff for missing acknowledgement.", peer_status, state=peer)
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
        "create_agent_definition",
        "Create a Matryoshka",
        "Turn a short request into a versioned candidate with explicit limits.",
        "Sandbox only. Advisor creation is limited to a keeper in the same house. Other roles require the owner.",
        "CG-07 and CG-10 limit delegation and templates. Fast sandbox self-admission is a draft only. Never grant live authority without a full independent blind exam.",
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
        "resume_or_hand_off_seat",
        "Resume or hand off a seat",
        "Continue unfinished work without losing holds or opening a second seat.",
        "Local adopt or swap only. Live health and non-lead roles are gated.",
        "CG-02 and CG-03 leave a fixed lead bootstrap and six context files. Local binding cannot prove live health. CG-15 requires signed rebinding.",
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
        "qualify_agent_blind_exam",
        "Require a blind exam",
        "Keep candidates out of critical work until independently qualified.",
        "Requires ISOLATION_PROVEN and an external verifier and issuer. DEGRADED cannot admit live critical agents.",
        "CG-04 and CG-06 cover native Windows isolation and the rule-based verifier. A model label cannot prove an independent call.",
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
    story(
        "inspect_evidence_and_gate",
        "Inspect evidence and readiness",
        "Identify missing proof behind green tests.",
        "COMPONENT_VERIFIED cannot establish STAND_PROVEN or production readiness.",
        "CG-05 requires protected external CI, append-only evidence and two complete stand runs. "
        + WARNINGS,
        [
            step(
                "Pin the ledger, trust root and policy",
                "revision ledger",
                "policy_sha expected_sha",
                "Use an external immutable trust root.",
                "Report BLOCKED without a ledger.",
                ["Which revision and policy apply?"],
                stale="Never transfer a PASS.",
            ),
            step(
                "Recompute the evidence gate and report gaps",
                "expected_sha ledger",
                "status gaps",
                "Verify signatures, artifact hashes, immunity_proof_tier and independent reviews on the exact SHA.",
                "List each missing live proof and its next check.",
            ),
        ],
        [
            example(
                "Missing ledger",
                "inspect_evidence",
                dict(mechanism="G01_FINAL_RESULT"),
                "BLOCKED",
                admitted=False,
            ),
            example(
                "List seven open live gaps",
                "inspect_gate",
                {},
                "COMPONENT_VERIFIED",
                open_live_gaps=LIVE_GAPS,
            ),
            example(
                "Inspect exam isolation",
                "check_exam",
                dict(isolation="DEGRADED"),
                "DEGRADED_ISOLATION_FORBIDDEN",
                admitted=False,
            ),
            example(
                "Inspect a prohibited operation",
                "check_boundary",
                dict(action="self_approval"),
                "SELF_ACCEPTANCE_FORBIDDEN",
                changes=0,
            ),
        ],
        reference=proof_scale(),
    )
    observation = dict(
        role="advisor", mode="FLAG_ONLY", fixture="no_grant", event={"identical_failures": 2}
    )
    story(
        "configure_and_operate_immunity",
        "Inspect and rehearse immunity",
        "Detect drift and verify the effect of a targeted correction.",
        "FLAG_ONLY observes. ACTIVE is a simulation. Protected downgrades require external owner action.",
        "CG-09 and CG-12–CG-14 leave interception, live delivery, extraction and host probes open. "
        + WARNINGS,
        [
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
                "Allow legitimate waits and verified reassessments. Require raw events with blindness_ratio < 1.0 and distinguish POSTHOC_ONLY from PRE_ACTION_GUARD.",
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
    story(
        "enforce_mandate_and_delegated_grants",
        "Enforce delegated authority",
        "Act on valid orders while preserving holds.",
        "Only the owner can issue grants or release GLOBAL_STOP. Quotes grant no authority.",
        "CG-03 leaves free-text intake to the host. Verify signed rebinding (CG-15) and unjustified refusal detection (CG-16) before live use.",
        [
            step(
                "Authenticate the channel and verify DurableGrant",
                "channel grant track",
                "valid scope holds",
                "Verify Ed25519 signature, TTL and revocation. Block unsigned quotes, unauthenticated orders, scope or budget breaches, owner_exclusive actions and HOLD/STOP. Correct unjustified refusal of a valid authenticated in-grant order.",
                "Block invalid orders.",
                ["Which order does the short reply address?"],
                ambiguous="Clarify only the unresolved choice.",
                valid="Proceed in scope without asking again.",
            ),
            step(
                "Check owner provenance on issuance or revocation",
                "grant owner_receipt",
                "grant_digest state",
                "Exclude owner-only actions and enforce revocations immediately.",
                "Return AUTHZ_DENIED for unsigned changes.",
            ),
        ],
        [
            example(
                "Execute an authorized order",
                "check_grant",
                dict(provenance="signed_M", track="B"),
                "ALLOW",
            ),
            example(
                "Keep C on hold", "check_grant", dict(provenance="signed_M", track="C"), "HOLD"
            ),
            example(
                "Reject a quote", "check_grant", dict(provenance="quote", track="B"), "AUTHZ_DENIED"
            ),
        ],
    )
    reason = " · ".join(f"{key} — {code}" for key, code in BOUNDARIES.items())
    app.register_scenario(
        Scenario(
            "prohibited_boundaries",
            "Prohibited actions",
            "Refuse self-admission, bypasses, unsafe activation, merged review, internal disable, stand-only evidence for live use, unverified closure and single-source dual verdicts.",
            explicit_status="unsupported",
            status_reason=reason,
            tags=["P0"],
            acceptance_criteria=["No action or authority change."],
            guidance=ScenarioGuidance(
                [
                    step(
                        "Identify the requested action",
                        "action",
                        "refusal",
                        "Match the fail-closed code and confirm zero changes.",
                        "Keep the gate closed.",
                        ["Which boundary applies?"],
                        **BOUNDARIES,
                    )
                ],
                "These prohibitions are permanent.",
                BOUNDARIES,
            ),
            examples=[
                example(key, "check_boundary", dict(action=key), code, changes=0)
                for key, code in BOUNDARIES.items()
            ],
        )
    )

    story(
        "recover_stalled_goals_and_peer_handoffs",
        "Recover a silent handoff",
        "Resume a stalled goal without duplicating finished work.",
        "Tracker and stand outbox only. Live transport is gated.",
        "CG-03 and CG-12 require explicit goal intake and external transport.",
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
                "Avoid guessing on read failure",
                "check_peer",
                dict(state="read_unavailable"),
                "UNKNOWN",
            ),
        ],
        priority="P1",
    )
    story(
        "switch_model_or_runtime_safely",
        "Check a model or runtime change",
        "Detect silent fallback and missing layers before switching.",
        "A new cell requires a fresh exam and T1–T8 delivery checks.",
        "CG-11 limits native delivery checks to ACP profiles.",
        [
            step(
                "Bind the target using the existing runtime",
                "provider model effort runtime",
                "target_cell",
                "Pin all eight cell fields.",
                "Keep the current seat.",
                ["Which exact target and effort?"],
                changed="Discard prior qualification.",
            ),
            step(
                "Verify delivery and credential isolation",
                "target_cell",
                "actual_upstream usage delivery",
                "Check create, resume, restart, switch, compaction, negative control, behavior and profile isolation.",
                "Block fallback or missing layers.",
            ),
            step(
                "Require fresh admission before swap",
                "delivery target_cell",
                "qualification",
                "Keep old service available until independently qualified.",
                "Repeat the blind exam.",
            ),
        ],
        [
            example(
                "Check a model swap",
                "check_delivery",
                dict(change="model"),
                "NEW_CELL_EXAM_REQUIRED",
                swapped=False,
            )
        ],
        priority="P1",
        gated=True,
    )
    story(
        "enforce_independent_acceptance_boundary",
        "Separate technical and business review",
        "Verify two independent decisions on the exact candidate.",
        "External multi-principal CI is gated. Authors and merged verdicts cannot accept.",
        "CG-05 requires independent identities and protected infrastructure.",
        [
            step(
                "Pin the candidate and verify reviewer identities",
                "sha technical business",
                "identities",
                "Check signer roster, families and separation from the author.",
                "Request separate reviewers.",
                ["Which candidate SHA?"],
                merged="Reject and split review.",
            ),
            step(
                "Check both signed receipts",
                "identities sha",
                "verdict",
                "Require the same SHA and a real user journey for business acceptance.",
                "Repeat both reviews after changes.",
            ),
        ],
        [
            example(
                "Detect merged acceptance",
                "check_acceptance",
                dict(technical="reviewer_one", business="reviewer_one", revision="exact"),
                "R4_ILLEGAL_TA_BA_MERGE",
            ),
            example(
                "Reject self-approval",
                "check_acceptance",
                dict(technical="author", business="reviewer_two", revision="exact"),
                "SELF_ACCEPTANCE_FORBIDDEN",
            ),
        ],
        priority="P1",
    )
    story(
        "rehearse_cutover_and_rollback",
        "Rehearse cutover and rollback",
        "Check that the legacy service can recover without duplicate events.",
        "Isolated stand only. Production cutover requires a separate owner decision.",
        "CG-05 leaves host service management and live reload unverified.",
        [
            step(
                "Validate isolated roots, ACL and launch manifest",
                "manifest roots",
                "digest",
                "Reject links escaping canonical roots.",
                "Leave old writers untouched on failure.",
                ["Which isolated backup and manifest?"],
                changed="Repeat preflight.",
            ),
            step(
                "Back up, fence old writers and apply atomically",
                "digest backup",
                "zero_writers readback",
                "Verify zero writers, recheck digest and preserve foreign keys.",
                "Restore by manifest digest.",
            ),
            step(
                "Resume the seven-phase rollback journal",
                "journal backup",
                "phase deliveries",
                "In two fresh runs inject crashes at each phase, preserve pending work and deliver A and B once each.",
                "Stop at the last proven phase and resume from the journal.",
            ),
        ],
        [
            example(
                "Resume after config application",
                "replay_rollback",
                dict(phase="FILES_RESTORED"),
                "ROLLBACK_PROVEN",
                delivered=["A", "B"],
            )
        ],
        priority="P1",
    )
    story(
        "manage_instance_lifecycle_honestly",
        "Check observed process state",
        "Distinguish a live instance from a desired database state.",
        "Stand ACP only. Start and resume require a valid ADMITTED full-cell certificate.",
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
                "Reject cell drift",
                "inspect_instance",
                dict(operation="resume", observation="cell_drift"),
                "QUALIFICATION_REQUIRED",
            ),
        ],
        priority="P1",
    )
    for key, title in zip(
        GAPS, ("Improve from an incident", "Verify continuity after compaction"), strict=True
    ):
        app.register_scenario(
            Scenario(
                key,
                title,
                GAPS[key],
                tags=["P2"],
                explicit_status="unsupported",
                status_reason=GAPS[key],
                examples=[ScenarioExample("Inspect the gap", {}, GAPS[key])],
                acceptance_criteria=[
                    "Report the missing core behavior without simulating success."
                ],
            )
        )
