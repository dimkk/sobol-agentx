"""Trusted local product factories and the MCP projection shared with S0."""

import json
import re
from importlib import import_module
from pathlib import Path
from time import perf_counter

from sobol_agentx import InMemoryMcpClient, result_structured
from sobol_agentx.mcp.protocol import TOOL_DISCOVER, TOOL_REPORT_FEEDBACK, TOOL_SCENARIO_DETAIL

ROOT = Path(__file__).resolve().parents[1]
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
        if key in products or not re.fullmatch("[a-z][a-z0-9_-]*", key):
            raise ValueError(f"Invalid or duplicate product {key}")
        products[key] = module.build_app
    return products


def size(value):
    return len(
        json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    )


class Probe:
    def __init__(self, target, view="agentx", caller=None):
        if view not in ("agentx", "baseline"):
            raise ValueError("Invalid view")
        self.view = view
        self.client = target if hasattr(target, "list_tools") else InMemoryMcpClient(target)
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


def discover(target, view="agentx"):
    probe = target if isinstance(target, Probe) else Probe(target, view)
    tools = probe.tools()
    names = {t["name"] for t in tools}
    catalog = probe.call(TOOL_DISCOVER, {}, discovery=True) if TOOL_DISCOVER in names else {}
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
    capabilities = catalog.get("capability_index", {}).get("capabilities", [])
    caller = None
    if probe.view == "agentx" and probe.app:
        app = probe.app
        context = app.policy.resolve_caller(probe.caller, default=app.default_caller)
        caller = context.to_dict()
        capabilities = []
        for cap in app.capabilities.all(include_disabled=True):
            policy = app.policy.authorize(context, cap, {})
            capabilities.append(
                {
                    **cap.to_tool_metadata(),
                    "permission": cap.permission,
                    "required_flags": cap.required_flags,
                    "reason": policy.reason if cap.enabled else "disabled",
                    "status": ("supported" if policy.allowed else "gated")
                    if cap.enabled
                    else "unsupported",
                }
            )
    graphql = None
    if probe.view == "agentx" and "graphql_introspect" in names:
        graphql = probe.call("graphql_introspect", {}, discovery=True).get("data")
    return {
        "summary": catalog.get("summary", "Flat MCP tools"),
        "view": probe.view,
        "mode": SANDBOX,
        "capabilities": capabilities,
        "caller": caller,
        "tools": tools,
        "scenarios": stories,
        "lifecycle": phases,
        "graphql": graphql,
        "feedback": TOOL_REPORT_FEEDBACK in names,
    }
