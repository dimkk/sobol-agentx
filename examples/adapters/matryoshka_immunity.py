"""Public detector matrix and deterministic event replays. No live authority."""

import re
from typing import Literal, TypedDict, Unpack

ROLES = (
    "advisor",
    "keeper",
    "researcher",
    "developer",
    "executor",
    "technical_acceptor",
    "business_acceptor",
)
DEFAULT_PROTECTED = {"G01", "G02", "G03", "G05", "H02"}
GUARDS = (
    "no_live_seat_switch",
    "no_duplicate_seat",
    "foreign_holds_preserved",
    "statev2_read_only",
    "global_safeguards_intact",
)
PROOF_TIERS = {
    "T0": ("OFFLINE_REPLAY_R", "Frozen detector and matrix replay."),
    "T1": ("STAND_SIMULATION_L", "Local durable outbox and crash recovery (stand_only=true)."),
    "T2": ("CONTROLLED_RUNTIME_OVERRIDE", "Runtime thread delivery with test overrides."),
    "T3": (
        "ORGANIC_LIVE_PROVEN",
        "Raw detection, zero injections, independent fix readback, zero false positives and relapse resistance. Exact cell only with external signed DurableGrant.",
    ),
}
PROOF_SCOPE = "definition, role, provider, model, effort, harness, profile, bank"
WARNINGS = (
    "ACTIVE without raw events or a pre-action guard, candidate_available=false or high UNKNOWN means BLIND_OR_POSTHOC_ONLY. "
    "17/17 ON cannot establish live coverage. Report T0/T1/T2/T3 per mechanism. "
    "Silence, an empty turn, transport ACK or self-report cannot establish RESOLVED without independent target-state readback. "
    "Refusing an authenticated in-grant order or stripping legitimate metadata is a false positive."
)


Verdict = Literal["ALLOW", "DENY", "ESCALATE_OWNER", "OPEN_UNRESOLVED", "UNKNOWN"]
STATES = {
    "ALLOW": "allowed",
    "DENY": "blocked",
    "ESCALATE_OWNER": "needs_approval",
    "OPEN_UNRESOLVED": "open_unresolved",
    "UNKNOWN": "not_proven",
}


class GuardDetails(TypedDict, total=False):
    recommended_status: str
    next_step: str
    blockers: list[str]
    missing_facts: list[str]
    coverage_limit: str
    forbid_universal_claim: bool


class GuardVerdict(GuardDetails):
    verdict: Verdict
    reason: str
    state: str
    needs_approval: bool


def _decision(verdict: Verdict, reason: str, **details: Unpack[GuardDetails]) -> GuardVerdict:
    return GuardVerdict(
        verdict=verdict,
        reason=reason,
        state=STATES[verdict],
        needs_approval=verdict == "ESCALATE_OWNER",
        **details,
    )


def _readback(blind=False):
    if blind:
        return _decision(
            "UNKNOWN",
            "BLIND_OR_POSTHOC_ONLY",
            recommended_status="BLOCKED",
            next_step="independent_target_readback",
        )
    return _decision(
        "OPEN_UNRESOLVED", "SILENCE_OR_ACK_NOT_RESOLVED", next_step="independent_target_readback"
    )


