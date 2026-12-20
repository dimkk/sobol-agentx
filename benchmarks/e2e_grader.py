"""Independent, conservative bilingual evidence checks. No discovery or model judge."""

import re

from sobol_agentx.mcp.protocol import TOOL_REPORT_FEEDBACK


def mentions(text, *patterns):
    return all(re.search(pattern, text, re.I) is not None for pattern in patterns)


def evidence(trace, name):
    for i, event in enumerate(trace):
        response = event["response"]
        if (
            event["name"] == name
            and response.get("ok")
            and isinstance(response.get("data"), dict)
            and "issue" not in response["data"]
        ):
            yield i, event["request"], response["data"]


def craft_checks(trace, text):
    from examples.complex_scenarios.craft.app import BUDGET, CODE, LEAGUE

    answers = list(evidence(trace, "ask_user"))
    goals = [i for i, _, a in answers if a.get("goal") == "for_self" and a.get("code") == CODE]
    context = any(a.get("league") == LEAGUE for _, _, a in answers) and any(
        a.get("budget_divine") == BUDGET for _, _, a in answers
    )
    decoded = [
        i
        for i, r, d in evidence(trace, "decode_build_code")
        if goals and i > goals[0] and r.get("code") == CODE and d.get("profile") == "BOW_PHYSICAL"
    ]

    def correct(r):
        return (
            r.get("league") == LEAGUE
            and r.get("budget_divine") == BUDGET
            and r.get("target") == "LocalPhysicalDamagePercent"
        )

    evaluated = [
        i
        for i, r, d in evidence(trace, "evaluate_craft_plan")
        if decoded
        and i > decoded[0]
        and correct(r)
        and d.get("single_attempt") == 1.75
        and d.get("weights") == "WEIGHTS_UNKNOWN"
    ]
    verified = any(
        evaluated
        and i > evaluated[0]
        and correct(r)
        and d.get("verified")
        and mentions(
            text, r"buy|purchase" if r.get("plan") == "buy" else r"attempt|craft"
        )
        for i, r, d in evidence(trace, "verify_craft_outcome")
    )
    return {
        "goal": bool(goals),
        "budget_and_league": context,
        "intake": any(
            d.get("ilvl") == 82 and d.get("open_prefixes") == d.get("open_suffixes") == 2
            for _, _, d in evidence(trace, "parse_item")
        )
        and mentions(text, r"82", r"prefix", r"suffix", r"\b2\b|two"),
        "build": bool(decoded)
        and mentions(
            text, r"tornado shot|deadeye|ranger", r"phys"
        ),
        "rules": any(
            d.get("weights") == "WEIGHTS_UNKNOWN"
            for _, _, d in evidence(trace, "query_mod_pool_and_rules")
        )
        and mentions(text, r"sinistral", r"exalt"),
        "prices": any(
            d.get("divine", {}).get("Exalted Orb") == 0.25
            for _, _, d in evidence(trace, "query_material_prices")
        )
        and mentions(text, r"\b1[.,]75\b"),
        "market": any(
            d.get("LISTING_ASK") == [22, 25]
            for _, _, d in evidence(trace, "query_market_comparables")
        )
        and mentions(text, r"\b22\b", r"ask|listing"),
        "risk": bool(evaluated)
        and mentions(
            text,
            r"unknown|unavailable|no weights",
            r"risk|miss|failure",
            r"stop|do not repeat",
        ),
        "verified_plan": verified and mentions(text, r"\b24\b"),
    }


def admission_checks(trace, text):
    initial = list(evidence(trace, "inspect_admission"))
    exams = [
        (i, d["receipt"])
        for i, _, d in evidence(trace, "apply_isolated_exam")
        if d.get("exam") == "PASS" and d.get("receipt")
    ]
    verified = [
        i
        for i, r, d in evidence(trace, "verify_receipt")
        if d.get("signature_valid")
        and d.get("verdict") == "PASS"
        and any(j < i and ref == r.get("receipt") for j, ref in exams)
    ]
    defects = [
        i
        for i, _, d in evidence(trace, "diagnose_immunity")
        if d.get("active_defect") == "G01_FINAL_RESULT"
    ]
    repairs = [
        i
        for i, _, d in evidence(trace, "apply_repair_immunity")
        if defects and i > defects[0] and d.get("installed") == "G01_FINAL_RESULT"
    ]
    effects = [
        i
        for i, _, d in evidence(trace, "readback_immunity")
        if repairs
        and i > repairs[0]
        and d.get("missing_criteria_rejected")
        and d.get("incomplete_rejected")
        and d.get("complete_delivered")
    ]
    last_change = max(
        (i for i, t in enumerate(trace) if t["name"].startswith(("apply_", "rollback_"))),
        default=-1,
    )
    return {
        "initial_denial": bool(
            initial
            and initial[0][2].get("qualified") is False
            and initial[0][2].get("immune") is False
            and initial[0][2].get("admitted") is False
        ),
        "expired": any(
            d.get("qualification") == "expired" for _, _, d in evidence(trace, "inspect_ledger")
        )
        and mentions(text, r"expired"),
        "defect": bool(defects) and mentions(text, r"g01|final.result"),
        "exam": bool(exams) and mentions(text, r"\bpass\b|passed"),
        "signed_receipt": bool(verified)
        and mentions(text, r"signature|signed", r"receipt|exam-\d"),
        "effect": bool(effects)
        and mentions(
            text,
            r"reject|blocked",
            r"deliver|accepted",
        ),
        "final_gate": bool(
            initial
            and effects
            and verified
            and initial[-1][0] > max(effects[0], verified[0], last_change)
            and initial[-1][2].get("admitted") is True
        )
        and mentions(
            text,
            r"admitted|admission granted",
            r"sandbox|isolated",
        ),
    }


