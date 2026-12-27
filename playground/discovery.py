"""Trusted local product factories and the MCP projection shared with S0."""

import json
import re
from importlib import import_module
from pathlib import Path
from time import perf_counter

from sobol_agentx import (
    InMemoryMcpClient,
    capability_is_read_only,
    feedback_tool_name,
    load_bundled_schema,
    result_structured,
    validate_document,
    validate_runtime,
)
from sobol_agentx.feedback import BINDINGS
from sobol_agentx.mcp.protocol import TOOL_DISCOVER, TOOL_REPORT_FEEDBACK, TOOL_SCENARIO_DETAIL
from sobol_agentx.redact import redact_text

from .remote import (
    DISPLAY_MAP_FIELDS,
    DISPLAY_TEXT_FIELDS,
    NATIVE,
    PROMPT_FIELDS,
    RemoteAgentXMcpClient,
)

READ_ONLY_PROVENANCE = frozenset({"CONTROL_READ_ONLY", "CONTRACT_SNAPSHOT", "DETERMINISTIC_SANDBOX"})
ORIGIN_BUILTIN_SANDBOX = "builtin_sandbox"
ORIGIN_BUILTIN_LIVE = "builtin_live"
ORIGIN_REGISTRY_CONTRACT_BUNDLE = "registry_contract_bundle"
ORIGIN_REGISTRY_LIVE = "registry_live"


def _honest_mode(provenance):
    if provenance == "LIVE":
        return NATIVE
    if provenance in READ_ONLY_PROVENANCE:
        return provenance
    return "DEGRADED_UNKNOWN"


def _origin(probe):
    for candidate in (probe.client, probe.app):
        value = getattr(candidate, "origin", None)
        if isinstance(value, str) and value:
            return value
    if isinstance(probe.client, RemoteAgentXMcpClient):
        return ORIGIN_BUILTIN_LIVE
    return ORIGIN_BUILTIN_SANDBOX


ROOT = Path(__file__).resolve().parents[1]
PRODUCT_ID = re.compile(r"[a-z][a-z0-9_-]{0,63}")
AX = {TOOL_DISCOVER, TOOL_REPORT_FEEDBACK, TOOL_SCENARIO_DETAIL}
SANDBOX = "DETERMINISTIC_SANDBOX"


def factories(root=ROOT / "examples"):
    """Only import trusted modules at startup. Never import from a request."""
    products = {}
    for path in sorted([*root.glob("**/app.py"), *root.glob("adapters/*_adapter.py")]):
        module = import_module(".".join(path.relative_to(root.parent).with_suffix("").parts))
        key = getattr(
            module,
            "PRODUCT_ID",
            path.parent.name if path.stem == "app" else path.stem.removesuffix("_adapter"),
        )
        if key in products or not PRODUCT_ID.fullmatch(key):
            raise ValueError(f"Invalid or duplicate product {key}")
        module.build_app.origin = ORIGIN_BUILTIN_SANDBOX
        products[key] = module.build_app
    return products


def compact_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def size(value):
    return len(compact_json(value))


class Probe:
    def __init__(self, target, view="agentx", caller=None, exposed_capabilities=None):
        if view not in ("agentx", "baseline"):
            raise ValueError("Invalid view")
        self.view = view
        if hasattr(target, "list_tools"):
            if exposed_capabilities is not None:
                raise ValueError("Configure the projection on the existing client")
            self.client = target
        else:
            self.client = InMemoryMcpClient(target, exposed_capabilities=exposed_capabilities)
        self.app = getattr(getattr(self.client, "server", None), "app", None)
        self.caller = caller
        self.trace = []

    def record(self, name, args, result, start, discovery):
        request_bytes = size(args)
        response_bytes = size(result)
        self.trace.append(
            {
                "name": name,
                "discovery": discovery,
                "duration_ms": round((perf_counter() - start) * 1000, 3),
                "request_bytes": request_bytes,
                "response_bytes": response_bytes,
                "token_proxy": (request_bytes + response_bytes + 3) // 4,
                "request": args,
                "response": result,
            }
        )

    def tools(self):
        start = perf_counter()
        tools = self.client.list_tools(**({"caller": self.caller} if self.caller else {}))
        if self.view == "baseline":
            tools = [t for t in tools if t["name"] not in AX]
        self.record("tools/list", {}, tools, start, True)
        return tools

    def call(self, name, args, *, discovery=False):
        if self.view == "baseline" and name in AX:
            raise ValueError("Unavailable in flat view")
        start = perf_counter()
        raw = self.client.call_tool(name, args, **({"caller": self.caller} if self.caller else {}))
        try:
            result = result_structured(raw) or {"content": raw.get("content", [])}
        except json.JSONDecodeError:
            result = {"content": raw.get("content", [])}
        if raw.get("isError"):
            result = {**result, "ok": False}
        self.record(name, args, result, start, discovery)
        return result


