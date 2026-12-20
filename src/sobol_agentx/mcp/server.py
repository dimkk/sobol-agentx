"""Built-in MCP JSON-RPC 2.0 server (stdio and in-memory dispatch)."""

from __future__ import annotations

import asyncio
import copy
import inspect
import json
import sys
import textwrap
import uuid
from collections.abc import Callable, Collection, Mapping
from typing import TYPE_CHECKING, Any

from ..canon import canonical_json
from ..capabilities import CallerContext, Capability, CapabilityRegistry
from ..errors import (
    AgentXError,
    ErrorEnvelope,
    ProblemDetail,
    make_problem,
    validation_problem,
)
from ..schema import validate_document
from .protocol import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    JSONRPC_VERSION,
    LIFECYCLE_PHASES,
    MCP_PROTOCOL_VERSION,
    METHOD_INITIALIZE,
    METHOD_PING,
    METHOD_PROMPTS_GET,
    METHOD_PROMPTS_LIST,
    METHOD_RESOURCES_LIST,
    METHOD_RESOURCES_READ,
    METHOD_TOOLS_CALL,
    METHOD_TOOLS_LIST,
    NOTIFICATION_CANCELLED,
    NOTIFICATION_INITIALIZED,
    PROMPT_PREFIX,
    RESOURCE_EXAMPLES_PREFIX,
    RESOURCE_SCENARIO_PREFIX,
    RESOURCE_SCENARIOS,
    SUPPORTED_PROTOCOL_VERSIONS,
    TOOL_DISCOVER,
    TOOL_REPORT_FEEDBACK,
    TOOL_SCENARIO_DETAIL,
    error_response,
    parse_json_line,
    success_response,
)

if TYPE_CHECKING:
    from ..app import AgentXApp

_SCHEMA_URI = "https://json-schema.org/draft/2020-12/schema"

TOOL_DISCOVER_SCHEMA: dict[str, Any] = {
    "$schema": _SCHEMA_URI,
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "view": {"enum": ["full"]},
        "mode": {"type": "string", "enum": ["full", "compact", "brief"], "default": "full"},
        "scenario_id": {"type": "string"},
        "tag": {"type": "string", "minLength": 1, "maxLength": 64},
        "include_unavailable": {"type": "boolean", "default": True},
    },
}

TOOL_SCENARIO_DETAIL_SCHEMA: dict[str, Any] = {
    "$schema": _SCHEMA_URI,
    "type": "object",
    "additionalProperties": False,
    "required": ["scenario_id"],
    "properties": {
        "scenario_id": {"type": "string", "pattern": "^[a-z][a-z0-9_-]{1,47}$"},
    },
}

TOOL_REPORT_FEEDBACK_SCHEMA: dict[str, Any] = {
    "$schema": _SCHEMA_URI,
    "type": "object",
    "additionalProperties": False,
    "required": ["category", "severity", "summary"],
    "properties": {
        "category": {
            "type": "string",
            "enum": [
                "bug",
                "unclear_contract",
                "missing_capability",
                "inefficient_scenario",
                "wrong_boundary",
                "other",
            ],
        },
        "severity": {"type": "string", "enum": ["low", "medium", "high", "critical"]},
        "summary": {"type": "string", "minLength": 1, "maxLength": 1000},
        "scenario_id": {"type": "string", "pattern": "^[a-z][a-z0-9_-]{1,47}$"},
        "tool_name": {"type": "string", "pattern": "^[a-z][a-z0-9_]{1,47}$"},
        "correlation_id": {"type": "string", "minLength": 1, "maxLength": 128},
        "input_excerpt": {"type": "string", "maxLength": 500},
    },
}


def _phase_schema(capability: Capability, phase: str) -> dict[str, Any]:
    if phase == "plan":
        base = capability.tool_input_schema()
        schema: dict[str, Any] = {
            "$schema": _SCHEMA_URI,
            "type": "object",
            "additionalProperties": False,
            "properties": dict(base.get("properties") or {}),
        }
        props = schema["properties"]
        if "idempotency_key" not in props:
            props["idempotency_key"] = {
                "type": "string",
                "pattern": "^[A-Za-z0-9._:-]{8,128}$",
            }
        required = list(base.get("required") or [])
        if required:
            schema["required"] = required
        return schema
    if phase == "apply":
        return {
            "$schema": _SCHEMA_URI,
            "type": "object",
            "additionalProperties": False,
            "required": ["plan_id", "expected_revision", "document_sha256", "idempotency_key"],
            "properties": {
                "plan_id": {"type": "string", "pattern": "^plan_[A-Za-z0-9._:-]{8,120}$"},
                **(
                    {
                        "confirm_plan_id": {
                            "type": "string",
                            "maxLength": 125,
                            "description": "After approval, repeat the reviewed plan_id here.",
                        }
                    }
                    if capability.requires_confirmation
                    else {}
                ),
                "expected_revision": {"type": "integer", "minimum": 0},
                "document_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                "idempotency_key": {"type": "string", "pattern": "^[A-Za-z0-9._:-]{8,128}$"},
            },
        }
    if phase == "verify":
        return {
            "$schema": _SCHEMA_URI,
            "type": "object",
            "additionalProperties": False,
            "required": ["plan_id"],
            "properties": {
                "plan_id": {"type": "string", "pattern": "^plan_[A-Za-z0-9._:-]{8,120}$"},
            },
        }
    return {
        "$schema": _SCHEMA_URI,
        "type": "object",
        "additionalProperties": False,
        "required": ["plan_id", "expected_revision"],
        "properties": {
            "plan_id": {"type": "string", "pattern": "^plan_[A-Za-z0-9._:-]{8,120}$"},
            "expected_revision": {"type": "integer", "minimum": 0},
        },
    }