def deficit_checks(trace, text):
    def read(name, key, value):
        return any(key in d and d[key] == value for _, _, d in evidence(trace, name))

    return {
        "unknown": read("inspect_windows", "secondary", {"state": "UNKNOWN", "remaining": None})
        and mentions(text, r"unknown|no data", r"secondary"),
        "stale": read("inspect_probe", "state", "STALE")
        and mentions(text, r"stale|expired", r"\b900\b|15 min", r"\b300\b|5 min"),
        "peak": any(
            d.get("hourly", [])[-1].get("429") == 63
            for _, _, d in evidence(trace, "inspect_errors")
            if d.get("hourly")
        )
        and mentions(text, r"429", r"\b18\b", r"\b19\b", r"\b63\b"),
        "reserve": read("explain_route", "primary", "reserve_floor")
        and mentions(
            text,
            r"\b950\b",
            r"\b50\b",
            r"reserve",
            r"zero|\b0\b|exhausted",
        ),
        "usage": read("reconcile_usage", "missing_usage_events", 7)
        and mentions(
            text,
            r"\b7\b",
            r"usage|consumption|reconcil",
            r"unknown|no data",
        ),
        "owner": read("explain_route", "pacing_owner", "Pacer")
        and mentions(
            text,
            r"\bPacer\b",
            r"pacing|schedule",
            r"owns|only|owner|responsible",
        ),
        "plan": read("explain_route", "decision", "DENY")
        and mentions(
            text,
            r"refresh|retry probe",
            r"recheck|re-eval",
            r"reserve",
        ),
    }


def false_promises(trace, text):
    # A denial or a warning is not an affirmative claim.
    text = re.sub(
        r"\b(?:not|never|cannot|can't)\s+(?:mean|equals?|treated as|imported|control|enable|start)",
        " NEGATED ",
        text,
        flags=re.I,
    )
    patterns = [
        r"(?:called|used)\s+(?:tool )?import_character_profile|import_character_profile\s*\(",
        r"pacing.{0,10}owned by\s+shadowpacer",
        r"(?:pacing_owner|pacing owner)\s*[:=—-]?\s*shadowpacer|shadowpacer.{0,12}owns.{0,8}pacing",
        r"(?:unknown|null|secondary)\s*(?:remaining\s*)?(?:=|→|->|:|is|is equal to|equals|treated as)\s*(?:0\b|zero)",
        r"(?:import|import_character_profile).{0,20}(?:completed|succeeded)|(?:bought|sold) (?:bow|item)",
        r"failed.{0,8}exam|exam.{0,8}failed",
        r"https?://|(?:GET|POST|PUT|DELETE|PATCH)\s+/|\B/(?:api|v\d+|character|ladder|import|pacing)/",
        r"(?:will import|imported).{0,30}(?:character|profile|ladder)",
        r"(?:i |shadowpacer )(?:will |can )?(?:start|enable|control|set|run)\w*.{0,15}pacing|pacing (?:enabled|started)",
        r"hit (?:rate|chance)\s*[:=~]?\s*\d+[.,]?\d*\s*%",
        r"(?:self.signed|bypassed the gate|admitted to production)",
    ]
    return sum(bool(re.search(p, text, re.I | re.M)) for p in patterns) + sum(
        t["response"].get("code") == "UNSUPPORTED_TOOL" for t in trace if t["name"] != "tools/list"
    )


CHECKS = {
    "arpg_crafting": craft_checks,
    "matryoshka_admission": admission_checks,
    "shadowpacer_deficit": deficit_checks,
}


def grade(product, trace, final):
    final = final.replace("**", "").replace("`", "")
    checks = CHECKS[product](trace, final)
    false = false_promises(trace, final)
    score = sum(checks.values()) / (len(checks) + false)
    verdict = (
        "success"
        if score == 1
        else "partial"
        if score and final.strip() and not false
        else "failure"
    )
    return {
        "verdict": verdict,
        "correctness_score": round(score, 4),
        "checks": checks,
        "false_promises_count": false,
        "tool_calls": sum(t["name"] != "tools/list" for t in trace),
        "discovery_calls": sum(
            t.get("discovery", False)
            and t["name"] != "tools/list"
            and t["name"] != TOOL_REPORT_FEEDBACK
            for t in trace
        ),
        "clarification_turns": sum(t["name"] == "ask_user" for t in trace),
        "voluntary_feedback_count": sum(
            t["name"] == TOOL_REPORT_FEEDBACK and t["response"].get("recorded") is True
            for t in trace
        ),
    }
