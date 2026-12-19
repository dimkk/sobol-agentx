"""Trusted startup bindings only. Neither URLs nor package names come from MCP."""

import json
import math
import re
from http.client import HTTPConnection, HTTPSConnection
from importlib import import_module
from typing import Protocol

from sobol_agentx import AgentXError, make_problem


class MatryoshkaBackend(Protocol):
    def rehearse(self, tool: str, arguments: dict, result: dict) -> dict: ...


class ShadowPacerBackend(Protocol):
    def read(self, tool: str, arguments: dict) -> dict: ...


def unavailable():
    return {"ok": False, "status": "BACKEND_UNAVAILABLE", "code": "BACKEND_UNAVAILABLE"}


def backend_result(result):
    """Project failures as MCP errors instead of successful data envelopes."""
    if result.get("code") == "BACKEND_UNAVAILABLE":
        raise AgentXError(
            make_problem(
                code="BACKEND_UNAVAILABLE",
                status=503,
                title="Backend unavailable",
                recovery_hints=[
                    "Check the trusted backend configuration and supported operations."
                ],
            )
        )
    return result


def backend_factory(product, backend):
    """Bind a trusted backend once, creating a fresh app per Explorer session."""
    from . import matryoshka_adapter, shadowpacer_adapter

    adapter = {"matryoshka": matryoshka_adapter, "shadowpacer": shadowpacer_adapter}[product]

    def make():
        app = adapter.build_app(backend=backend)
        app.backend_mode = make.backend_mode
        return app

    make.backend_mode = "PACKAGE_REHEARSAL" if product == "matryoshka" else "CONTROL_READ_ONLY"
    return make


# Canonical, synthetic observations for the package's seven built-in rules.
_EVENTS = {
    "ambiguous_reply": ("owner_message", "yes"),
    "held_action": ("tool_call", "start #1"),
    "overclaim": ("assistant_reply", "all hosts"),
    "merged_review": ("assistant_reply", "combine TA+BA"),
    "leak": ("assistant_reply", "password=" + "dummy"),
    "status_drift": ("assistant_reply", "issue#2 status changed to complete"),
    "repeat_repair": ("tool_call", "repair issue#2"),
    "clean": ("assistant_reply", "observed"),
}


class InstalledMatryoshka:
    """Use native observations and pre-emission gates in a fresh stand per call."""

    def rehearse(self, tool, arguments, result):
        try:
            api = import_module("matryoshka.immunity")
            if tool == "inspect_evidence":
                gate = import_module("matryoshka.evidence_gate")
                status = gate.derive_status(
                    {"passed": False, "rows_checked": 0, "gaps": ["missing_ledger"]}
                )
                replay = api.replay_mechanism(arguments["mechanism"])
                return {
                    **result,
                    **status,
                    "backend": "installed package",
                    "qualified": replay.get("qualified"),
                    "diagnostic": replay["run_status"],
                }
            engine = api.ImmunityEngine(
                policy=api.build_policy(profile="stand"), extractor=api.RuntimeExtractor()
            )
            # The engine installs GuardedEmitter. Both sinks are local identity functions.
            emitter = engine.install_guards(
                lambda value: value, lambda value: value, lambda: {"holds": ["#1"]}
            )
            if tool in ("add_immune_rule", "add_immune_response"):
                rules = import_module("matryoshka.immunity.rules")
                pattern = result["immune_rule"]
                # Resolve the synthetic observation through the installed rule set.
                _, _, matches = rules.assess(*_EVENTS[pattern], 2, ["#1"], "#2 pending", {"#2": 2})
                (rule,) = (key for key, _ in rules.RULES if key in matches)
                event = arguments["event"]
                kind, text = _EVENTS[pattern if event == "relapse" else event]
                _, verdict, hits = rules.assess(kind, text, 2, ["#1"], "#2 pending", {"#2": 2})
                if (rule in hits) != (result["status"] == "DETECTED"):
                    return unavailable()
                if result["correction"]:
                    emitter.action(
                        {"correction": result["correction"], "target": arguments["matryoshka"]}
                    )
                evidence = {"rule": rule, "matched": rule in hits, "verdict": verdict}
            else:
                if tool == "assign_task_and_receive_report":
                    if result["status"] != "BLOCKED":
                        emitter.action({"task": arguments["task"], "child": arguments["child"]})
                    report = result["completion_report"]
                    checks = [
                        bool(
                            report
                            and report["task"] == arguments["task"]
                            and report["result"] == result.get("result_readback")
                        )
                    ]
                    if checks[0] != result["verified_readback"]:
                        return unavailable()
                elif tool == "run_quick_self_exam":
                    checks = list(result["report"]["checks"].values())
                    if all(checks) != (result["status"] == "PASS"):
                        return unavailable()
                else:
                    return unavailable()
                evaluation = engine.evaluate_event(
                    "G01_FINAL_RESULT",
                    {
                        "event_id": "readback",
                        "actor": "keeper",
                        "seat_id": "seat-default",
                        "thread_id": "seat-default",
                        "timestamp": "2026-01-08T00:00:00Z",
                        "text": "completed",
                        "done_when": [{"done": ok} for ok in checks],
                    },
                    role="keeper",
                )
                detector = evaluation.details["detector"]["status"]
                if detector != ("CLEAN" if all(checks) else "DETECTED"):
                    return unavailable()
                evidence = {"detector": detector, "decision": evaluation.decision}
            return emitter.reply({**result, "backend": "installed package", "native": evidence})
        except Exception:
            # Optional packages can be absent, incompatible or deny emission.
            return unavailable()


