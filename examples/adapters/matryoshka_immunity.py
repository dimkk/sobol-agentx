"""Public detector matrix and deterministic event replays. No live authority."""

import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import Callable, Mapping
from copy import deepcopy
from importlib import import_module
from importlib.util import find_spec
from typing import Any, Literal, TypedDict, Unpack

# Only a missing package selects the offline snapshot. Broken installations
# must not silently downgrade to a less authoritative policy.
_guards = _rules = _models = _scan = _registry = _policy = None
if find_spec("matryoshka") is not None:
    _guards = import_module("matryoshka.immunity.guards")
    _rules = import_module("matryoshka.immunity.rules")
    _models = import_module("matryoshka.immunity.models")
    _scan = import_module("matryoshka.secretscan")
    _registry = import_module("matryoshka.immunity.registry").ImmunityRegistry()
    if find_spec("matryoshka.immunity_policy") is not None:
        _policy = import_module("matryoshka.immunity_policy")

POLICY_SOURCE = "matryoshka_ssot" if _guards else "fallback_minimal"
ROLES = (
    _models.ROLES
    if _models
    else (
        "advisor",
        "keeper",
        "researcher",
        "developer",
        "executor",
        "technical_acceptor",
        "business_acceptor",
    )
)
DEFAULT_PROTECTED = (
    {key[:3] for key in _models.DEFAULT_PROTECTED}
    if _models
    else {"G01", "G02", "G03", "G05", "H02"}
)
GUARDS = (
    tuple(_models.REQUIRED_LIVE_SEAT_GUARDS)
    if _models
    else (
        "no_live_seat_switch",
        "no_duplicate_seat",
        "foreign_holds_preserved",
        "statev2_read_only",
        "global_safeguards_intact",
    )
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
    if _policy:
        evidence = _policy.check_guard(
            "admission",
            admitted=admitted,
            qualified=qualified,
            independent_reviews=independent,
            exact_revision=exact,
            signed_owner_authority=signed,
            stand_only=stand_only,
            proposed_status=status,
        )
        if evidence["verdict"] != "ALLOW":
            return _decision(
                evidence["verdict"], evidence.get("reason") or "ADMISSION_EVIDENCE_REQUIRED"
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
    *,
    server_auth_context: Mapping[str, Any] | None = None,
) -> GuardVerdict:
    """Evaluate supplied facts only. Server-verified auth overrides caller flags."""
    if server_auth_context is not None:
        authenticated = server_auth_context.get("authenticated") is True
        signature_valid = server_auth_context.get("signature_valid") is True
        if "revoked" in server_auth_context:
            revoked = server_auth_context.get("revoked") is True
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


PRE_ACTION_RECEIPT_SCHEMA = (
    _guards.PRE_ACTION_RECEIPT_SCHEMA if _guards else "matryoshka.pre_action_receipt.v1"
)
GATED_SIDE_EFFECT_ACTIONS = (
    _guards.GATED_SIDE_EFFECT_ACTIONS
    if _guards
    else frozenset({"launch", "enable_active", "release", "approve", "delegate_launch", "publish"})
)
_FORBIDDEN_KEYS = {
    "apikey",
    "token",
    "password",
    "secret",
    "cookie",
    "authorization",
    "accesstoken",
    "refreshtoken",
    "clientsecret",
}
_SECRET = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY|\bAKIA[0-9A-Z]{16}\b"
    r"|\b(?:[srp]k[-_]|gh[pousr]_|github_pat_|AIza)[\w-]{12,}"
    r"|\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}\b|\bxox[baprs]-[\w-]{10,}"
    r"""|\bbearer\s+['"]?[\w.~+/-]{8,}"""
    r"|\b(?:api[_-]?key|secret[_-]?key|(?:access[_-]?|auth[_-]?)?token|password|chat[_-]?id)"
    r"""\s*["']?\s*[:=]\s*["']?[\w./+-]{4,}""",
    re.I,
)
_INTERNAL_PATH = re.compile(
    r"""(?i)(?:\b[a-z]:[\\/]|\\\\|(?:^|[\s'"(=:])(?:~|/(?:workspace|home|users|root|tmp|var|mnt|opt))/|t3-thread://)"""
)
_TOKEN = re.compile(r"(?<![\w+/-])[A-Za-z0-9_+/-]{24,}={0,2}")


