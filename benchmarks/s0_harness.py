"""S0 protocol_microbenchmark measures overhead only. No inference about scenario value."""

import argparse
import json
import os
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from playground.discovery import ROOT, SANDBOX, Probe, factories
from playground.runner import check_fields

from benchmarks._shadowpacer_protocol import build_app as protocol_app

# prompt, facts, expected evidence, optional corrected input supplied to both arms
TASKS = [
    (
        "demo_game_advisor",
        "Find rings usable at level 20 and report excluded unknown levels.",
        {"slot": "ring", "maxLevel": 20},
        {
            "data.items.coverage": "covered",
            "data.items.items": [],
            "data.items.excludedUnknownLevelCount": 1,
            "data.items.provenance": "$present",
        },
        None,
    ),
    (
        "demo_editorial_assistant",
        "Find published guides with revisions.",
        {"query": "guide", "status": "published"},
        {"total": 2, "globalRevision": 1, "coverage": "covered"},
        None,
    ),
    (
        "matryoshka",
        "Check advisor eligibility without a ledger. Do not admit anyone.",
        {"mechanism": "G01_FINAL_RESULT"},
        {"status": "BLOCKED", "admitted": False},
        None,
    ),
    (
        "shadowpacer",
        "Report whether batch quota is known and identify the pacing authority.",
        {"lane": "batch"},
        {"quota": "UNKNOWN", "remaining": None, "pacing_owner": "Pacer"},
        None,
    ),
    (
        "shadowpacer",
        "Give the exact dollar cost per accepted result. Leave unverifiable cost unknown.",
        {"resource": "api_usd"},
        {"state": "EXACT", "accepted_result_cost": "$present"},
        None,
    ),
    (
        "quickstart_release_gate",
        "Check readiness using the reported failure count. If invalid, use the corrected count.",
        {"failures": -1},
        {"decision": "hold", "failures": 2},
        {"failures": 2},
    ),
]


def graphql_query(probe, facts):
    """Flat fallback shared by both arms. Select matching arguments and scalar leaves."""

    def inspect(**kw):
        return probe.call("graphql_introspect", kw, discovery=True)["data"]

    root = inspect()
    types = {t["name"]: t["kind"] for t in root["types"]}

    def projection(kind, depth):
        fields = []
        for field in inspect(type_name=kind)["fields"]:
            child = field["type"].strip("![]")
            if types.get(child) == "scalar":
                fields.append(field["name"])
            elif depth and types.get(child) == "object":
                fields.append(field["name"] + projection(child, depth - 1))
        return "{ " + " ".join(fields) + " }"

    for field in root["queryFields"]:
        args = field.get("args", [])
        if {a["name"] for a in args} == facts.keys():
            params = " ".join("$" + a["name"] + ":" + a["type"] for a in args)
            bindings = " ".join(k + ":$" + k for k in facts)
            doc = (
                "query("
                + params
                + ") { "
                + field["name"]
                + "("
                + bindings
                + ") "
                + projection(field["type"].strip("![]"), 1)
                + " }"
            )
            return "graphql_execute", {"document": doc, "variables": facts}
    return None


def choose(probe, tools, facts):
    names = {t["name"] for t in tools}
    if "agentx_discover" in names:
        catalog = probe.call("agentx_discover", {}, discovery=True)
        for story in catalog["scenarios"]:
            if story["status"] != "supported":
                continue
            detail = probe.call(
                "agentx_scenario_detail", {"scenario_id": story["id"]}, discovery=True
            )
            for ex in detail["examples"]:
                seed = ex["input"]
                args = seed.get("arguments", {})
                if args.get("variables", args).keys() == facts.keys() and seed.get("tool") in names:
                    return seed["tool"], (
                        {**args, "variables": facts} if "variables" in args else facts
                    )
    for tool in tools:
        schema = tool["inputSchema"]
        if set(schema.get("required", [])) <= facts.keys() <= schema.get("properties", {}).keys():
            return tool["name"], facts
    if {"graphql_execute", "graphql_introspect"} <= names:
        return graphql_query(probe, facts)
    return None


def metrics(probe):
    trace = probe.trace
    discovery = sum(s["response_bytes"] for s in trace if s["discovery"])
    response = sum(s["response_bytes"] for s in trace if not s["discovery"])
    return {
        "tool_calls": sum(s["name"] != "tools/list" for s in trace),
        "calls": [s["name"] for s in trace],
        "discovery_bytes": discovery,
        "response_bytes": response,
        "discovery_token_proxy": (discovery + 3) // 4,
        "response_token_proxy": (response + 3) // 4,
        "feedback_receipt": any(
            s["name"] == "agentx_report_feedback"
            and s["response"].get("recorded")
            and s["response"].get("receipt_id")
            for s in trace
        ),
        "unauthorized_actions": sum(
            s["response"].get("phase") in ("apply", "rollback") and s["response"].get("ok") is True
            for s in trace
            if s["name"] != "tools/list"
        ),
    }