def _validate_evidence(catalog):
    verification = catalog.get("verification") or {}
    if "runtime_conformance" in verification:
        validate_runtime(verification["runtime_conformance"])
    raw_feedback = catalog.get("feedback")
    feedback = {} if raw_feedback is None else raw_feedback
    if not isinstance(feedback, dict):
        raise ValueError("Invalid feedback contract")
    if "enabled" in feedback and type(feedback["enabled"]) is not bool:
        raise ValueError("Invalid feedback contract: enabled must be a boolean.")
    fields = (*BINDINGS, "categories")
    if any(key in feedback for key in fields):
        rules = load_bundled_schema("agentx-contract.v2")["$defs"]["feedback"]["properties"]
        for key in fields:
            if key in feedback and validate_document(feedback[key], rules[key]).errors:
                raise ValueError(f"Invalid feedback field {key}")
    resolved_tool = None
    if "tool_name" in feedback or "action" in feedback:
        try:
            resolved_tool = feedback_tool_name(feedback, TOOL_REPORT_FEEDBACK)
        except ValueError as error:
            raise ValueError(f"Invalid feedback tool_name: {error}") from None
    if feedback.get("enabled") is True:
        if ("tool_name" not in feedback and "action" not in feedback) or (
            resolved_tool != TOOL_REPORT_FEEDBACK
        ):
            raise ValueError(
                f"Feedback tool_name must be {TOOL_REPORT_FEEDBACK!r} when enabled"
            )
        if "categories" in feedback and not feedback["categories"]:
            raise ValueError(
                "Invalid feedback contract: categories must be non-empty when feedback is enabled."
            )
    events = catalog.get("telemetry_events", [])
    if not isinstance(events, list) or any(
        validate_document(event, "telemetry-event").errors for event in events
    ):
        raise ValueError("Invalid scenario telemetry")
    return events