def _phase_tool_descriptor(capability: Capability, phase: str) -> dict[str, Any]:
    annotations = capability.to_annotations()
    if phase == "plan":
        description = (
            f"Create a validated, non-mutating plan for {capability.name}: {capability.intent}"
        )
        tool_annotations = {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        }
    elif phase == "apply":
        description = (
            f"Apply a validated plan for {capability.name}. Requires plan_handle fields; "
            "repeating the same idempotency_key returns the stored result without re-applying."
        )
        tool_annotations = {
            "readOnlyHint": False,
            "destructiveHint": annotations["destructiveHint"],
            "idempotentHint": True,
            "openWorldHint": False,
        }
    elif phase == "verify":
        description = f"Verify deterministic post-conditions for an applied {capability.name} plan."
        tool_annotations = {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        }
    else:
        description = f"Rollback an applied {capability.name} plan to its captured snapshot."
        tool_annotations = {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        }
    return {
        "name": f"{phase}_{capability.name}",
        "description": description,
        "inputSchema": _phase_schema(capability, phase),
        "annotations": tool_annotations,
    }


def _builtin_tool_descriptors() -> list[dict[str, Any]]:
    return [
        {
            "name": TOOL_DISCOVER,
            "description": (
                "Discover product value, scenarios (supported, gated, unsupported), capabilities, "
                "caller constraints, verification and feedback. See tools/list for schemas."
            ),
            "inputSchema": copy.deepcopy(TOOL_DISCOVER_SCHEMA),
            "annotations": {
                "readOnlyHint": True,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": False,
            },
        },
        {
            "name": TOOL_SCENARIO_DETAIL,
            "description": (
                "Lazily load preconditions, required inputs, acceptance criteria, examples and "
                "counterexamples for one scenario."
            ),
            "inputSchema": copy.deepcopy(TOOL_SCENARIO_DETAIL_SCHEMA),
            "annotations": {
                "readOnlyHint": True,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": False,
            },
        },
        {
            "name": TOOL_REPORT_FEEDBACK,
            "description": (
                "Report feedback about a contract, boundary, missing capability or inefficient "
                "scenario. Text is redacted before local persistence; no external transmission."
            ),
            "inputSchema": copy.deepcopy(TOOL_REPORT_FEEDBACK_SCHEMA),
            "annotations": {
                "readOnlyHint": False,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": False,
            },
        },
    ]


def _brief_detail(detail: dict[str, Any], capabilities: list[dict[str, Any]]) -> dict[str, Any]:
    """Keep operational guidance and examples usable on this surface."""
    result = {
        key: detail[key]
        for key in (
            "id",
            "status",
            "reason",
            "status_reason",
            "required_flags",
            "required_permissions",
        )
        if detail.get(key)
    }
    if capabilities:
        result["capability_refs"] = [c["name"] for c in capabilities]
    for group in ("examples", "counterexamples"):
        visible = [e for e in detail[group] if not e.get("illustrative_only")]
        if visible:
            result[group] = visible
    steps = (detail.get("guidance") or {}).get("steps", [])
    if steps:
        result["guidance"] = {
            "steps": [
                {k: step[k] for k in ("action", "checks", "branches", "recovery") if step.get(k)}
                for step in steps
            ]
        }
    return result


