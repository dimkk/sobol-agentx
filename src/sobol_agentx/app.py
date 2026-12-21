"""AgentXApp: single product assembly point for the LLM-facing surface."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from .capabilities import (
    PRODUCT_NAME_RE,
    AuthPolicy,
    CallerContext,
    Capability,
    CapabilityRegistry,
)
from .errors import AgentXError, ErrorEnvelope, ErrorItem, ProblemDetail, make_problem
from .feedback import CATEGORIES, FeedbackRouter, FeedbackSink
from .graphql import GraphQLAdapter
from .lifecycle import (
    BudgetGuard,
    InMemoryPlanStore,
    MutationDriver,
    MutationLifecycle,
)
from .metrics import MetricsCollector
from .product import ProductValue, ProductVerification
from .scenarios import Scenario, ScenarioRegistry

_SCHEMA_URI = "https://json-schema.org/draft/2020-12/schema"
_VALID_PROVENANCE = frozenset(
    {
        "LIVE",
        "DEGRADED_UNKNOWN",
        "DETERMINISTIC_SANDBOX",
        "PACKAGE_REHEARSAL",
        "CONTROL_READ_ONLY",
        "CONTRACT_SNAPSHOT",
        "RECORDED_REPLAY",
    }
)

GRAPHQL_INTROSPECT_SCHEMA: dict[str, Any] = {
    "$schema": _SCHEMA_URI,
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "type_name": {"type": "string", "minLength": 1, "maxLength": 128},
    },
}

GRAPHQL_SEARCH_SCHEMA: dict[str, Any] = {
    "$schema": _SCHEMA_URI,
    "type": "object",
    "additionalProperties": False,
    "required": ["query"],
    "properties": {
        "query": {"type": "string", "minLength": 1, "maxLength": 200},
        "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
    },
}

GRAPHQL_DOCUMENT_SCHEMA: dict[str, Any] = {
    "$schema": _SCHEMA_URI,
    "type": "object",
    "additionalProperties": False,
    "required": ["document"],
    "properties": {
        "document": {"type": "string", "minLength": 1, "maxLength": 20000},
        "operation_name": {"type": "string", "minLength": 1, "maxLength": 128},
        "variables": {
            "type": "object",
            "additionalProperties": True,
            "maxProperties": 32,
        },
    },
}


class AgentXApp:
    """Assemble scenarios, capabilities, GraphQL, lifecycle, feedback and MCP."""

    def __init__(
        self,
        *,
        name: str,
        version: str,
        summary: str,
        value: ProductValue | None = None,
        verification: ProductVerification | None = None,
        policies: Mapping[str, str] | None = None,
        feedback_sink: FeedbackSink | None = None,
        feedback_permission: str | None = None,
        default_caller: CallerContext | Mapping[str, Any] | None = None,
        auth_policy: AuthPolicy | None = None,
        instructions_budget: int = 2048,
        surface: str = "mcp",
        provenance: str = "LIVE",
        feedback_max_events: int = 20,
        feedback_window_s: float = 60.0,
    ) -> None:
        if not PRODUCT_NAME_RE.match(name):
            raise ValueError("name must match ^[a-z][a-z0-9-]{1,31}$: " + repr(name))
        if int(instructions_budget) < 128:
            raise ValueError("instructions_budget must be >= 128")
        if provenance not in _VALID_PROVENANCE:
            raise ValueError(f"Unsupported provenance: {provenance!r}")
        self.name = name
        self.version = str(version)
        self.summary = str(summary).strip()
        self.provenance = provenance
        if value is not None and not isinstance(value, ProductValue):
            raise ValueError("Expected ProductValue")
        if verification is not None and not isinstance(verification, ProductVerification):
            raise ValueError("Expected ProductVerification")
        self.value = value
        self.verification = verification
        self.policies = dict(policies or {})
        self.scenarios = ScenarioRegistry()
        self.capabilities = CapabilityRegistry()
        self.policy = auth_policy or AuthPolicy()
        self.default_caller = self.policy.resolve_caller(
            default_caller, default=CallerContext()
        )
        self.feedback_permission = feedback_permission
        self.feedback_router = FeedbackRouter(
            feedback_sink,
            product_version=self.version,
            max_events=feedback_max_events,
            window_s=feedback_window_s,
        )
        self.metrics = MetricsCollector()
        self.instructions_budget = int(instructions_budget)
        self.surface = surface
        self.graphql: GraphQLAdapter | None = None
        self.lifecycle: MutationLifecycle | None = None
        self._server: Any = None

    @property
    def feedback(self) -> FeedbackRouter:
        return self.feedback_router

    def register_capability(self, capability: Capability) -> Capability:
        return self.capabilities.register(capability)

    def register_scenario(self, scenario: Scenario) -> Scenario:
        return self.scenarios.register(scenario)

    def attach_graphql(
        self,
        adapter: GraphQLAdapter,
        *,
        register_tools: bool = True,
    ) -> GraphQLAdapter:
        self.graphql = adapter
        if not register_tools:
            return adapter

        def _introspect(**kwargs: Any) -> dict[str, Any]:
            return adapter.introspect(kwargs.get("type_name"))

        def _search(**kwargs: Any) -> dict[str, Any]:
            return adapter.search(kwargs["query"], kwargs.get("limit", 20))

        def _validate(**kwargs: Any) -> dict[str, Any]:
            return adapter.validate(
                kwargs["document"],
                kwargs.get("operation_name"),
                kwargs.get("variables"),
            )

        def _execute(**kwargs: Any) -> dict[str, Any]:
            return adapter.execute(
                kwargs["document"],
                kwargs.get("operation_name"),
                kwargs.get("variables"),
            )

        definitions: list[Capability] = [
            Capability(
                name="graphql_introspect",
                intent="Introspect GraphQL root fields and user-defined types.",
                handler=_introspect,
                kind="discover",
                mutating=False,
                public_read_only=True,
                idempotency="idempotent",
                risk_class="low",
                input_schema=GRAPHQL_INTROSPECT_SCHEMA,
                description=(
                    "Return a compact list of GraphQL root query fields and types, or the "
                    "detailed fields of one type."
                ),
            ),
            Capability(
                name="graphql_search",
                intent="Search GraphQL schema types, fields, arguments and descriptions.",
                handler=_search,
                kind="query",
                mutating=False,
                public_read_only=True,
                idempotency="idempotent",
                risk_class="low",
                input_schema=GRAPHQL_SEARCH_SCHEMA,
                description="Search the GraphQL schema by name or description keywords.",
            ),
            Capability(
                name="graphql_validate",
                intent="Validate a GraphQL document against policy and schema before execution.",
                handler=_validate,
                kind="validate",
                mutating=False,
                public_read_only=True,
                idempotency="idempotent",
                risk_class="low",
                input_schema=GRAPHQL_DOCUMENT_SCHEMA,
                description=(
                    "Validate a GraphQL document: syntax, schema, depth, aliases, allowlist "
                    "and mutation policy."
                ),
            ),
            Capability(
                name="graphql_execute",
                intent="Validate and execute a bounded GraphQL operation against the schema.",
                handler=_execute,
                kind="query",
                mutating=False,
                public_read_only=True,
                idempotency="idempotent",
                risk_class="low",
                input_schema=GRAPHQL_DOCUMENT_SCHEMA,
                description=(
                    "Validate first, then execute a read-only GraphQL operation and return "
                    "bounded JSON data."
                ),
            ),
        ]
        for definition in definitions:
            if self.capabilities.get(definition.name) is None:
                self.capabilities.register(definition)
        return adapter

    def attach_lifecycle(
        self,
        *,
        drivers: Mapping[str, MutationDriver] | None = None,
        store: InMemoryPlanStore | None = None,
        budget_factory: Callable[[], BudgetGuard] | None = None,
        plan_id_factory: Callable[[], str] | None = None,
        idempotency_key_factory: Callable[[], str] | None = None,
    ) -> MutationLifecycle:
        self.lifecycle = MutationLifecycle(
            capabilities=self.capabilities,
            policy=self.policy,
            store=store,
            drivers=drivers,
            budget_factory=budget_factory,
            plan_id_factory=plan_id_factory,
            idempotency_key_factory=idempotency_key_factory,
        )
        return self.lifecycle

    def build_capability_index(self, *, compact: bool = False) -> dict[str, Any] | None:
        """Emit v2 with product declarations, or compact v1 for legacy readers."""
        if not self.capabilities.all(include_disabled=False):
            return None
        return self.capabilities.build_capability_index(
            product=self.name,
            surface=self.surface,
            value=None if compact else self.value,
            verification=None if compact else self.verification,
        )

    def instructions(self, caller: CallerContext | Mapping[str, Any] | None = None) -> str:
        resolved = self.policy.resolve_caller(caller, default=self.default_caller)
        header = f"{self.name} {self.version}: {self.summary}"
        return self.scenarios.instructions(
            self.capabilities,
            self.policy,
            resolved,
            max_chars=self.instructions_budget,
            header=header,
        )

    def contract_summary(
        self,
        caller: CallerContext | Mapping[str, Any] | None = None,
        *,
        include_unavailable: bool = True,
        include_details: bool = False,
        tag: str | None = None,
    ) -> dict[str, Any]:
        """Six-part discovery. Join capabilities to tools/list and scenarios to detail by name/id."""
        from .mcp.protocol import LIFECYCLE_PHASES, TOOL_REPORT_FEEDBACK

        resolved = self.policy.resolve_caller(caller, default=self.default_caller)
        data = self.scenarios.catalog(
            self.capabilities,
            self.policy,
            resolved,
            include_unavailable=include_unavailable,
            tag=tag,
        )
        capabilities = []
        callable_by_cap: dict[str, list[str]] = {}
        for cap in self.capabilities.all():
            decision = self.policy.authorize(resolved, cap, {})
            status = "supported" if decision.allowed else "gated"
            if cap.enabled and decision.allowed:
                callable_by_cap[cap.name] = (
                    [f"{phase}_{cap.name}" for phase in LIFECYCLE_PHASES]
                    if cap.mutating
                    else [cap.name]
                )
            capabilities.append(
                {
                    **cap.to_tool_metadata(),
                    "read_only": not cap.mutating,
                    **({"public_read_only": True} if cap.public_read_only else {}),
                    "kind": cap.kind,
                    "permission": cap.permission,
                    "required_flags": list(cap.required_flags),
                    "status": status if cap.enabled else "unsupported",
                    "reason": decision.reason if cap.enabled else "disabled",
                }
            )
        scenarios = []
        for row in data["scenarios"]:
            scenario = self.scenarios.get(row["id"])
            refs = scenario.capability_refs if scenario is not None else []
            tools = sorted(
                {tool for ref in refs for tool in callable_by_cap.get(ref, ())}
            )
            entry = (
                scenario.to_detail(row["status"], row["reason"])
                if include_details and scenario is not None
                else row
            )
            scenarios.append({**entry, "callable_tools": tools})
        data["scenarios"] = scenarios
        return {
            "contract_version": 2,
            "provenance": self.provenance,
            "value": self.value.to_dict() if self.value else None,
            "capabilities": capabilities,
            "constraints": {
                "roles": sorted(resolved.roles),
                "permissions": sorted(resolved.permissions),
                "feature_flags": sorted(resolved.feature_flags),
                "policies": dict(self.policies),
            },
            "verification": self.verification.to_dict() if self.verification else None,
            "feedback": {
                "tool_name": TOOL_REPORT_FEEDBACK,
                "action": TOOL_REPORT_FEEDBACK,
                "enabled": self.feedback_router.enabled,
                "auto_report_on_run": False,
                "categories": sorted(CATEGORIES),
                "receipt": {
                    "receipt_id": "string",
                    "recorded": "boolean",
                    "deduplicated": "boolean",
                    "sink": "string",
                },
            },
            "product": self.name,
            "version": self.version,
            "summary": self.summary,
            **data,
        }

    def catalog(
        self,
        caller: CallerContext | Mapping[str, Any] | None = None,
        *,
        include_unavailable: bool = True,
        tag: str | None = None,
    ) -> dict[str, Any]:
        payload = self.contract_summary(caller, include_unavailable=include_unavailable, tag=tag)
        # Keep the embedded v1 index for existing readers. Product fields are already above.
        index = self.build_capability_index(compact=True)
        if index is not None:
            payload["capability_index"] = index
        return payload

    def create_mcp_server(self) -> Any:
        from .mcp.server import McpServer

        if self._server is None:
            self._server = McpServer(self)
        return self._server

    def as_server(self) -> Any:
        return self.create_mcp_server()

    def handle_message(self, message: Mapping[str, Any]) -> dict[str, Any] | None:
        return self.create_mcp_server().handle_message(message)

    def handle_raw_line(self, line: str | bytes) -> str | None:
        return self.create_mcp_server().handle_raw_line(line)

    def serve_stdio(self) -> int:
        return int(self.create_mcp_server().serve_stdio())

    def authorization_denied_problem(
        self,
        capability: Capability,
        caller: CallerContext,
    ) -> ProblemDetail:
        envelope = ErrorEnvelope.from_items(
            "E_PERMISSION_DENIED",
            "Permission denied.",
            [
                ErrorItem(
                    code="E_PERMISSION_DENIED",
                    field_path="",
                    message=f"Caller is not allowed to use capability '{capability.name}'.",
                    retryable=False,
                    recovery_hint="Use a caller role or permission that grants access.",
                )
            ],
            retryable=False,
        )
        del caller
        return ProblemDetail.from_envelope(envelope, status=403, title="Permission denied")


def make_agentx_problem(
    code: str,
    title: str,
    status: int,
    detail: str,
    *,
    recovery_hints: list[str] | None = None,
    correlation_id: str | None = None,
) -> AgentXError:
    """Convenience helper for product demos raising RFC 9457 errors."""
    return AgentXError(
        make_problem(
            code=code,
            title=title,
            status=status,
            detail=detail,
            recovery_hints=recovery_hints,
            correlation_id=correlation_id,
        )
    )