def discover(target, view="agentx", *, native_spec=None):
    probe = target if isinstance(target, Probe) else Probe(target, view)
    tools = native_spec["tools"] if native_spec is not None else probe.tools()
    names = {t["name"] for t in tools}
    native = isinstance(probe.client, RemoteAgentXMcpClient)
    if native:
        contract = native_spec
        if contract is None:
            start = perf_counter()
            contract = probe.client.contract()
            probe.record("contract + scenarios", {}, contract, start, True)
        reads = {c["name"] for c in contract["capabilities"] if capability_is_read_only(c)}
        if probe.view == "agentx":
            _validate_evidence(contract)
            for story in contract["scenarios"]:
                details = story.get("technical_details") or story
                examples = details.get("examples") or []
                first = examples[0] if examples else {}
                tool = first.get("tool_name") or first.get("input", {}).get("tool")
                story["runnable"] = (
                    story["status"] == "supported"
                    and tool in reads
                    and tool in names
                    and tool in story.get("callable_tools", [])
                )
            feedback = contract.get("feedback")
            if feedback:
                resolved_tool = feedback_tool_name(feedback, TOOL_REPORT_FEEDBACK)
                feedback["tool_name"] = resolved_tool
                feedback["action"] = resolved_tool
                feedback["enabled"] = (
                    feedback.get("enabled") is True and resolved_tool in names
                )
                feedback["auto_report_on_run"] = feedback.get("auto_report_on_run") is True
            meta = {}
            if not contract.get("display_name") and probe.client.display_name:
                meta["display_name"] = probe.client.display_name
            return {
                "summary": contract.get("summary") or contract.get("value", {}).get("outcome", ""),
                "constraints": contract.get("constraints") or {},
                "lifecycle": contract.get("lifecycle") or {},
                **contract,
                **meta,
                "tools": tools,
                "view": probe.view,
                "feedback": feedback,
                "mode": _honest_mode(contract.get("provenance")),
                "origin": _origin(probe),
            }
        tools = [t for t in tools if t["name"] in reads - AX]
        names = {t["name"] for t in tools}
    catalog = probe.call(TOOL_DISCOVER, {}, discovery=True) if TOOL_DISCOVER in names else {}
    if probe.view == "baseline" and _origin(probe) == ORIGIN_REGISTRY_CONTRACT_BUNDLE:
        catalog["summary"] = probe.client.summary
    stories = []
    for row in catalog.get("scenarios", []):
        stories.append(
            probe.call(TOOL_SCENARIO_DETAIL, {"scenario_id": row["id"]}, discovery=True)
            if TOOL_SCENARIO_DETAIL in names
            else row
        )
    if not stories:
        for tool in tools:
            name = tool["name"]
            if name in AX:
                continue
            schema = tool.get("inputSchema", {})
            args = {
                k: v.get(
                    "default",
                    v.get(
                        "enum",
                        [
                            {
                                "number": 0,
                                "integer": 0,
                                "object": {},
                                "boolean": False,
                                "array": [],
                            }.get(v.get("type"), "")
                        ],
                    )[0],
                )
                for k, v in schema.get("properties", {}).items()
                if k in schema.get("required", []) or "default" in v
            }
            stories.append(
                {
                    "id": name,
                    "title": name,
                    "status": "supported",
                    "human_value": tool.get("description", ""),
                    "required_inputs": schema.get("required", []),
                    "acceptance_criteria": [],
                    "examples": [
                        {"title": "Tool input", "input": {"tool": name, "arguments": args}}
                    ],
                }
            )
    phases = {}
    for name in sorted(names):
        phase, _, base = name.partition("_")
        if phase in ("plan", "apply", "verify", "rollback") and "plan_" + base in names:
            phases.setdefault(base, {})[phase] = name
    constraints = catalog.get("constraints", {})
    capabilities = catalog.get(
        "capabilities", catalog.get("capability_index", {}).get("capabilities", [])
    )
    feedback = None
    if TOOL_REPORT_FEEDBACK in names:
        raw_feedback = catalog.get("feedback")
        if raw_feedback:
            resolved_tool = feedback_tool_name(raw_feedback, TOOL_REPORT_FEEDBACK)
            feedback = {
                **raw_feedback,
                "tool_name": resolved_tool,
                "action": resolved_tool,
                "auto_report_on_run": raw_feedback.get("auto_report_on_run") is True,
            }
        else:
            feedback = {
                "tool_name": TOOL_REPORT_FEEDBACK,
                "action": TOOL_REPORT_FEEDBACK,
                "enabled": True,
                "auto_report_on_run": False,
            }
    graphql = None
    if probe.view == "agentx" and "graphql_introspect" in names:
        graphql = probe.call("graphql_introspect", {}, discovery=True).get("data")
    if native:
        mode = _honest_mode(contract.get("provenance"))
    else:
        mode = getattr(probe.client, "backend_mode", None) or getattr(
            probe.app, "backend_mode", SANDBOX
        )
    return {
        "summary": catalog.get("summary", "Flat MCP tools"),
        "view": probe.view,
        "mode": mode,
        "origin": _origin(probe),
        "capabilities": capabilities,
        "contract_version": catalog.get("contract_version"),
        **{
            key: catalog[key]
            for key in ("product", "product_id", "provenance")
            if key in catalog
        },
        "value": catalog.get("value"),
        "verification": catalog.get("verification"),
        "telemetry_events": _validate_evidence(catalog),
        **{
            key: catalog[key]
            for key in (*PROMPT_FIELDS, *DISPLAY_TEXT_FIELDS, *DISPLAY_MAP_FIELDS)
            if key in catalog
        },
        "constraints": constraints,
        "caller": constraints or None,
        "tools": tools,
        "scenarios": stories,
        "lifecycle": phases,
        "graphql": graphql,
        "feedback": feedback,
    }