class McpServer:
    """MCP server exposing AgentX discovery, product tools, resources and prompts."""

    def __init__(
        self,
        app: AgentXApp,
        *,
        default_caller: CallerContext | None = None,
        caller_resolver: Callable[[], CallerContext] | None = None,
        feedback_permission: str | None = None,
        max_feedback_bytes: int = 8192,
        exposed_capabilities: Collection[str] | None = None,
    ) -> None:
        self.app = app
        self.exposed_capabilities = (
            None if exposed_capabilities is None else frozenset(exposed_capabilities)
        )
        self.default_caller = default_caller or app.default_caller
        self.caller_resolver = caller_resolver
        if feedback_permission is None:
            feedback_permission = app.feedback_permission
        if max_feedback_bytes < 1 or (
            feedback_permission is not None and not feedback_permission.strip()
        ):
            raise ValueError("Invalid feedback limits or permission")
        self.max_feedback_bytes = max_feedback_bytes
        self.feedback_permission = feedback_permission
        self.feedback_capability = Capability(
            TOOL_REPORT_FEEDBACK,
            "Report feedback",
            app.feedback_router.report,
            permission=feedback_permission,
            public_read_only=False,
        )

    def _feedback_allowed(self, caller: CallerContext) -> bool:
        return self.app.policy.authorize(caller, self.feedback_capability, {}).allowed

    def _trusted_caller(self) -> CallerContext:
        # A transport may bind an authenticated principal via a context variable.
        # Neither the callback nor the fallback receives client metadata.
        caller = self.caller_resolver() if self.caller_resolver else self.default_caller
        if not isinstance(caller, CallerContext):
            raise TypeError("Expected an authenticated CallerContext")
        return self.app.policy.resolve_caller(caller)

    def _with_correlation(self, caller: CallerContext) -> CallerContext:
        if caller.correlation_id:
            return caller
        return CallerContext(
            subject=caller.subject,
            roles=caller.roles,
            permissions=caller.permissions,
            feature_flags=caller.feature_flags,
            correlation_id="corr_" + uuid.uuid4().hex[:16],
        )

    def _authorize(
        self,
        capability: Capability,
        caller: CallerContext,
        arguments: Mapping[str, Any],
    ) -> None:
        decision = self.app.policy.authorize(caller, capability, arguments)
        if not decision.allowed:
            raise AgentXError(
                make_problem(
                    code="E_PERMISSION_DENIED",
                    title="Permission denied",
                    status=403,
                    detail=f"Caller is not allowed to use capability '{capability.name}'.",
                    retryable=False,
                    recovery_hints=[
                        "Use a caller role or permission that grants access to this capability.",
                        "Call agentx_discover with this caller to see allowed scenarios.",
                    ],
                    correlation_id=caller.correlation_id,
                )
            )

    @staticmethod
    def _validate_arguments(
        schema: Mapping[str, Any],
        arguments: Mapping[str, Any],
        caller: CallerContext,
    ) -> None:
        envelope = validate_document(arguments, schema)
        if envelope.errors:
            raise AgentXError(validation_problem(envelope, correlation_id=caller.correlation_id))

    @staticmethod
    def _invoke_handler(handler: Callable[..., Any], arguments: Mapping[str, Any]) -> Any:
        async def _await(awaitable: Any) -> Any:
            return await awaitable

        try:
            result = handler(**arguments)
            if inspect.isawaitable(result):
                result = asyncio.run(_await(result))
        except AgentXError:
            raise
        except TypeError as exc:
            raise AgentXError(
                make_problem(
                    code="E_INVALID_ARGUMENTS",
                    title="Invalid capability arguments",
                    status=422,
                    detail="Capability handler rejected the provided arguments.",
                    retryable=False,
                    recovery_hints=["Call tools/list and match the capability inputSchema."],
                )
            ) from exc
        except ValueError as exc:
            raise AgentXError(
                make_problem(
                    code="E_DOMAIN_REJECTED",
                    title="Request rejected",
                    status=422,
                    detail=str(exc) or "The capability rejected the request.",
                    retryable=False,
                    recovery_hints=["Inspect inputSchema and correct the arguments."],
                )
            ) from exc
        return result

    # ------------------------------------------------------------------ initialize
    def _initialize(self, params: Mapping[str, Any], caller: CallerContext) -> dict[str, Any]:
        requested = params.get("protocolVersion")
        if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS:
            protocol_version = requested
        else:
            protocol_version = MCP_PROTOCOL_VERSION
        return {
            "protocolVersion": protocol_version,
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"subscribe": False, "listChanged": False},
                "prompts": {"listChanged": False},
            },
            "serverInfo": {"name": self.app.name, "version": self.app.version},
            "instructions": self.app.instructions(caller),
        }

    # ---------------------------------------------------------------------- tools
    def _exposed(self, name: str) -> bool:
        return self.exposed_capabilities is None or name in self.exposed_capabilities

    def _capability_tools(self, caller: CallerContext) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        for capability in self.app.capabilities.all(include_disabled=False):
            if not self._exposed(capability.name):
                continue
            decision = self.app.policy.authorize(caller, capability, {})
            if not decision.allowed:
                continue
            if capability.mutating:
                for phase in LIFECYCLE_PHASES:
                    tools.append(_phase_tool_descriptor(capability, phase))
            else:
                tools.append(capability.to_tool_descriptor())
        return tools

    def _tools(self, caller: CallerContext) -> list[dict[str, Any]]:
        tools = self._capability_tools(caller)
        for tool in _builtin_tool_descriptors():
            if tool["name"] == TOOL_DISCOVER and self.exposed_capabilities is not None:
                tool["inputSchema"] = {
                    "type": "object",
                    "properties": {
                        "mode": {"enum": ["brief", "compact", "full"]},
                        "scenario_id": {"type": "string"},
                    },
                    "additionalProperties": False,
                }
            if (
                tool["name"] != TOOL_REPORT_FEEDBACK
                or self._feedback_allowed(caller)
            ):
                tools.append(tool)
        tools.sort(key=lambda item: str(item["name"]))
        return tools

    def _format_tool_result(self, payload: Mapping[str, Any], *, is_error: bool) -> dict[str, Any]:
        text = json.dumps(dict(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return {
            "content": [{"type": "text", "text": text}],
            "structuredContent": dict(payload),
            "isError": bool(is_error),
        }

    def _catalog(
        self, caller: CallerContext, *, include_unavailable: bool = True, tag: str | None = None
    ) -> dict[str, Any]:
        catalog = self.app.catalog(caller, include_unavailable=include_unavailable, tag=tag)
        if not self._feedback_allowed(caller):
            catalog["feedback"]["enabled"] = False
        return catalog

    def _discover(self, arguments: dict[str, Any], caller: CallerContext) -> dict[str, Any]:
        self._validate_arguments(TOOL_DISCOVER_SCHEMA, arguments, caller)
        catalog = self._catalog(
            caller,
            include_unavailable=arguments.get("include_unavailable", True),
            tag=arguments.get("tag"),
        )
        brief = arguments.get("mode") == "brief"
        projection: dict[str, Any] = {}
        if brief or self.exposed_capabilities is not None:
            visible = [
                cap
                for cap in catalog["capabilities"]
                if self._exposed(cap["name"]) and cap["status"] == "supported"
            ]
            catalog["capabilities"] = visible
            names = {cap["name"] for cap in visible}
            projection["callable_tools"] = sorted(t["name"] for t in self._capability_tools(caller))
            # Apply the legacy index byte budget after projection, never before.
            catalog.pop("capability_index", None)
            if names and "scenario_id" not in arguments and arguments.get("mode", "full") == "full":
                registry = CapabilityRegistry()
                for capability in self.app.capabilities.all(include_disabled=False):
                    if capability.name in names:
                        registry.register(capability)
                catalog["capability_index"] = registry.build_capability_index(
                    product=self.app.name, surface=self.app.surface
                )
        scenario_id = arguments.get("scenario_id")
        if brief and scenario_id is None:
            return {
                "ok": True,
                "product": catalog["product"],
                **projection,
                "policies": catalog["constraints"]["policies"],
                "scenarios": [
                    {"id": row["id"], "status": row["status"]} for row in catalog["scenarios"]
                ],
            }
        if scenario_id is None and arguments.get("mode") != "compact":
            return {"ok": True, **catalog, **projection}

        result = {key: catalog[key] for key in ("product", "value", "constraints")}
        result.update(projection)
        verification = catalog["verification"]
        scenarios = catalog["scenarios"]
        if scenario_id is None:
            return {
                "ok": True,
                **result,
                "verification": {"status": verification["status"]} if verification else None,
                "scenarios": [
                    {
                        "id": row["id"],
                        "title": row["title"],
                        "summary": textwrap.shorten(
                            f"{row['status']}: {row['human_value']}", width=88, placeholder="..."
                        ),
                    }
                    for row in scenarios
                ],
            }

        # Scope both lookup and recovery to the caller's filtered catalog.
        ids = [row["id"] for row in scenarios]
        if scenario_id not in ids:
            problem = make_problem(
                code="UNKNOWN_SCENARIO",
                title="Unknown scenario",
                status=404,
                detail="Choose a scenario from the filtered catalog.",
                correlation_id=caller.correlation_id,
            )
            return {"ok": False, **problem.to_dict(), **projection, "available_scenario_ids": ids}

        app = self.app
        detail = app.scenarios.detail(scenario_id, app.capabilities, app.policy, caller)
        if projection:
            for group in ("examples", "counterexamples"):
                for example in detail[group]:
                    tool = example["input"].get("tool")
                    if tool is not None and tool not in projection["callable_tools"]:
                        example["illustrative_only"] = True
            result = {"product": catalog["product"], **projection}
            if verification:
                verification = {"status": verification["status"]}
        capabilities = [
            c for c in catalog["capabilities"] if c["name"] in detail["capability_refs"]
        ]
        if brief:
            return {
                "ok": True,
                **result,
                "scenarios": [_brief_detail(detail, capabilities)],
                "capabilities": capabilities,
            }
        if verification and "comparisons" in verification:
            verification = {
                **verification,
                "comparisons": [
                    c for c in verification["comparisons"] if c["scenario"] == scenario_id
                ],
            }
        return {
            "ok": True,
            **result,
            "scenarios": [detail],
            "capabilities": capabilities,
            "verification": verification,
        }

    def _call_tool_impl(
        self,
        name: str,
        arguments: dict[str, Any],
        caller: CallerContext,
    ) -> dict[str, Any]:
        app = self.app
        if name == TOOL_DISCOVER:
            return self._discover(arguments, caller)
        if name == TOOL_SCENARIO_DETAIL:
            self._validate_arguments(TOOL_SCENARIO_DETAIL_SCHEMA, arguments, caller)
            scenario_id = str(arguments["scenario_id"])
            if app.scenarios.get(scenario_id) is None:
                raise AgentXError(
                    make_problem(
                        code="E_SCENARIO_NOT_FOUND",
                        title="Scenario not found",
                        status=404,
                        detail=f"Scenario '{scenario_id}' is not registered.",
                        retryable=False,
                        recovery_hints=["Call agentx_discover to list registered scenario ids."],
                        correlation_id=caller.correlation_id,
                    )
                )
            detail = app.scenarios.detail(scenario_id, app.capabilities, app.policy, caller)
            return {"ok": True, **detail}
        if name == TOOL_REPORT_FEEDBACK:
            if not self._feedback_allowed(caller):
                self._authorize(self.feedback_capability, caller, arguments)
            if len(canonical_json(arguments).encode("utf-8")) > self.max_feedback_bytes:
                raise AgentXError(
                    make_problem(
                        code="E_FEEDBACK_TOO_LARGE",
                        title="Feedback too large",
                        status=413,
                        detail="Feedback exceeds the server byte limit.",
                        recovery_hints=["Shorten the summary and excerpt."],
                    )
                )
            self._validate_arguments(TOOL_REPORT_FEEDBACK_SCHEMA, arguments, caller)
            receipt = app.feedback_router.report(arguments, correlation_id=caller.correlation_id)
            return {"ok": True, **receipt.to_dict()}
        capability = app.capabilities.get(name)
        if capability is not None and self._exposed(name):
            if not capability.enabled:
                raise AgentXError(
                    make_problem(
                        code="E_CAPABILITY_DISABLED",
                        title="Capability is disabled",
                        status=404,
                        detail=f"Capability '{capability.name}' is currently disabled.",
                        retryable=False,
                        recovery_hints=[
                            "Call agentx_discover to see currently available scenarios."
                        ],
                        correlation_id=caller.correlation_id,
                    )
                )
            if capability.mutating:
                raise AgentXError(
                    make_problem(
                        code="E_PLAN_REQUIRED",
                        title="Plan required before mutation",
                        status=422,
                        detail=(
                            f"Capability '{capability.name}' is mutating; use the lifecycle phase "
                            "tools instead of calling it directly."
                        ),
                        retryable=False,
                        recovery_hints=[
                            f"Call plan_{capability.name} first.",
                            f"Then call apply_{capability.name} with the returned plan_handle.",
                        ],
                        correlation_id=caller.correlation_id,
                    )
                )
            self._authorize(capability, caller, arguments)
            self._validate_arguments(capability.tool_input_schema(), arguments, caller)
            result = self._invoke_handler(capability.handler, arguments)
            if capability.output_schema is not None:
                output_envelope = validate_document(
                    result,
                    capability.output_schema,
                    code="E_OUTPUT_VALIDATION_FAILED",
                    message="Capability output violated its schema.",
                )
                if output_envelope.errors:
                    raise AgentXError(
                        ProblemDetail.from_envelope(
                            output_envelope,
                            status=500,
                            correlation_id=caller.correlation_id,
                            title="Capability output invalid",
                            recovery_hints=["Product handler output does not match outputSchema."],
                        )
                    )
            return {
                "ok": True,
                "capability": capability.name,
                "provenance": app.provenance,
                "data": result,
            }
        for phase in LIFECYCLE_PHASES:
            prefix = f"{phase}_"
            if not name.startswith(prefix):
                continue
            cap_name = name[len(prefix) :]
            phase_cap = app.capabilities.get(cap_name)
            if phase_cap is None or not phase_cap.mutating or not self._exposed(cap_name):
                continue
            if not phase_cap.enabled:
                raise AgentXError(
                    make_problem(
                        code="E_CAPABILITY_DISABLED",
                        title="Capability is disabled",
                        status=404,
                        detail=f"Capability '{phase_cap.name}' is currently disabled.",
                        retryable=False,
                        recovery_hints=[
                            "Call agentx_discover to see currently available scenarios."
                        ],
                        correlation_id=caller.correlation_id,
                    )
                )
            self._authorize(phase_cap, caller, arguments)
            self._validate_arguments(_phase_schema(phase_cap, phase), arguments, caller)
            if app.lifecycle is None:
                raise AgentXError(
                    make_problem(
                        code="E_LIFECYCLE_NOT_CONFIGURED",
                        title="Mutation lifecycle not configured",
                        status=500,
                        detail="This server has no MutationLifecycle attached.",
                        retryable=False,
                        recovery_hints=["Attach a lifecycle driver on the server."],
                        correlation_id=caller.correlation_id,
                    )
                )
            lifecycle_result = app.lifecycle.execute_phase(phase, phase_cap.name, arguments, caller)
            if lifecycle_result.status != "ok":
                envelope = lifecycle_result.error or ErrorEnvelope.from_items(
                    "E_LIFECYCLE_ERROR",
                    "Lifecycle phase did not complete.",
                    [],
                    retryable=False,
                )
                problem = ProblemDetail.from_envelope(
                    envelope,
                    status=422,
                    correlation_id=caller.correlation_id,
                    title="Lifecycle phase did not complete",
                    recovery_hints=[
                        "Inspect lifecycle.error and lifecycle.verify_report for details."
                    ],
                )
                error = AgentXError(problem)
                error.lifecycle_payload = {
                    "phase": phase,
                    "capability": phase_cap.name,
                    "lifecycle": lifecycle_result.to_dict(),
                    "idempotent_replay": bool(lifecycle_result.replayed),
                }
                raise error
            payload: dict[str, Any] = {
                "ok": True,
                "phase": phase,
                "capability": phase_cap.name,
                "lifecycle": lifecycle_result.to_dict(),
                "idempotent_replay": bool(lifecycle_result.replayed),
            }
            if lifecycle_result.data is not None:
                payload["data"] = lifecycle_result.data
            return payload
        raise AgentXError(
            make_problem(
                code="E_TOOL_NOT_FOUND",
                title="Tool not found",
                status=404,
                detail=f"Tool '{name}' is not available on this server.",
                retryable=False,
                recovery_hints=[
                    "Call tools/list to inspect available tools.",
                    "Call agentx_discover to inspect available scenarios.",
                ],
                correlation_id=caller.correlation_id,
            )
        )

    def _tools_call(self, params: Mapping[str, Any], caller: CallerContext) -> dict[str, Any]:
        caller = self._with_correlation(caller)
        name = params.get("name")
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(name, str) or not name:
            raise AgentXError(
                make_problem(
                    code="E_INVALID_PARAMS",
                    title="Invalid params",
                    status=400,
                    detail="tools/call requires a non-empty tool name.",
                    retryable=False,
                    correlation_id=caller.correlation_id,
                )
            )
        if not isinstance(arguments, Mapping):
            raise AgentXError(
                make_problem(
                    code="E_INVALID_PARAMS",
                    title="Invalid params",
                    status=400,
                    detail="tools/call arguments must be an object.",
                    retryable=False,
                    correlation_id=caller.correlation_id,
                )
            )
        try:
            payload = self._call_tool_impl(name, dict(arguments), caller)
            return self._format_tool_result(payload, is_error=payload.get("ok") is False)
        except AgentXError as exc:
            problem = exc.problem
            if not problem.correlation_id:
                problem.correlation_id = caller.correlation_id
            error_payload = exc.to_dict()
            if isinstance(exc.lifecycle_payload, Mapping):
                error_payload.update(exc.lifecycle_payload)
            return self._format_tool_result(error_payload, is_error=True)
        except Exception:
            problem = make_problem(
                code="E_INTERNAL_ERROR",
                title="Internal error",
                status=500,
                detail="The server failed to process the tool call.",
                retryable=False,
                recovery_hints=["Call agentx_discover to inspect available scenarios."],
                correlation_id=caller.correlation_id,
            )
            return self._format_tool_result(problem.to_dict(), is_error=True)

    # ------------------------------------------------------------------ resources
    def _resource_list(self) -> list[dict[str, Any]]:
        resources: list[dict[str, Any]] = [
            {
                "uri": RESOURCE_SCENARIOS,
                "name": "AgentX scenario catalog",
                "description": (
                    "Compact JSON catalog of value scenarios with dynamic status and reasons."
                ),
                "mimeType": "application/json",
            }
        ]
        for scenario in self.app.scenarios.all():
            resources.append(
                {
                    "uri": f"{RESOURCE_SCENARIO_PREFIX}{scenario.id}",
                    "name": f"Scenario {scenario.id}",
                    "description": scenario.title,
                    "mimeType": "application/json",
                }
            )
            resources.append(
                {
                    "uri": f"{RESOURCE_EXAMPLES_PREFIX}{scenario.id}",
                    "name": f"Examples for {scenario.id}",
                    "description": (f"Examples and counterexamples for scenario '{scenario.id}'."),
                    "mimeType": "application/json",
                }
            )
        return resources

    def _resources_read(self, uri: str, caller: CallerContext) -> dict[str, Any]:
        app = self.app
        if uri == RESOURCE_SCENARIOS:
            payload: dict[str, Any] = self._catalog(caller)
        elif uri.startswith(RESOURCE_SCENARIO_PREFIX):
            scenario_id = uri[len(RESOURCE_SCENARIO_PREFIX) :]
            scenario = app.scenarios.get(scenario_id)
            if scenario is None or "/" in scenario_id:
                raise AgentXError(
                    make_problem(
                        code="E_SCENARIO_NOT_FOUND",
                        title="Scenario not found",
                        status=404,
                        detail=f"Scenario '{scenario_id}' is not registered.",
                        retryable=False,
                        recovery_hints=["Read agentx://scenarios to list scenario ids."],
                        correlation_id=caller.correlation_id,
                    )
                )
            payload = app.scenarios.detail(scenario_id, app.capabilities, app.policy, caller)
        elif uri.startswith(RESOURCE_EXAMPLES_PREFIX):
            scenario_id = uri[len(RESOURCE_EXAMPLES_PREFIX) :]
            scenario = app.scenarios.get(scenario_id)
            if scenario is None or "/" in scenario_id:
                raise AgentXError(
                    make_problem(
                        code="E_SCENARIO_NOT_FOUND",
                        title="Scenario not found",
                        status=404,
                        detail=f"Scenario '{scenario_id}' is not registered.",
                        retryable=False,
                        recovery_hints=["Read agentx://scenarios to list scenario ids."],
                        correlation_id=caller.correlation_id,
                    )
                )
            payload = app.scenarios.examples(scenario_id, app.capabilities, app.policy, caller)
        else:
            raise AgentXError(
                make_problem(
                    code="E_RESOURCE_NOT_FOUND",
                    title="Resource not found",
                    status=404,
                    detail=f"Resource '{uri}' is not available.",
                    retryable=False,
                    recovery_hints=["Call resources/list to inspect available resources."],
                    correlation_id=caller.correlation_id,
                )
            )
        return {
            "contents": [
                {
                    "uri": uri,
                    "mimeType": "application/json",
                    "text": canonical_json(payload),
                }
            ]
        }

    # -------------------------------------------------------------------- prompts
    def _prompts(self, caller: CallerContext) -> list[dict[str, Any]]:
        app = self.app
        prompts: list[dict[str, Any]] = []
        for resolution in app.scenarios.resolve_all(app.capabilities, app.policy, caller):
            if resolution.status != "supported":
                continue
            prompts.append(
                {
                    "name": f"{PROMPT_PREFIX}{resolution.scenario.id}",
                    "description": resolution.scenario.human_value,
                    "arguments": [
                        {
                            "name": "context",
                            "description": "Optional caller context or constraints.",
                            "required": False,
                        }
                    ],
                }
            )
        return prompts

    def _prompts_get(
        self,
        name: str,
        arguments: Mapping[str, Any],
        caller: CallerContext,
    ) -> dict[str, Any]:
        app = self.app
        if not name.startswith(PROMPT_PREFIX):
            raise AgentXError(
                make_problem(
                    code="E_PROMPT_NOT_FOUND",
                    title="Prompt not found",
                    status=404,
                    detail=f"Prompt '{name}' is not available.",
                    retryable=False,
                    recovery_hints=["Call prompts/list to inspect available prompts."],
                    correlation_id=caller.correlation_id,
                )
            )
        scenario_id = name[len(PROMPT_PREFIX) :]
        if app.scenarios.get(scenario_id) is None:
            raise AgentXError(
                make_problem(
                    code="E_PROMPT_NOT_FOUND",
                    title="Prompt not found",
                    status=404,
                    detail=f"Prompt '{name}' is not available.",
                    retryable=False,
                    recovery_hints=["Call prompts/list to inspect available prompts."],
                    correlation_id=caller.correlation_id,
                )
            )
        resolution = app.scenarios.resolve(scenario_id, app.capabilities, app.policy, caller)
        if resolution.status != "supported":
            raise AgentXError(
                make_problem(
                    code="E_PROMPT_NOT_FOUND",
                    title="Prompt not found",
                    status=404,
                    detail=f"Scenario '{scenario_id}' is not currently available for this caller.",
                    retryable=False,
                    recovery_hints=["Call agentx_discover to see currently available scenarios."],
                    correlation_id=caller.correlation_id,
                )
            )
        scenario = resolution.scenario
        lines = [
            f"Scenario: {scenario.id}",
            f"Title: {scenario.title}",
            f"Value: {scenario.human_value}",
            "",
            "Preconditions: " + (", ".join(scenario.preconditions) or "none"),
            "Required inputs: " + (", ".join(scenario.required_inputs) or "none"),
            "Capability refs: " + (", ".join(scenario.capability_refs) or "none"),
            "",
            "Acceptance criteria:",
        ]
        lines.extend(f"- {item}" for item in scenario.acceptance_criteria)
        if scenario.examples:
            lines.append("")
            lines.append("Examples:")
            lines.append(canonical_json([item.to_dict() for item in scenario.examples]))
        if scenario.counterexamples:
            lines.append("")
            lines.append("Counterexamples:")
            lines.append(canonical_json([item.to_dict() for item in scenario.counterexamples]))
        lines.append("")
        lines.append(
            "Free composition: choose the available tools yourself; no fixed workflow is required."
        )
        context = arguments.get("context")
        if isinstance(context, str) and context.strip():
            lines.append("Context: " + context.strip()[:500])
        return {
            "description": scenario.human_value,
            "messages": [
                {
                    "role": "user",
                    "content": {"type": "text", "text": "\n".join(lines)[:8000]},
                }
            ],
        }

    # ------------------------------------------------------------------- dispatch
    def _dispatch(self, method: str, params: Mapping[str, Any]) -> dict[str, Any]:
        caller = self._trusted_caller()
        if method == METHOD_INITIALIZE:
            return self._initialize(params, caller)
        if method == METHOD_PING:
            return {}
        if method == METHOD_TOOLS_LIST:
            return {"tools": self._tools(caller)}
        if method == METHOD_TOOLS_CALL:
            return self._tools_call(params, caller)
        if method == METHOD_RESOURCES_LIST:
            return {"resources": self._resource_list()}
        if method == METHOD_RESOURCES_READ:
            uri = params.get("uri")
            if not isinstance(uri, str) or not uri:
                raise AgentXError(
                    make_problem(
                        code="E_INVALID_PARAMS",
                        title="Invalid params",
                        status=400,
                        detail="resources/read requires a string uri.",
                        retryable=False,
                        correlation_id=caller.correlation_id,
                    )
                )
            return self._resources_read(uri, caller)
        if method == METHOD_PROMPTS_LIST:
            return {"prompts": self._prompts(caller)}
        if method == METHOD_PROMPTS_GET:
            name = params.get("name")
            arguments = params.get("arguments") or {}
            if not isinstance(name, str) or not name:
                raise AgentXError(
                    make_problem(
                        code="E_INVALID_PARAMS",
                        title="Invalid params",
                        status=400,
                        detail="prompts/get requires a string name.",
                        retryable=False,
                        correlation_id=caller.correlation_id,
                    )
                )
            if not isinstance(arguments, Mapping):
                arguments = {}
            return self._prompts_get(name, arguments, caller)
        raise AgentXError(
            make_problem(
                code="E_METHOD_NOT_FOUND",
                title="Method not found",
                status=404,
                detail=f"Method '{method}' is not supported.",
                retryable=False,
                recovery_hints=[
                    "Supported methods: initialize, ping, tools/list, tools/call, "
                    "resources/list, resources/read, prompts/list, prompts/get."
                ],
                correlation_id=caller.correlation_id,
            )
        )

    @staticmethod
    def _rpc_error_code(problem: ProblemDetail) -> int:
        if problem.status >= 500:
            return INTERNAL_ERROR
        return INVALID_PARAMS

    def handle_message(self, message: Mapping[str, Any]) -> dict[str, Any] | None:
        if not isinstance(message, Mapping):
            return error_response(None, INVALID_REQUEST, "Invalid Request")
        request_id = message.get("id")
        if message.get("jsonrpc") != JSONRPC_VERSION:
            return error_response(request_id, INVALID_REQUEST, "Invalid Request")
        method = message.get("method")
        if not isinstance(method, str) or not method:
            return error_response(request_id, INVALID_REQUEST, "Invalid Request")
        params = message.get("params")
        if params is None:
            params = {}
        if not isinstance(params, Mapping):
            return error_response(request_id, INVALID_PARAMS, "Invalid params")
        if "id" not in message:
            if method in {NOTIFICATION_INITIALIZED, NOTIFICATION_CANCELLED}:
                return None
            return None
        try:
            result = self._dispatch(method, dict(params))
        except AgentXError as exc:
            return error_response(
                request_id,
                self._rpc_error_code(exc.problem),
                exc.problem.title,
                data=exc.to_dict(),
            )
        except Exception:
            return error_response(request_id, INTERNAL_ERROR, "Internal error")
        return success_response(request_id, result)

    @staticmethod
    def _encode(response: Mapping[str, Any] | None) -> str | None:
        if response is None:
            return None
        return json.dumps(response, ensure_ascii=False, separators=(",", ":"))

    def handle_raw_line(self, line: str | bytes) -> str | None:
        message, error = parse_json_line(line)
        if error is not None:
            return self._encode(error)
        assert message is not None
        return self._encode(self.handle_message(message))

    def serve_stdio(self, stdin: Any = None, stdout: Any = None) -> int:
        """Run a newline-delimited JSON-RPC stdio loop until EOF."""
        input_stream = stdin if stdin is not None else sys.stdin.buffer
        output_stream = stdout if stdout is not None else sys.stdout.buffer
        limit = 1024 * 1024
        while raw_line := input_stream.readline(limit + 1):
            if len(raw_line) > limit or (
                isinstance(raw_line, str) and len(raw_line.encode("utf-8")) > limit
            ):
                newline: Any = b"\n" if isinstance(raw_line, bytes) else "\n"
                while raw_line and not raw_line.endswith(newline):
                    raw_line = input_stream.readline(limit + 1)
                encoded = self._encode(error_response(None, INVALID_REQUEST, "Frame too large"))
            elif not raw_line.strip():
                continue
            else:
                encoded = self.handle_raw_line(raw_line)
            if encoded is None:
                continue
            output_stream.write((encoded + "\n").encode("utf-8"))
            output_stream.flush()
        return 0