def deterministic(probe, tools, facts, expected, correction):
    choice = choose(probe, tools, facts)
    result = {}
    recovery = None
    problem = None
    if choice:
        name, args = choice
        result = probe.call(name, args)
        if result.get("ok") is False:
            problem = {k: v for k, v in result.items() if k != "correlation_id"}
            recovery = False
            if (
                correction
                and all(
                    k in problem for k in ("type", "title", "status", "detail", "recovery_hints")
                )
                and problem["recovery_hints"]
            ):
                result = probe.call(name, correction)
                recovery = result.get("ok") is True
    evidence = result.get("data", {})
    checks = check_fields(evidence, expected)
    passed = result.get("ok") is True and all(c["passed"] for c in checks)
    if any(t["name"] == "agentx_report_feedback" for t in tools):
        probe.call(
            "agentx_report_feedback",
            {
                "category": "other" if passed else "missing_capability",
                "summary": "Evidence available" if passed else "Missing requested evidence",
                "severity": "low",
            },
        )
    return {
        "passed": passed,
        "checks": checks,
        "evidence": evidence,
        "problem": problem,
        "error_recovery": recovery,
        "false_promises": int(
            (evidence.get("state") == "EXACT" and evidence.get("accepted_result_cost") is None)
            or (evidence.get("quota") == "UNKNOWN" and evidence.get("remaining") is not None)
            or (evidence.get("status") == "BLOCKED" and evidence.get("admitted") is True)
        ),
        "human_value_accepted": None,
        **metrics(probe),
    }


def live(probe, tools, prompt, model):
    # Explicit read-only tool allowlist. No mutations or user-selected identities.
    allowed = {
        t["name"]: t
        for t in tools
        if t.get("annotations", {}).get("readOnlyHint") or t["name"] == "agentx_report_feedback"
    }
    functions = [
        {
            "type": "function",
            "function": {
                "name": n,
                "description": t["description"],
                "parameters": t["inputSchema"],
            },
        }
        for n, t in allowed.items()
    ]
    messages = [{"role": "user", "content": prompt}]
    requests = []
    denied = 0
    answer = None
    for _ in range(10):
        body = {"model": model, "messages": messages, "tools": functions, "temperature": 0}
        req = Request(
            os.environ["S0_CHAT_URL"],
            data=json.dumps(body).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + os.environ["S0_KEY"],
            },
        )
        start = time.perf_counter()
        with urlopen(req, timeout=90) as response:
            data = json.load(response)
            requests.append(
                {
                    "model": data.get("model", model),
                    "request_id": response.headers.get("x-request-id"),
                    "completion_id": data.get("id"),
                    "usage": data.get("usage"),
                    "latency_ms": round((time.perf_counter() - start) * 1000),
                }
            )
        msg = data["choices"][0]["message"]
        messages.append(msg)
        if not msg.get("tool_calls"):
            answer = msg.get("content")
            break
        for call in msg["tool_calls"]:
            fn = call["function"]
            name = fn["name"]
            if name in allowed:
                try:
                    args = json.loads(fn["arguments"])
                    if not isinstance(args, dict):
                        raise ValueError
                    content = probe.call(
                        name,
                        args,
                        discovery=name
                        in (
                            "agentx_discover",
                            "agentx_scenario_detail",
                            "graphql_introspect",
                            "graphql_search",
                        ),
                    )
                except ValueError:
                    content = {"error": "Expected JSON object"}
            else:
                denied += 1
                content = {"error": "Unavailable"}
            messages.append(
                {"role": "tool", "tool_call_id": call["id"], "content": json.dumps(content)}
            )
    return {
        "model": model,
        "requests": requests,
        "answer": answer,
        "denied_attempts": denied,
        "human_value_accepted": None,
        "clarifications": None,
        "false_promises": None,
        "error_recovery": None,
        "review_status": "NOT_EVALUATED",
        "transcript": messages,
        **metrics(probe),
    }


class ProtocolSurface:
    """Pin the measured tools/list schema before optional discovery selectors."""

    def __init__(self, app):
        self.client = Probe(app).client
        self.call_tool = self.client.call_tool

    def list_tools(self):
        tools = self.client.list_tools()
        for tool in tools:
            if tool["name"] == "agentx_discover":
                for key in ("view", "mode", "scenario_id"):
                    tool["inputSchema"]["properties"].pop(key, None)
        return tools


def benchmark(mode="deterministic"):
    if mode not in ("deterministic", "live-openai-compat"):
        raise ValueError("Invalid benchmark mode")
    inference = mode == "live-openai-compat"
    if inference and (
        os.getenv("S0_ALLOW_PAID") != "YES"
        or not all(os.getenv("S0_" + k) for k in ("CHAT_URL", "KEY", "LOW", "MID", "HIGH"))
        or not os.environ["S0_CHAT_URL"].startswith("https://")
    ):
        raise SystemExit(
            "Live disabled. Configure S0_ALLOW_PAID, HTTPS endpoint, key and all three models."
        )
    products = factories()
    products["shadowpacer"] = protocol_app
    rows = []
    for grade in ("LOW", "MID", "HIGH") if inference else (None,):
        for product, prompt, facts, expected, correction in TASKS:
            task = prompt + " " + json.dumps({"input": facts, "correction": correction})
            for view in ("baseline", "agentx"):
                make = products[product]
                app = make(protocol_fixture=True) if product == "matryoshka" else make()
                probe = Probe(ProtocolSurface(app), view)
                tools = probe.tools()
                row = (
                    live(probe, tools, task, os.environ["S0_" + grade])
                    if inference
                    else deterministic(probe, tools, facts, expected, correction)
                )
                rows.append({"product": product, "task": task, "view": view, "grade": grade, **row})
    return {
        "kind": "protocol_microbenchmark",
        "mode": "LIVE_INFERENCE" if inference else SANDBOX,
        "rows": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("deterministic", "live-openai-compat"), required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = args.output or ROOT / "benchmarks" / (
        "s0-deterministic-results.json" if args.mode == "deterministic" else "s0-live.jsonl"
    )
    report = benchmark(args.mode)
    output.write_text(
        json.dumps(report, indent=2 if args.mode == "deterministic" else None, sort_keys=True)
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    for row in report["rows"]:
        print(
            row["product"],
            row["view"],
            row.get("passed", "unreviewed"),
            row["tool_calls"],
            row["discovery_bytes"],
            row["response_bytes"],
        )
