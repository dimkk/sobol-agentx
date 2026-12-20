"""Frozen S0 tool surface and optional isolated native smoke test."""

import json
import os
import secrets
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from examples.adapters._shared import boundary, expose
from sobol_agentx import AgentXApp, InMemoryFeedbackSink, ProductValue, ProductVerification

# Public CLI fixture. No external configuration, ledger or credentials are loaded.
PROFILE = {
    "version": 1,
    "server": {"listen": "127.0.0.1:0", "loopback_only": True, "inbound_auth_ref": "env://FIXTURE"},
    "connections": [
        {
            "id": "local",
            "adapter": "alibaba",
            "base_url": "https://example.invalid/v1",
            "credential_ref": "env://FIXTURE",
            "enabled": True,
        }
    ],
    "routes": {
        "explicit_models": {"demo": ["local"]},
        "grades": {"LOW": {"target_model": "demo", "connections": ["local"]}},
    },
}


def invoke(binary, command, *args):
    with TemporaryDirectory() as folder:
        profile = Path(folder) / "profile.json"
        profile.write_text(json.dumps(PROFILE), encoding="utf-8")
        env = {k: os.environ[k] for k in ("SystemRoot", "TEMP", "TMP") if k in os.environ}
        env["FIXTURE"] = secrets.token_hex()
        proc = subprocess.run(
            [binary, command, "--config", str(profile), *args],
            cwd=folder,
            env=env,
            capture_output=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        result = json.loads(proc.stdout or proc.stderr)
        if proc.returncode and not (
            command == "accepted-result-cost"
            and result.get("error", {}).get("code") == "E_INVALID_CONFIG"
        ):
            raise ValueError("Isolated CLI rejected the fixture")
        return result


def build_app(*, native=False):
    binary = os.environ.get("AGENTX_SANDBOX_CLI") if native else None
    backend = "isolated CLI" if binary else "isolated fixture"
    app = AgentXApp(
        name="shadowpacer",
        version="1",
        feedback_permission="local:feedback",
        default_caller={"permissions": ["local:feedback"]},
        feedback_sink=InMemoryFeedbackSink(),
        summary="Read-only route, quota and cost diagnostics.",
        value=ProductValue(
            audience="Operators of LLM traffic across multiple providers.",
            outcome="Trace a route and see which quota and cost figures can be trusted.",
            why="A shared execution layer connects quota telemetry, data loss prevention (DLP) policy and cost accounting to each route.",
            not_for="This view sends no traffic, enforces no live DLP policy and cannot reschedule requests.",
        ),
        verification=ProductVerification(
            method="Compare the route explanation with usage records and quota coverage.",
            criteria=(
                "The operator can identify the route and distinguish measured costs from gaps.",
                "Route inspection makes zero model calls.",
                "Missing records leave quota and cost unknown.",
            ),
        ),
        policies={"pacing_owner": "Pacer", "routing": "Advisory only. No traffic is forwarded."},
    )

    def forecast(lane):
        report = (
            invoke(binary, "forecast")
            if binary
            else {"status": "NOT_RUN", "reason": "ledger_not_configured"}
        )
        advice = invoke(binary, "harness-pacing-advice") if binary else {"enabled": False}
        return {
            "source": "local",
            "lane": lane,
            "backend": backend,
            "forecast": report.get("status"),
            "reason": report.get("reason"),
            "quota": "UNKNOWN",
            "remaining": None,
            "reserve": None,
            "advice_enabled": advice.get("enabled"),
            "advisory_only": True,
            "pacing_owner": "Pacer",
        }

    def route(grade):
        if binary:
            valid = invoke(binary, "validate-config")["status"]
            result = invoke(binary, "explain-route", "--grade", grade)
            return {
                "backend": backend,
                "validation": valid,
                "grade": grade,
                "source": result["selected_connection_id"],
                "model_calls": result["model_calls"],
                "policy_pack": result["candidates"][0]["policy_pack_status"],
            }
        return {
            "backend": backend,
            "validation": "NOT_RUN",
            "grade": grade,
            "source": "local",
            "model_calls": 0,
            "policy_pack": "NOT_RUN",
        }

    def cost(resource):
        report = invoke(binary, "accepted-result-cost") if binary else {}
        return {
            "backend": backend,
            "resource": resource,
            "reconciliation": "NOT_RUN",
            "usage": "UNKNOWN",
            "accepted_units": None,
            "accepted_result_cost": None,
            "state": "UNKNOWN",
            "reason": report.get("error", {}).get("code", "economics_unconfigured"),
        }

    expose(
        app,
        "quota_window",
        "Inspect lane headroom",
        "Check remaining quota and reserve without guessing missing usage.",
        forecast,
        {"lane": {"enum": ["batch", "interactive"]}},
        {"lane": "batch"},
        {"quota": "UNKNOWN", "remaining": None, "pacing_owner": "Pacer"},
    )
    expose(
        app,
        "inspect_route",
        "Explain a requested grade",
        "Check configuration and route policy without sending a model request.",
        route,
        {"grade": {"enum": ["LOW"]}},
        {"grade": "LOW"},
        {"source": "local", "model_calls": 0},
    )
    expose(
        app,
        "cost_evidence",
        "Inspect cost per accepted result",
        "Check reconciliation and resource coverage before reporting unit cost.",
        cost,
        {"resource": {"enum": ["api_usd", "requests", "subscription_quota_units", "gpu_seconds"]}},
        {"resource": "api_usd"},
        {"state": "UNKNOWN", "accepted_result_cost": None},
    )
    boundary(
        app,
        "pace_requests",
        "Change traffic pacing",
        "Pacer alone schedules traffic. This adapter exposes evidence only.",
    )
    return app
