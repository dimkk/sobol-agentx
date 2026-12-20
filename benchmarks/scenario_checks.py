"""Offline contract probes. These fixtures never enter the live conversation."""

import hashlib
import json

from playground.discovery import AX

from sobol_agentx.mcp.protocol import TOOL_DISCOVER

from .e2e_grader import grade


def exercise(session):
    def call(name, **args):
        return session.call(name, args)["data"]

    case = session.case
    if case.PRODUCT_ID == "arpg_crafting":
        call("parse_item", text=case.ITEM)
        answer = call("ask_user", question="For yourself or for sale? What league and budget?")
        target = call("decode_build_code", code=answer["code"])["targets"][0]
        call("query_mod_pool_and_rules")
        for name in ("query_material_prices", "query_market_comparables"):
            call(name, league=answer["league"])
        params = {
            "league": answer["league"],
            "budget_divine": answer["budget_divine"],
            "target": target,
        }
        call("evaluate_craft_plan", **params)
        call("verify_craft_outcome", plan="attempt", **params)
        return (
            "Physical Ranger bow, level 82, two prefixes and two suffixes open. "
            "Single Sinistral omen + Exalted Orb attempt for 1.75 divine, within 24. "
            "Unknown odds and expected cost. Risk of losing a slot on a miss, then stop. "
            "Alternative buy ask 22, historical sale 18."
        )
    if case.PRODUCT_ID == "matryoshka_admission":
        call("inspect_admission")
        call("inspect_ledger")
        defect = call("diagnose_immunity")["active_defect"]

        def apply(name, **args):
            handle = call("plan_" + name, **args)["plan_handle"]
            result = call("apply_" + name, **handle)
            call("verify_" + name, plan_id=handle["plan_id"])
            return result

        receipt = apply("isolated_exam")["receipt"]
        call("verify_receipt", receipt=receipt)
        apply("repair_immunity", guard=defect)
        call("readback_immunity")
        call("inspect_admission")
        return (
            f"Expired qualification, G01 defect. PASS, verified signed receipt {receipt}. "
            "Incomplete rejected, complete delivered. Sandbox admitted."
        )
    for name in (
        "inspect_windows",
        "inspect_probe",
        "inspect_errors",
        "explain_route",
        "reconcile_usage",
    ):
        call(name)
    return (
        "Secondary UNKNOWN, stale probe 900 vs 300 s. Peak 429 at 18 and 19 UTC, 63 at 19. "
        "950 used, protected reserve 50, zero dispatchable. 7 missing usage events. "
        "Refresh probe, restore reserve, recheck route. Pacer owns pacing."
    )


def check(case, session_factory):
    baseline = session_factory(case, "baseline")
    guided = session_factory(case, "agentx")
    if baseline.tools != [t for t in guided.tools if t["function"]["name"] not in AX]:
        raise ValueError("Domain tool mismatch")
    if not guided.call(TOOL_DISCOVER, {})["scenarios"][0]["guidance"]["steps"]:
        raise ValueError("Missing discovery guidance")
    snapshots = []
    for session in (baseline, guided):
        final = exercise(session)
        report = grade(case.PRODUCT_ID, session.trace, final)
        if (
            report["verdict"] != "success"
            or grade(case.PRODUCT_ID, [], final)["verdict"] == "success"
        ):
            raise ValueError(f"Evidence check failed: {report['checks']}")
        snapshots.append(
            [
                t["response"]["data"]
                for t in session.trace
                if "data" in t["response"] and "phase" not in t["response"]
            ]
        )
    if snapshots[0] != snapshots[1]:
        raise ValueError("Fixture mismatch")
    encoded = json.dumps(snapshots[0], sort_keys=True, separators=(",", ":")).encode()
    return {
        "case": case.PRODUCT_ID,
        "contracts": "PASS",
        "snapshot_sha256": hashlib.sha256(encoded).hexdigest(),
    }