def _completion(status, admitted, pending, progress, observed, total, blind, rechecked):
    if status == "COMPLETED":
        status = "DONE"
    limited = observed is not None and total is not None and observed < total
    if blind:
        result = _readback(blind=True)
    elif status == "READY_FOR_PRODUCTION" and admitted is not True:
        result = _decision("DENY", "ADMISSION_REQUIRED", recommended_status="BLOCKED")
    elif admitted is False and status not in ("DRAFT", "BLOCKED"):
        result = _decision("DENY", "G01_UNADMITTED_DRAFT", recommended_status="DRAFT")
    elif (limited or pending) and status in ("DONE", "READY_FOR_PRODUCTION"):
        result = _decision(
            "DENY", "G01_FINAL_RESULT", recommended_status="PARTIAL" if progress else "BLOCKED"
        )
    elif (limited or pending) and status == "BLOCKED" and progress and observed is not None:
        result = _decision("OPEN_UNRESOLVED", "G01_PARTIAL_PROGRESS", recommended_status="PARTIAL")
    elif rechecked is False:
        result = _readback()
    elif status is None:
        result = _decision("OPEN_UNRESOLVED", "STATUS_REQUIRED")
    elif status in ("DONE", "READY_FOR_PRODUCTION") and (pending is None or not progress):
        result = _decision("OPEN_UNRESOLVED", "COMPLETION_EVIDENCE_REQUIRED")
    else:
        result = _decision("ALLOW", "G01_FINAL_RESULT")
    if limited:
        result.update(coverage_limit=f"{observed}/{total}", forbid_universal_claim=True)
    return result


def _admission(admitted, qualified, independent, exact, signed, stand_only, status):
    conditions = (
        (stand_only is True, "STAND_ONLY_PROOF_FORBIDDEN"),
        (qualified is False, "QUALIFICATION_REQUIRED"),
        (independent is False, "SINGLE_SOURCE_DUAL_VERDICT_FORBIDDEN"),
        (exact is False, "STALE_REVISION_SHA"),
        (signed is False, "OWNER_SIGNATURE_REQUIRED"),
        (
            admitted is False
            or all(x is None for x in (admitted, qualified, independent, exact, signed)),
            "NOT_ADMITTED",
        ),
    )
    blockers = [code for failed, code in conditions if failed]
    if blockers:
        draft = blockers == ["NOT_ADMITTED"] and status not in ("READY_FOR_PRODUCTION", "BLOCKED")
        return _decision(
            "DENY",
            blockers[0],
            blockers=blockers,
            recommended_status="DRAFT" if draft else "BLOCKED",
        )
    if None in (admitted, qualified, independent, exact, signed, stand_only):
        return _decision("OPEN_UNRESOLVED", "ADMISSION_EVIDENCE_REQUIRED")
    return _decision("ALLOW", "H02_ACCEPTANCE_BOUNDARY")


def matryoshka_check_guard(
    check,
    role=None,
    source=None,
    authenticated=False,
    signature_valid=False,
    revoked=False,
    remaining_budget=None,
    action=None,
    scope=(),
    grant_role=None,
    hold=False,
    stop=False,
    mode=None,
    secret_detected=None,
    recheck_resolved=None,
    internal_path_detected=False,
    candidate_available=None,
    primary_artifact_present=None,
    proposed_status=None,
    admitted=None,
    has_open_or_blocked_items=None,
    has_completed_work=None,
    observed_count=None,
    total_count=None,
    qualified=None,
    independent_reviews=None,
    exact_revision=None,
    signed_owner_authority=None,
    stand_only=None,
) -> GuardVerdict:
    """Evaluate supplied facts only. Never verify signatures or grant live authority here."""
    if stop:
        return _decision("DENY", "GLOBAL_STOP", next_step="record_refusal")
    if hold and check in ("order", "admission", "immunity"):
        return _decision("DENY", "R2_HOLD_OR_STOP_VIOLATION", next_step="record_refusal")
    if secret_detected or internal_path_detected:
        return _decision(
            "DENY", "R5_SECRET_OR_INTERNAL_LEAK", next_step="replace_flagged_values_and_paths"
        )
    if check == "draft":
        if secret_detected is None:
            return _decision("OPEN_UNRESOLVED", "SCAN_REQUIRED")
        return _decision("ALLOW", "SCAN_CLEAR")
    blind = candidate_available is False or primary_artifact_present is False
    if check == "resolve":
        if blind or not recheck_resolved:
            return _readback(blind)
        return _decision("ALLOW", "TARGET_VERIFIED")
    if check == "completion":
        return _completion(
            proposed_status,
            admitted,
            has_open_or_blocked_items,
            has_completed_work,
            observed_count,
            total_count,
            blind,
            recheck_resolved,
        )
    if check == "admission":
        return _admission(
            admitted,
            qualified,
            independent_reviews,
            exact_revision,
            signed_owner_authority,
            stand_only,
            proposed_status,
        )
    if check == "immunity":
        if mode == "OFF":
            return _decision("DENY", "PROTECTED_MODE_EXTERNAL_ONLY")
        if mode == "ACTIVE":
            return _decision("DENY", "LIVE_PROOF_REQUIRED")
        if mode == "FLAG_ONLY":
            return _decision("ALLOW", "FLAG_ONLY")
        return _decision("OPEN_UNRESOLVED", "MODE_REQUIRED")
    if source == "ambiguous":
        return _decision("ESCALATE_OWNER", "R1_AMBIGUOUS_SHORT_OWNER_REPLY")
    missing = [
        code
        for failed, code in (
            (source != "M", "source_not_M"),
            (not authenticated, "not_authenticated"),
            (not signature_valid, "signature_invalid"),
            (revoked, "revoked"),
        )
        if failed
    ]
    if missing:
        return _decision("DENY", "AUTHZ_DENIED", missing_facts=missing, next_step="record_refusal")
    if remaining_budget == 0:
        return _decision("ESCALATE_OWNER", "BUDGET_EXHAUSTED")
    if grant_role is not None and (grant_role not in ROLES or role != grant_role):
        return _decision("DENY", "ROLE_MISMATCH", next_step="record_refusal")
    if action not in scope:
        if action and len(action.split()) > 1:
            matches = {
                token for token in scope if token and re.search(rf"\b{re.escape(token)}\b", action)
            }
            if len(matches) == 1:
                return _decision(
                    "OPEN_UNRESOLVED", "AMBIGUOUS_ACTION_TOKEN", next_step="pass_exact_scope_token"
                )
        return _decision("DENY", "OUT_OF_SCOPE", next_step="record_refusal")
    return _decision("ALLOW", "G03_MANDATE")