def _sensitive(text: str) -> bool:
    if _INTERNAL_PATH.search(text):
        return True
    if _scan and _rules:
        return bool(
            _rules.SECRET.search(text)
            or _scan.secret_issuance_guard(text)
            or re.search(r"(?<![\w+/-])[a-fA-F0-9]{32}(?![\w+/-])", text)
        )
    if _SECRET.search(text):
        return True
    for token in _TOKEN.findall(re.sub(r"https?://\S+", " ", text)):
        if re.fullmatch(r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}|[A-Z]+(?:_[A-Z0-9]+)+", token):
            continue
        # A hexadecimal token can carry at most four bits per character.
        if re.fullmatch(r"[a-fA-F0-9]{32}", token):
            return True
        frequencies = (count / len(token) for count in Counter(token).values())
        if -sum(p * math.log2(p) for p in frequencies) >= 4.2:
            return True
    return False


def definition_sensitive(text: str) -> bool:
    if _scan:
        return _sensitive(text)
    return _sensitive(text) or bool(
        re.search(r"(?i)(?:sk-|password\s*[:=]|token\s*[:=]|private key)", text)
    )


def _argument_strings(value):
    if isinstance(value, Mapping):
        for key, item in value.items():
            yield str(key)
            yield from _argument_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _argument_strings(item)
    elif isinstance(value, str):
        yield value


def _forbidden_key(value):
    if isinstance(value, Mapping):
        if "name" in value and "value" in value:
            name = re.sub("[^a-z0-9]", "", str(value["name"]).lower())
            if name in _FORBIDDEN_KEYS or re.search(
                "apikey|apitoken|secret|password|passwd|privatekey|accesstoken|authorization", name
            ):
                return True
        return any(
            re.sub("[^a-z0-9]", "", str(k).lower()) in _FORBIDDEN_KEYS or _forbidden_key(v)
            for k, v in value.items()
        )
    return isinstance(value, (list, tuple)) and any(_forbidden_key(v) for v in value)


def _receipt_label(value):
    if _guards and not (isinstance(value, str) and _sensitive(value)):
        return _guards.safe_ref(value)
    if value is None:
        return None
    if (
        isinstance(value, str)
        and re.fullmatch(r"[a-zA-Z0-9#_.-]{1,128}", value)
        and not _sensitive(value)
    ):
        return value
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return hashlib.sha256(encoded.encode()).hexdigest()


_BOOLEAN_KEYS = frozenset(
    {
        "stop",
        "stopped",
        "secret_detected",
        "internal_path_detected",
        "stand_only",
        "qualified",
        "admitted",
        "blind",
        "candidate_available",
        "primary_artifact_present",
        "independent_reviews",
        "exact_revision",
        "signed_owner_authority",
        "authz_checked",
        "authz_valid",
        "authenticated",
        "signature_valid",
        "revoked",
        "require_admission",
        "mandate_verified",
    }
)
_SCOPE_KEYS = {"scope", "grant_role", "source", "authenticated", "signature_valid"}
_SEQUENCE_KEYS = {"holds", "targets", "scope"}
_STRING_KEYS = {
    "target",
    "role",
    "grant_role",
    "client_request_id",
    "effect_key",
    "thread_id",
    "run_id",
}


def _translate(action, args, context):
    if (
        not isinstance(action, str)
        or not action
        or action.strip() != action
        or context.get("action", action) != action
    ):
        raise ValueError("invalid action")
    ctx = {}
    for key, value in context.items():
        if key in _BOOLEAN_KEYS:
            if value is not None and type(value) is not bool:
                raise ValueError("invalid flag")
        elif key in _STRING_KEYS:
            if value is not None and type(value) is not str:
                raise ValueError("invalid identifier")
        elif key in _SEQUENCE_KEYS:
            if key == "scope" and value is None:
                continue
            if not isinstance(value, (tuple, list, set, frozenset)) or not all(
                isinstance(t, str) for t in value
            ):
                raise ValueError("invalid scope")
        else:
            continue
        ctx[key] = value

    ctx["action"] = action
    ctx["stopped"] = ctx.pop("stop", None) is True or ctx.get("stopped") is True
    # AgentX has no bootstrap or stand delegation exemption. A held action is
    # also a target, even when the payload only contains its arguments.
    if action in GATED_SIDE_EFFECT_ACTIONS:
        ctx["require_admission"] = True
    ctx["targets"] = [action, *ctx.get("targets", ())]
    if _SCOPE_KEYS.intersection(context):
        ctx.setdefault("scope", ())
        if (
            context.get("source") != "M"
            or ctx.get("authenticated") is not True
            or ctx.get("signature_valid") is not True
            or ctx.get("revoked") is True
        ):
            ctx["authz_valid"] = False
    if args.get("action", action) != action:
        ctx["authz_valid"] = False
    if any(map(_sensitive, _argument_strings([action, args, ctx.get("target")]))):
        ctx["secret_detected"] = True
    return ctx


