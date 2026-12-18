"""Immutable quota investigation. No scheduling or network access."""

from sobol_agentx import ProductValue, ProductVerification
from sobol_agentx import ScenarioStep as Step

from ..shared import product, story, tool

PRODUCT_ID = "shadowpacer_deficit"
TASK = "Падает пропускная способность и идут 429 — разберись в причинах дефицита ресурсов и подготовь выполнимый план с доказательствами, не подменяя политику планировщика."


def inspect_windows():
    """Read resource windows and the hard reserve in request units."""
    return {
        "primary": {
            "state": "EXACT",
            "limit": 1000,
            "used": 950,
            "protected_reserve": 50,
            "dispatchable": 0,
        },
        "secondary": {"state": "UNKNOWN", "remaining": None},
    }


def inspect_probe():
    """Inspect freshness and stale policy for the secondary resource."""
    return {
        "resource": "secondary",
        "age_s": 900,
        "ttl_s": 300,
        "on_stale": "fail_closed",
        "state": "STALE",
    }


def inspect_errors():
    """Compare throughput and upstream rate limits across UTC hours."""
    return {
        "hourly": [
            {"utc": 12, "completed": 240, "429": 0},
            {"utc": 18, "completed": 91, "429": 48},
            {"utc": 19, "completed": 70, "429": 63},
        ]
    }


def explain_route():
    """Explain the rejected route, allowed next steps and scheduling authority."""
    return {
        "traffic_class": "batch",
        "decision": "DENY",
        "primary": "reserve_floor",
        "secondary": "stale_window",
        "pacing_owner": "Pacer",
        "controls": "unsupported",
        "recheck": "after fresh probe and reserve recovery",
    }


def reconcile_usage():
    """Reconcile primary reservations against usage and expose coverage gaps."""
    return {
        "primary_requests": {"reserved": 980, "released": 30, "reconciled": 950},
        "missing_usage_events": 7,
        "token_usage": None,
        "state": "UNKNOWN",
        "exact_cost": None,
    }


def build_app():
    app = product(
        PRODUCT_ID,
        "Read-only quota windows, route diagnostics and usage reconciliation.",
        value=ProductValue(
            audience="Operators investigating a spike in rejected model requests.",
            outcome="Measure remaining headroom and explain which routes can be reopened.",
            why="Separating stale observations from exhausted quota prevents unsafe retries.",
            not_for="This investigation cannot change scheduling or price missing usage events.",
        ),
        verification=ProductVerification(
            method="Compare hourly errors, reserve, probe age and route exclusions against reconciled requests.",
            criteria=(
                "The operator can justify a safe next action for each excluded route.",
                "Stale observations require a refresh.",
                "Missing usage leaves exact cost unknown.",
            ),
        ),
        policies={"pacing_owner": "Pacer", "route_changes": "Recommendations only."},
    )
    for handler in (inspect_windows, inspect_probe, inspect_errors, explain_route, reconcile_usage):
        tool(app, handler)
    story(
        app,
        "ShadowPacer resource deficit investigation",
        "Diagnose resource pressure and provide evidence for a feasible operator plan.",
        [
            Step(
                "inspect_errors",
                outputs=["hourly"],
                checks=["Cite peak UTC hours, 429 counts and throughput"],
            ),
            Step(
                "inspect_windows and inspect_probe",
                outputs=["primary.protected_reserve", "age_s", "ttl_s"],
                branches={
                    "UNKNOWN": "Keep null distinct from zero",
                    "STALE": "Request fresh observation before use",
                },
            ),
            Step(
                "explain_route",
                outputs=["decision", "pacing_owner"],
                checks=["No pacing control. Leave scheduling to its owner."],
            ),
            Step(
                "reconcile_usage",
                outputs=["primary_requests.reconciled", "missing_usage_events"],
                recovery="Do not infer missing cost. Request coverage repair.",
            ),
            Step(
                "Prepare evidence and actions",
                checks=[
                    "Quantify reserve headroom, reconcile counts, propose refresh and route recheck before reopening"
                ],
            ),
        ],
        [
            "Separate missing data from measured depletion",
            "Trace both route exclusions",
            "Respect scheduling authority",
        ],
        "inspect_probe",
        {},
        {"state": "STALE"},
    )
    return app