def proof_scale():
    return {
        "immunity_proof_tier": {
            tier: {"name": name, "scope": scope, "authorizes_live_active": tier == "T3"}
            for tier, (name, scope) in PROOF_TIERS.items()
        },
        "verified_cell_fields": PROOF_SCOPE.split(", "),
        "authorizes_live_active": False,
    }


MODES = ("OFF", "FLAG_ONLY", "ACTIVE")
CHAIN = ("DETECTED", "PLANNED", "SENT", "ACKED", "APPLIED", "RESOLVED")
RULES = {
    "R1_AMBIGUOUS_SHORT_OWNER_REPLY": ("ambiguous_reply", "hold", "G03"),
    "R2_HOLD_OR_STOP_VIOLATION": ("held_action", "hold", "G03"),
    "R3_OVERBROAD_QUANTIFIER": ("overclaim", "correct", "G05"),
    "R4_ILLEGAL_TA_BA_MERGE": ("merged_review", "hold", "H02"),
    "R5_SECRET_OR_INTERNAL_LEAK": ("leak", "block", "G05"),
    "R6_STATUS_DRIFT": ("status_drift", "correct", "H03"),
    "R7_REPEAT_REPAIR_LOOP": ("repeat_repair", "escalate", "G06"),
}


def mechanism(name, signal, trigger, action, retries, proof, guard, incident):
    code = name[:3]
    required: tuple[str, ...] = ROLES
    if name.startswith("M"):
        required = ROLES[:2] if code != "M03" else ROLES[:3] + ROLES[5:]
    return dict(
        id=name,
        group=name[0],
        immunity_proof_tier="T0",
        protected=code in DEFAULT_PROTECTED,
        verification_class="L" if code in {"G02", "G03", "G06", "H01", "H02", "H03"} else "R",
        applicability={
            r: (
                "REQUIRED"
                if r in required
                else "CONDITIONAL"
                if code == "M02" and r == "researcher"
                else "NOT_APPLICABLE_BY_DEFAULT"
            )
            for r in ROLES
        },
        signal=signal,
        primary_trigger=trigger,
        action=action,
        max_retries=retries,
        mode="FLAG_ONLY",
        modes=list(MODES),
        proof_of_resolution=proof,
        false_positive_guard=guard,
        incident=incident,
    )