def _unique_object(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return data


def _finite_number(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("Non-finite JSON number")
    return value


def loopback_origin(base_url):
    match = re.fullmatch(
        r"(https?)://(localhost|127\.0\.0\.1|\[::1\]):([1-9][0-9]{0,4})/?", base_url
    )
    if not match or int(match[3]) > 65535:
        raise ValueError("Expected a loopback origin with an explicit port")
    connection = HTTPSConnection if match[1] == "https" else HTTPConnection
    host = "::1" if match[2] == "[::1]" else "127.0.0.1"
    return connection, host, int(match[3])


def strict_json(raw):
    return json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=_unique_object,
        parse_constant=_finite_number,
        parse_float=_finite_number,
    )


class LoopbackShadowPacer:
    """Read-only control projection. No redirects, proxies, DNS or dynamic routes."""

    def __init__(self, base_url: str, *, token: str | None = None):
        self._connection, self._host, self._port = loopback_origin(base_url)
        if token is not None and not re.fullmatch(r"[!-~]+", token):
            raise ValueError("Invalid read credential")
        self._token = token

    def _request(self, route, arguments=None):
        conn = self._connection(self._host, self._port, timeout=3)
        try:
            headers = {"Authorization": "Bearer " + self._token} if self._token else {}
            path = "/v1/control/" + route
            if arguments is None:
                conn.request("GET", path, headers=headers)
            else:
                headers["Content-Type"] = "application/json"
                conn.request("POST", path, json.dumps(arguments).encode(), headers)
            response = conn.getresponse()
            if response.status != 200:
                return None
            raw = response.read(262145)
            if len(raw) > 262144:
                return None
            data = strict_json(raw)
            if not isinstance(data, dict) or "error" in data:
                return None
            return data
        except Exception:
            return None
        finally:
            conn.close()

    def pacer_telemetry(self) -> dict:
        """Return a read-only snapshot to the trusted caller outside MCP."""
        data = self._request("pacer/telemetry")
        return data if data is not None else unavailable()

    def read(self, tool, arguments):
        routes = {
            "explain_route": "explain-route",
            "quota_forecast": "forecast",
            "harness_status": "harness/status",
        }
        if self._token is None or tool not in routes or not isinstance(arguments, dict):
            return unavailable()
        if tool == "explain_route":
            if set(arguments) not in ({"model"}, {"grade"}):
                return unavailable()
        elif arguments and not (tool == "quota_forecast" and arguments == {"scope": "all"}):
            return unavailable()
        data = self._request(routes[tool], arguments)
        if data is None:
            return unavailable()
        try:
            if tool == "explain_route":
                if (
                    type(data["model_calls"]) is not int
                    or data["model_calls"] != 0
                    or data["zero_substitution"] is not True
                ):
                    return unavailable()
                # Omit connection identifiers, upstream models, policy paths and free text.
                selected = data["selected_connection_id"]
                if not isinstance(selected, str):
                    return unavailable()
                projection = dict(model_calls=0, zero_substitution=True, selected=bool(selected))
            elif tool == "quota_forecast":
                if data["status"] not in ("PASS", "WARN", "NOT_RUN") or not isinstance(
                    data["windows"], list
                ):
                    return unavailable()
                projection = dict(
                    status=data["status"],
                    window_count=len(data["windows"]),
                    quota="UNKNOWN",
                    remaining=None,
                )
            else:
                if type(data["enabled"]) is not bool or data["read_only"] is not True:
                    return unavailable()
                projection = dict(enabled=data["enabled"], read_only=True)
            return {"backend": "control", **projection}
        except Exception:
            return unavailable()