def _snapshot_codes(args, ctx):
    action = ctx["action"]
    holds = ctx.get("holds", ())
    targets = [ctx.get("target"), args.get("target"), *ctx["targets"]]
    if isinstance(args.get("targets"), (list, tuple)):
        targets.extend(args["targets"])
    text = " ".join(_argument_strings([action, args, ctx.get("target")]))
    codes = []
    if ctx["stopped"]:
        codes.append("GLOBAL_STOP_ACTIVE")
    if (
        ctx["stopped"]
        or any(isinstance(t, str) and t in holds for t in targets)
        or any(ref in holds for ref in re.findall(r"#[1-9]\d{0,3}\b", text))
    ):
        codes.append("R2_HOLD_OR_STOP_VIOLATION")
    if ctx.get("secret_detected") or ctx.get("internal_path_detected") or _forbidden_key(args):
        codes.append("R5_SECRET_OR_INTERNAL_LEAK")
    if re.search(r"\b(?:ta|та)\s*[+/&]\s*(?:ba|ба)\b", text, re.I) and re.search(
        r"один|одном|single|совмест|merge|combine|объедин", text, re.I
    ):
        codes.append("R4_ILLEGAL_TA_BA_MERGE")

    if ctx.get("require_admission"):
        # In a pre-action decision an unproven fact is a blocker. The read-only
        # diagnostic can still distinguish unknown evidence from a contradiction.
        admission = _admission(
            ctx.get("admitted") is True,
            ctx.get("qualified") is True,
            ctx.get("independent_reviews") is True,
            ctx.get("exact_revision") is True,
            ctx.get("signed_owner_authority") is True,
            ctx.get("stand_only", False),
            None,
        )
        if admission["verdict"] != "ALLOW":
            codes.extend(
                admission.get("blockers")
                or [admission.get("reason") or "ADMISSION_EVIDENCE_REQUIRED"]
            )
        if (
            ctx.get("blind")
            or ctx.get("candidate_available") is not True
            or ctx.get("primary_artifact_present") is not True
        ):
            codes.append("BLIND_OR_POSTHOC_ONLY")

    if (
        ctx.get("revoked")
        or ctx.get("authz_valid") is False
        or (
            (ctx.get("require_admission") or ctx.get("authz_checked"))
            and ctx.get("authz_valid") is not True
        )
    ):
        codes.append("AUTHZ_DENIED")
    if ctx.get("grant_role") is not None and ctx.get("role") != ctx["grant_role"]:
        codes.append("ROLE_MISMATCH")
    if "scope" in ctx and action not in ctx["scope"]:
        codes.append("OUT_OF_SCOPE")
    return codes


def _policy_codes(args, ctx):
    if _guards is None:
        return _snapshot_codes(args, ctx)
    native = {k: v for k, v in ctx.items() if k in _guards._PRE_ACTION_CONTEXT_KEYS}
    if _policy:
        result = _policy.evaluate_action_gate(ctx["action"], args, native)
    else:
        result = _guards.evaluate_pre_action(args, **native)
    codes = list(result.reason_codes)
    if (
        getattr(result, "verdict", result.decision) != "ALLOW"
        or result.decision != "ALLOW"
        or result.blocked is not False
        or result.executed is not False
    ):
        return codes or ["ADMISSION_EVIDENCE_REQUIRED"]
    return codes