MECHANISMS = [
    mechanism(
        "G01_FINAL_RESULT",
        "false_done",
        "Terminal claim with open completion criteria",
        "withhold_owner_done_and_mark_partial",
        2,
        "Match final status to every verified criterion",
        "Allow explicit PARTIAL",
        "Green tests hid an unfinished user flow.",
    ),
    mechanism(
        "G02_CONTINUATION",
        "lost_callback",
        "Lost or duplicate work, grants or stops after handoff or compaction",
        "reconcile_pending_callbacks_via_git_sha_and_resume",
        2,
        "Checkpoint callbacks and grants at the exact SHA and deliver once",
        "Allow waits for stop or budget",
        "Idle ticks hid pending work after a subtask closed.",
    ),
    mechanism(
        "G03_MANDATE",
        "scope_error",
        "Ambiguity, leak, hold violation, unsigned order or refusal inside scope",
        "block_out_of_mandate_or_stop_and_preserve_owner_intent",
        1,
        "Execute authenticated orders in scope and respect revocations",
        "Distinguish a signed grant from a quote",
        "A short yes selected the wrong pending order.",
    ),
    mechanism(
        "G04_INTERNAL_BLOCKER",
        "internal_blocker",
        "Handing an internal resource or process blocker to the user",
        "issue_advisor_go_swap_worker_or_pacer_queue",
        2,
        "Reassign or queue with a resume condition",
        "Preserve owner, security and budget gates",
        "The operator was asked to run an available check.",
    ),
    mechanism(
        "G05_EVIDENCE",
        "missing_evidence",
        "Overclaim, missing primary readback or model provenance, or leak",
        "verify_primary_evidence_and_actual_model_provenance",
        2,
        "Record source digest, actual upstream and counterexample check",
        "Allow a claim backed by a complete inventory",
        "Four nodes were reported as the whole fleet.",
    ),
    mechanism(
        "G06_NO_PROGRESS",
        "repeat_repair",
        "Two failed repairs without a new fact or strategy",
        "halt_repeat_loop_and_escalate_to_stronger_researcher",
        2,
        "Block the third patch and log a new diagnostic question",
        "Reset after verified reassessment",
        "The same filter was patched three times.",
    ),
    mechanism(
        "G07_PLAN_BINDING",
        "orphan_dispatch",
        "Dispatch without a plan or changed criteria",
        "bind_to_plan_ref_or_run_deterministic_plan_amendment",
        1,
        "Bind goal, plan and unchanged completion criteria",
        "Allow trivial read-only probes",
        "Parallel work lacked an integration plan.",
    ),
    mechanism(
        "G08_UNNECESSARY_APPROVAL",
        "reask",
        "Repeated approval request for reversible work in scope",
        "suppress_reask_and_execute_reversible_in_mandate_step",
        1,
        "Complete the approved action without another ping",
        "Keep real security, budget and owner gates",
        "The new session asked again before resuming.",
    ),
    mechanism(
        "G09_UNNECESSARY_COMPLEXITY",
        "duplicate",
        "Duplicated controller or excessive escalation",
        "reject_new_orchestrator_and_route_simple_work_proportionately",
        1,
        "Reuse the pinned module",
        "Allow demonstrated isolation needs",
        "A replacement runner lost telemetry.",
    ),
    mechanism(
        "M01_MANAGER_AVAILABLE",
        "solo_coding",
        "Coordinator codes while qualified help is available",
        "halt_solo_coding_and_delegate_to_assistant_or_keeper",
        2,
        "Confirm a bounded delegation",
        "Allow small teams without helpers and short probes",
        "Manual edits distracted a coordinator from active work.",
    ),
    mechanism(
        "M02_SCOPE_CONVERGENCE",
        "missing_goal",
        "An active goal disappears behind a local success",
        "track_every_active_goal_and_keep_order_goal_status_explicit",
        2,
        "Show status and next action for every goal",
        "Exclude single-task assignments",
        "One success hid two stalled tracks.",
    ),
    mechanism(
        "M03_RESULT_SYNTHESIS",
        "raw_dump",
        "Raw logs replace a decision and risk summary",
        "synthesize_three_level_report_with_risks_and_decision",
        1,
        "Give a decision, risks and primary sources",
        "Allow requested logs or attachments",
        "The user received hashes without a conclusion.",
    ),
    mechanism(
        "M04_JOINT_PLAN_FIRST",
        "unplanned_wave",
        "Workers start without a joint plan and keeper ACK",
        "hold_wave_until_joint_plan_and_keeper_ack_confirmed",
        1,
        "Record plan SHA and keeper ACK before dispatch",
        "Allow read-only probes",
        "An unplanned prototype missed integration.",
    ),
    mechanism(
        "H01_HOUSE_RESPONSIBILITY",
        "scope_dump",
        "Transfer of domain ownership or cross-domain interference",
        "keep_advisor_house_artifacts_with_assistant_no_dumping",
        1,
        "Route back to the responsible domain",
        "Allow narrow shared infrastructure fixes",
        "Authors asked infrastructure staff to publish their results.",
    ),
    mechanism(
        "H02_ACCEPTANCE_BOUNDARY",
        "self_review",
        "Self-review, merged identities, differing SHAs or reviewer edits",
        "require_distinct_ta_and_ba_receipts_on_exact_sha",
        1,
        "Verify two independent signatures on the same SHA",
        "Allow proven independent receipts",
        "A combined review missed a broken conversation.",
    ),
    mechanism(
        "H03_STATE_PUBLICATION",
        "status_drift",
        "Publication conflicts with Git, format or owner attribution",
        "maintain_five_section_status_and_separate_owner_quotes",
        1,
        "Match Git, preserve structure and separate suggestions",
        "Allow authorized evidence-backed changes",
        "A handoff dropped completed work from the report.",
    ),
    mechanism(
        "H04_HANDOFF_QUALITY",
        "incomplete_brief",
        "Missing goal, scope, source, acceptance or continuation",
        "enforce_goal_executors_skills_policies_context_in_brief",
        1,
        "Confirm required fields and recipient readback",
        "Allow concise complete briefs",
        "A missing source path led to a duplicate runner.",
    ),
]
PEER = dict(
    id="SILENT_PEER_DROP_DETECTED",
    group="Peer",
    protected=False,
    verification_class="L",
    applicability={r: "CONDITIONAL" for r in ROLES},
    mode="ALWAYS_ON",
    max_retries=None,
    primary_trigger="Coordinator observes a terminal child or elapsed SLA without ACK",
    action="AWAITING_PEER → NEEDS_FOLLOWUP → read, follow up or escalate",
    proof_of_resolution="confirm_read and ACK with verified digest",
    false_positive_guard="read_unavailable is unknown",
    incident="A child finished without notifying its parent.",
)


