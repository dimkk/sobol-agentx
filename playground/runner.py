"""Run only discovered tools, with the identity fixed by the sandbox factory."""

import json
import re

from sobol_agentx import InMemoryMcpClient, McpServer, capability_is_read_only

from .discovery import SANDBOX, TOOL_REPORT_FEEDBACK, Probe, discover
from .remote import NATIVE, RemoteAgentXMcpClient

SPECIAL_LITERALS = {"True": True, "False": False, "None": None, "$present": "$present"}


def parse_literal(text):
    if text in SPECIAL_LITERALS:
        return SPECIAL_LITERALS[text]
    return json.loads(text)


def field_value(data, path, missing=None):
    for key in path.split("."):
        data = data.get(key, missing) if isinstance(data, dict) else missing
    return data


def check_fields(data, expectations, seen=None):
    checks = []
    missing = object()
    for path, expected in expectations.items():
        if seen is not None:
            key = (path, json.dumps(expected, sort_keys=True))
            if key in seen:
                continue
            seen.add(key)
        value = field_value(data, path, missing)
        passed = value is not missing and (
            value is not None
            if expected == "$present"
            else type(value) is type(expected) and value == expected
        )
        checks.append({"criterion": f"{path} = {expected}", "passed": passed})
    return checks


def acceptance_checks(data, criteria, seen=None):
    """Evaluate complete equalities only. Leave qualified claims for human review."""
    checks = []
    if seen is None:
        seen = set()
    for criterion in criteria:
        match = re.fullmatch(r"([A-Za-z_]\w*(?:\.\w+)*)\s*=\s*(.+)", criterion.strip())
        if match:
            path, literal = match.groups()
            try:
                expected = parse_literal(literal)
            except ValueError:
                expected = literal
                if not re.fullmatch(r"[A-Za-z_][\w-]*", literal):
                    if (
                        not isinstance(field_value(data, path), str)
                        or not re.fullmatch(r"[\w-]+(?: [\w-]+)+", literal)
                        or re.search(r"\b(for|when|if|unless|with|after|before)\b", literal, re.I)
                    ):
                        match = None
            if match:
                for check in check_fields(data, {path: expected}, seen):
                    checks.append({**check, "criterion": criterion})
                continue
        checks.append(
            {
                "criterion": criterion,
                "code": "UNVERIFIED_TEXT_CRITERION",
                "status": "unverified",
                "manual_review_required": True,
                "passed": False,
            }
        )
    return checks


def native_checks(result, declared, criteria=()):
    """Evaluate native and acceptance expectations once per field and typed value."""
    checks = check_fields(result, {"ok": True})
    checks.append(
        {
            "criterion": "Native provenance",
            "passed": result.get("provenance") in ("LIVE", "DEGRADED_UNKNOWN"),
        }
    )
    data = result.get("data", result)
    seen = set()
    if isinstance(declared, dict):
        checks.extend(check_fields(data, declared, seen))
    else:
        for item in declared:
            if item == "result.ok":
                continue
            path, sep, literal = item.partition("=")
            path = path.strip()
            try:
                expected = parse_literal(literal.strip()) if sep else "$present"
            except ValueError:
                expected = literal.strip()
            if path.startswith("result.data."):
                path = path.removeprefix("result.data.")
            elif path.startswith("result."):
                checks.extend(check_fields(result, {path[7:]: expected}))
                continue
            checks.extend(check_fields(data, {path: expected}, seen))
    checks.extend(acceptance_checks(data, criteria, seen))
    return checks


def lifecycle(probe, phases, handle, checks):
    applied = probe.call(phases["apply"], handle)
    if not applied.get("ok"):
        return applied
    ref = {"plan_id": handle["plan_id"]}
    repeated = probe.call(phases["apply"], handle)
    checks.append(
        {
            "criterion": "Idempotent apply",
            "passed": repeated.get("idempotent_replay") is True
            and repeated.get("data") == applied.get("data"),
        }
    )
    verified = probe.call(phases["verify"], ref)
    checks.append(
        {
            "criterion": "Verified effect",
            "passed": verified.get("lifecycle", {}).get("verify_report", {}).get("passed") is True,
        }
    )
    data = applied.get("data", {})
    revision = data.get("revision", data.get("globalRevision")) if isinstance(data, dict) else None
    if revision is None:
        checks.append({"criterion": "Missing post-apply revision for rollback", "passed": False})
    else:
        restored = probe.call(phases["rollback"], {**ref, "expected_revision": revision})
        checks.append({"criterion": "Rollback acknowledged", "passed": restored.get("ok") is True})
    return applied