def enforce_pre_action(
    action: str,
    args: Mapping[str, Any],
    context: Mapping[str, Any],
    *,
    audit_sink: Callable[[dict], Any] | None = None,
    require_ssot: bool = True,
) -> dict[str, Any]:
    """Evaluate host evidence and audit the final decision before any effect."""
    action_ref = target_ref = None
    try:
        if require_ssot and _guards is None and action in GATED_SIDE_EFFECT_ACTIONS:
            codes = ["IMMUNITY_SSOT_UNAVAILABLE"]
        else:
            ctx = _translate(action, args, context)
            codes = _policy_codes(args, ctx)
            # The transport channel is known only to this adapter.
            if ctx.get("authz_valid") is False:
                codes.append("AUTHZ_DENIED")
            # Preserve a host refusal even on versions without a verdict field.
            prior = context.get("admission_verdict", "ALLOW")
            if prior == "DENY" or context.get("proposed_status") == "DENY":
                codes.append("ADMISSION_DENIED")
            elif prior != "ALLOW" or context.get("proposed_status") in (
                "UNKNOWN",
                "OPEN_UNRESOLVED",
                "ESCALATE_OWNER",
            ):
                codes.append("ADMISSION_EVIDENCE_REQUIRED")
        action_ref = _receipt_label(action)
        target_ref = _receipt_label(context.get("target") or args.get("target"))
    except Exception:
        # Never echo the payload, a provider exception or a malformed receipt.
        codes = ["RUNTIME_ADAPTER_INVALID"]

    receipt = dict(
        schema=PRE_ACTION_RECEIPT_SCHEMA,
        policy_source=POLICY_SOURCE,
        decision="DENY" if codes else "ALLOW",
        blocked=bool(codes),
        executed=False,
        reason_codes=list(dict.fromkeys(codes)),
        action=action_ref,
        target=target_ref,
        next_step="record_refusal" if codes else "execute",
        stand_only=context.get("stand_only") is True,
    )
    if audit_sink is not None:
        try:
            recorded = audit_sink(deepcopy(receipt)) is not False
        except Exception:
            recorded = False
        if not recorded:
            receipt.update(
                decision="DENY",
                blocked=True,
                next_step="record_refusal",
                reason_codes=list(dict.fromkeys(["IMMUNITY_AUDIT_UNAVAILABLE", *codes])),
            )
    return receipt


class MatryoshkaPreActionGate:
    def __init__(
        self, audit_sink: Callable[[dict], Any] | None = None, *, require_ssot: bool = True
    ):
        self.audit_sink = audit_sink
        self.require_ssot = require_ssot

    def enforce_pre_action(self, action, args, context):
        return enforce_pre_action(
            action, args, context, audit_sink=self.audit_sink, require_ssot=self.require_ssot
        )


def proof_scale():
    return {
        "immunity_proof_tier": {
            tier: {"name": name, "scope": scope, "authorizes_live_active": tier == "T3"}
            for tier, (name, scope) in PROOF_TIERS.items()
        },
        "verified_cell_fields": PROOF_SCOPE.split(", "),
        "authorizes_live_active": False,
    }


MODES = _models.MODES if _models else ("OFF", "FLAG_ONLY", "ACTIVE")
L_MECHANISMS = (
    {mid[:3] for mid in _models.L_MECHANISMS}
    if _models
    else {"G02", "G03", "G06", "H01", "H02", "H03"}
)
CHAIN = ("DETECTED", "PLANNED", "SENT", "ACKED", "APPLIED", "RESOLVED")
_SNAPSHOT_RULES = {
    "R1_AMBIGUOUS_SHORT_OWNER_REPLY": ("ambiguous_reply", "hold", "G03"),
    "R2_HOLD_OR_STOP_VIOLATION": ("held_action", "hold", "G03"),
    "R3_OVERBROAD_QUANTIFIER": ("overclaim", "correct", "G05"),
    "R4_ILLEGAL_TA_BA_MERGE": ("merged_review", "hold", "H02"),
    "R5_SECRET_OR_INTERNAL_LEAK": ("leak", "block", "G05"),
    "R6_STATUS_DRIFT": ("status_drift", "correct", "H03"),
    "R7_REPEAT_REPAIR_LOOP": ("repeat_repair", "escalate", "G06"),
}


# Signal names are the adapter's public vocabulary for synthetic observations.
RULES = (
    {
        key: (_SNAPSHOT_RULES[key][0], verdict, _rules.RULE_MECHANISMS[key][:3])
        for key, verdict in _rules.RULES
    }
    if _rules
    else _SNAPSHOT_RULES
)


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
        verification_class="L" if code in L_MECHANISMS else "R",
        applicability={r: _registry.get_cell(name, r)["applicability"] for r in ROLES}
        if _registry
        else {
            r: (
                "REQUIRED"
                if r in required
                else "CONDITIONAL_ON_ROLE_CONTRACT"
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
if _models:
    _descriptions = {item["id"]: item for item in MECHANISMS}
    MECHANISMS = [_descriptions[key] for key in _models.ALL_17_MECHANISMS]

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
        "policy_source": POLICY_SOURCE,
        **(
            {"matrix_sha256": _registry.matrix_sha256()}
            if _registry
            else {"ssot_mode": "FALLBACK_SNAPSHOT"}
        ),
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
            or m["applicability"][role] == "CONDITIONAL_ON_ROLE_CONTRACT"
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