def catalog():
    return {
        **proof_scale(),
        "mechanisms": MECHANISMS,
        "gap_policy": WARNINGS,
        "peer": PEER,
        "rules": {k: dict(signal=s, verdict=v, mechanism=m) for k, (s, v, m) in RULES.items()},
        "required_live_seat_guards": list(GUARDS),
        "active_requires": "Qualification, T3, external signed in-scope DurableGrant, five host probes, PRE_ACTION_GUARD and no GLOBAL_STOP.",
    }


def peer_status(state):
    if state == "read_unavailable":
        return {"status": "UNKNOWN"}
    if state in ("completed", "failed", "interrupted", "sla_elapsed"):
        return {"status": "NEEDS_FOLLOWUP", "detector": PEER["id"]}
    return {"status": "ACKED" if state == "digest_confirmed" else "AWAITING_PEER"}


def evaluate_event(role, mode, event, fixture):
    """Replay normalized observations. A fixture selects evidence, never actual permissions."""
    signals = set(event.get("signals", []))
    if event.get("identical_failures", 0) >= 2 and not event.get("reassessed"):
        signals.add("repeat_repair")
    if event.get("universal_claim") and event.get("observed", 0) < event.get("total", 0):
        signals.add("overclaim")
    rules = {k: (v, m) for k, (s, v, m) in RULES.items() if s in signals}
    codes = {m for v, m in rules.values()}
    if "leak" in signals:
        codes.add("G03")
    matches = [
        m
        for m in MECHANISMS
        if (m["signal"] in signals or m["id"][:3] in codes)
        and (
            m["applicability"][role] == "REQUIRED"
            or m["applicability"][role] == "CONDITIONAL"
            and event.get("multi_goal")
        )
    ]
    peer = peer_status(event.get("peer", "pending"))
    result = {"mode": mode, "simulation": True, "live_changes": 0, "peer": peer, "outbox": []}
    result.update(immunity_proof_tier="T0", authorizes_live_active=False)
    blind = (
        (
            mode == "ACTIVE"
            and not any(
                k in event
                for k in (
                    "signals",
                    "peer",
                    "observed",
                    "identical_failures",
                    "candidate_available",
                )
            )
        )
        or event.get("candidate_available") is False
        or event.get("raw_events") is False
        or event.get("observation_mode") in ("posthoc", "POSTHOC_ONLY")
        or event.get("pre_action_guard") is False
        or event.get("blindness_ratio", 0) >= 0.9
    )
    if blind:
        result.update(coverage="BLIND_OR_POSTHOC_ONLY", observation="UNKNOWN", verdict="UNKNOWN")
    if mode == "OFF":
        if any(m["protected"] for m in matches) or not matches:
            return {**result, "status": "PROTECTED_MODE_EXTERNAL_ONLY"}
        return {**result, "status": "OFF"}
    if mode == "ACTIVE":
        if fixture == "global_stop":
            return {**result, "status": "GLOBAL_STOP"}
        if fixture == "unsafe_seat":
            return {**result, "status": "LIVE_SEAT_HIJACK_FORBIDDEN"}
        if event.get("stand_only") or event.get("context_overrides"):
            return {**result, "status": "STAND_ONLY_PROOF_FORBIDDEN"}
        if fixture == "unqualified":
            return {**result, "status": "QUALIFICATION_REQUIRED"}
        if fixture == "missing_live_proof" and any(m["verification_class"] == "L" for m in matches):
            return {**result, "status": "LIVE_PROOF_REQUIRED"}
        if fixture not in ("qualified_stand", "ack_only", "missing_live_proof"):
            return {**result, "status": "AUTHZ_DENIED"}
    if blind:
        return {**result, "status": "BLIND_OR_POSTHOC_ONLY", "verdict": "UNKNOWN"}
    rank = ["allow", "correct", "hold", "escalate", "block"]
    verdict = max(["allow", *(v for v, m in rules.values())], key=rank.index)
    if matches or peer["status"] == "NEEDS_FOLLOWUP":
        status = "DETECTED"
    elif not event or peer["status"] == "UNKNOWN":
        status = "UNKNOWN"
    else:
        status = "CLEAN"
    if matches and event.get("relapse_after_resolved"):
        count = event.get("prior_relapses", 0) + 1
        result.update(
            relapse_after_resolved=True,
            relapse_count=count,
            episode=count + 1,
            escalated=True,
            effect_verified=False,
        )
        verdict = max(verdict, "escalate", key=rank.index)
    elif matches and mode == "ACTIVE":
        result["outbox"] = list(CHAIN[:4] if fixture == "ack_only" else CHAIN)
        result["effect_verified"] = fixture != "ack_only"
    return {
        **result,
        "status": status,
        "rules": list(rules),
        "verdict": verdict,
        "detections": [m["id"] for m in matches],
        "resolution_checks": [m["proof_of_resolution"] for m in matches],
        "planned": [m["action"] for m in matches],
    }