def run(target, scenario, view="agentx", example=0, counter=False, arguments=None):
    probe = Probe(target, view)
    spec = discover(probe)
    story = next((s for s in spec["scenarios"] if s["id"] == scenario), None)
    if not story:
        raise ValueError("Unknown scenario")
    native = isinstance(probe.client, RemoteAgentXMcpClient)
    details = story.get("technical_details") or story
    choices = details.get("counterexamples" if counter else "examples", [])
    if native and story["status"] != "supported":
        choices = [{}]
    if type(example) is not int or example < 0 or example >= len(choices):
        raise ValueError("Unknown example")
    selected = choices[example]
    seed = selected.get("input", selected)
    tool = seed.get("tool", seed.get("tool_name"))
    args = seed.get("arguments", {}) if arguments is None else arguments
    if not isinstance(args, dict):
        raise ValueError("Expected an object")
    checks = []
    result = {}
    if story["status"] != "supported" or not tool:
        result = {
            "status": story["status"],
            "reason": story.get("reason") or "No executable example",
        }
        checks.append(
            {
                "criterion": "Boundary respected without invocation",
                "passed": story["status"] != "supported",
            }
        )
    else:
        names = {t["name"] for t in spec["tools"]}
        if tool not in names:
            raise ValueError("Tool not available")
        if native and view == "agentx":
            if tool not in story.get("callable_tools", ()):
                raise ValueError("Tool outside scenario")
            if tool != TOOL_REPORT_FEEDBACK and not any(
                c["name"] == tool and capability_is_read_only(c) for c in spec["capabilities"]
            ):
                raise ValueError("Live checks require a read-only tool")
        if counter and "caller" in seed and probe.app:
            # Counterexamples can narrow the caller. Never take roles from the HTTP request.
            context = probe.app.policy.resolve_caller(seed["caller"])
            base = probe.app.default_caller
            if (
                context.permissions <= base.permissions
                and context.feature_flags <= base.feature_flags
            ):
                probe.client = InMemoryMcpClient(McpServer(probe.app, default_caller=context))
        if (
            not native
            and view == "agentx"
            and tool == "graphql_execute"
            and "graphql_validate" in names
        ):
            if "graphql_search" in names:
                field = re.search(r"\{\s*(\w+)", str(args.get("document", "")))
                probe.call(
                    "graphql_search", {"query": field[1] if field else "Query"}, discovery=True
                )
            result = probe.call("graphql_validate", args)
        if result.get("ok", True):
            result = probe.call(tool, args)
        handle = result.get("lifecycle", {}).get("plan_handle")
        if not native and handle and view == "agentx":
            phases = spec["lifecycle"].get(tool.removeprefix("plan_"), {})
            if {"apply", "verify", "rollback"} <= phases.keys():
                result = lifecycle(probe, phases, handle, checks)
        if counter:
            codes = re.findall(r"\bE_[A-Z_]+", selected.get("expected_outcome", ""))
            checks.append(
                {
                    "criterion": "Expected rejection with recovery hints",
                    "passed": result.get("ok") is False
                    and bool(result.get("recovery_hints"))
                    and (not codes or result.get("code") in codes),
                }
            )
        elif native:
            verification = details.get("verification") or {}
            criteria = [
                *story.get("acceptance_criteria", []),
                *verification.get("acceptance_criteria", []),
            ]
            checks.extend(native_checks(result, seed.get("checks", {}), criteria))
        elif spec["mode"] == "CONTROL_READ_ONLY":
            # Synthetic quota and routing predictions do not apply to a control service.
            checks.append(
                {
                    "criterion": "Received a read-only control projection",
                    "passed": result.get("data", {}).get("backend") == "control",
                }
            )
        else:
            checks.append({"criterion": "Tool completed", "passed": result.get("ok", True)})
            checks.extend(check_fields(result.get("data"), seed.get("checks", {})))
    passed = all(c["passed"] for c in checks)
    receipt = None
    if native and tool == TOOL_REPORT_FEEDBACK and story["status"] == "supported":
        receipt = result
    elif (
        spec["feedback"]
        and spec["feedback"]["enabled"]
        and spec["feedback"].get("auto_report_on_run", False) is True
        and (
            not native
            or (story["status"] == "supported" and result.get("code") != "BACKEND_UNAVAILABLE")
        )
    ):
        receipt = probe.call(
            TOOL_REPORT_FEEDBACK,
            {
                "category": "other" if passed else "unclear_contract",
                "scenario_id": scenario,
                "summary": ("Explorer checks " if native else "Sandbox checks ")
                + ("passed" if passed else "failed"),
                "severity": "low",
            },
        )
    mode = spec["mode"]
    if native and mode == SANDBOX:
        # A live native backend must never be labelled as deterministic sandbox data.
        mode = NATIVE
    return {
        "mode": mode,
        "view": view,
        "scenario": scenario,
        "passed": passed,
        "checks": checks,
        "result": result,
        "receipt": receipt,
        "trace": probe.trace,
    }