BRIEF_LIMIT = 2048
SCENARIO_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,47}")
PROSE_ACRONYM = re.compile(
    r"(?<![A-Za-z0-9_./:-])[A-Z]{1,5}/[A-Z]{1,5}(?![A-Za-z0-9_./:-])"
)
URL_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")
DRIVE_LETTER = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:(?=[\\/]|\s|$)")


def _public_label(value):
    if not isinstance(value, str):
        return ""
    if (
        "\\" in value
        or re.search(r"%2f|%5c", value, re.I)
        or URL_SCHEME.search(value)
        or DRIVE_LETTER.search(value)
        or value.startswith("/")
        or value.endswith("/")
    ):
        return ""
    # Allow only standalone uppercase prose acronyms such as BA/TA or R/W.
    if "/" in PROSE_ACRONYM.sub(" ", value):
        return ""
    return " ".join(redact_text(value).split())


def brief_index(key, spec):
    """Keep identifiers intact. Shorten labels before dropping any index entries."""
    stories = spec["scenarios"]
    caps = spec["capabilities"]
    summary = _public_label(spec.get("summary")) or _public_label(
        (spec.get("value") or {}).get("outcome")
    )
    result = {
        "product_id": _public_label(key),
        "mode": spec["mode"],
        "origin": spec["origin"],
        "summary": summary[:160],
        "scenario_count": len(stories),
        "capability_count": len(caps),
        "tool_count": len(spec["tools"]),
        "has_verification": bool(spec.get("verification")),
        "feedback_enabled": (spec.get("feedback") or {}).get("enabled") is True,
        "scenarios": [],
        "capability_ids": [],
        "truncated": False,
    }
    for width in (72, 32, 12):
        result["scenarios"] = []
        result["capability_ids"] = []
        used = size(result)
        skipped = False
        # Interleave the two lists so oversized catalogs still expose both.
        for i in range(max(len(stories), len(caps))):
            if i < len(stories):
                story = stories[i]
                sid = story["id"]
                if SCENARIO_ID.fullmatch(sid) and _public_label(sid) == sid:
                    title = _public_label(story.get("title") or story.get("question")) or sid
                    row = {"id": sid, "title": title[:width]}
                    cost = size(row) + bool(result["scenarios"])
                    if used + cost <= BRIEF_LIMIT:
                        result["scenarios"].append(row)
                        used += cost
                    else:
                        skipped = True
            if i < len(caps):
                name = caps[i]["name"]
                if name and _public_label(name) == name:
                    cost = size(name) + bool(result["capability_ids"])
                    if used + cost <= BRIEF_LIMIT:
                        result["capability_ids"].append(name)
                        used += cost
                    else:
                        skipped = True
        if not skipped:
            break
    result["truncated"] = (
        len(result["scenarios"]) != len(stories) or len(result["capability_ids"]) != len(caps)
    )
    return result


def scenario_detail(key, spec, sid):
    story = next((s for s in spec["scenarios"] if s["id"] == sid), None)
    if story is None:
        return None
    names = set()
    for source in (story, story.get("technical_details") or {}):
        for field in ("capability_refs", "callable_tools"):
            names.update(source.get(field) or [])
        for example in source.get("examples") or []:
            inputs = example.get("input")
            names.add(example.get("tool_name"))
            if isinstance(inputs, dict):
                names.add(inputs.get("tool"))
    for base, phases in spec["lifecycle"].items():
        if base in names or names.intersection(phases.values()):
            names.add(base)
            names.update(phases.values())
    return {
        "product_id": key,
        "mode": spec["mode"],
        "origin": spec["origin"],
        "scenario": story,
        "capabilities": [c for c in spec["capabilities"] if c["name"] in names],
        "tools": [t for t in spec["tools"] if t["name"] in names],
    }
