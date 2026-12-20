"""Sobol AgentX - a UI framework for LLMs.

Compact runtime primitives for LLM-facing product surfaces: value scenarios,
dynamic boundaries, RFC 9457 errors, mutation lifecycle, GraphQL adapter,
feedback routing, local metrics and a built-in MCP JSON-RPC server.
"""

from __future__ import annotations

from .app import AgentXApp
from .canon import (
    canonical_json,
    canonical_json_bytes,
    canonical_json_sha256,
    json_pointer,
    json_pointer_from_path,
    sha256_text,
)
from .capabilities import (
    AuthPolicy,
    CallerContext,
    Capability,
    CapabilityRegistry,
    PolicyDecision,
)
from .errors import (
    AgentXError,
    ErrorDetails,
    ErrorEnvelope,
    ErrorItem,
    NextStep,
    PatchOp,
    ProblemDetail,
    make_problem,
    validation_problem,
)
from .feedback import (
    CallbackFeedbackSink,
    FeedbackEvent,
    FeedbackReceipt,
    FeedbackRouter,
    InMemoryFeedbackSink,
    JsonlFileFeedbackSink,
)
from .graphql import GraphQLAdapter, GraphQLPolicy
from .lifecycle import (
    BudgetExceeded,
    BudgetGuard,
    InMemoryPlanStore,
    LifecycleResult,
    MutationDriver,
    MutationLifecycle,
    PlanHandle,
    VerifyCheck,
    VerifyReport,
)
from .mcp import (
    InMemoryMcpClient,
    McpClientError,
    McpServer,
    StdioMcpClient,
    ToolAnnotations,
    result_structured,
)
from .metrics import (
    MetricSample,
    MetricsCollector,
    TelemetryEvent,
    Tokens,
    p50,
    p95,
    percentile,
)
from .product import EmpiricalComparison, ProductValue, ProductVerification
from .redact import REDACTED, redact_text, redact_value
from .scenarios import (
    Scenario,
    ScenarioExample,
    ScenarioGuidance,
    ScenarioRegistry,
    ScenarioResolution,
    ScenarioStep,
)
from .schema import (
    CAPABILITY_INDEX_MAX_BYTES,
    SCHEMA_NAMES,
    capability_is_read_only,
    feedback_tool_name,
    is_valid,
    load_bundled_schema,
    runtime_blocks_goal,
    validate_capability_index_bytes,
    validate_document,
    validate_runtime,
)

__version__ = "0.1.0"

__all__ = [
    "CAPABILITY_INDEX_MAX_BYTES",
    "REDACTED",
    "SCHEMA_NAMES",
    "AgentXApp",
    "AgentXError",
    "AuthPolicy",
    "BudgetExceeded",
    "BudgetGuard",
    "CallbackFeedbackSink",
    "CallerContext",
    "Capability",
    "CapabilityRegistry",
    "ErrorDetails",
    "ErrorEnvelope",
    "ErrorItem",
    "FeedbackEvent",
    "FeedbackReceipt",
    "FeedbackRouter",
    "GraphQLAdapter",
    "GraphQLPolicy",
    "InMemoryFeedbackSink",
    "InMemoryMcpClient",
    "InMemoryPlanStore",
    "JsonlFileFeedbackSink",
    "LifecycleResult",
    "McpClientError",
    "McpServer",
    "MetricSample",
    "MetricsCollector",
    "MutationDriver",
    "MutationLifecycle",
    "NextStep",
    "PatchOp",
    "PlanHandle",
    "PolicyDecision",
    "ProblemDetail",
    "ProductValue",
    "EmpiricalComparison",
    "ProductVerification",
    "Scenario",
    "ScenarioExample",
    "ScenarioGuidance",
    "ScenarioStep",
    "ScenarioRegistry",
    "ScenarioResolution",
    "StdioMcpClient",
    "TelemetryEvent",
    "Tokens",
    "ToolAnnotations",
    "__version__",
    "canonical_json",
    "canonical_json_bytes",
    "canonical_json_sha256",
    "capability_is_read_only",
    "feedback_tool_name",
    "is_valid",
    "json_pointer",
    "json_pointer_from_path",
    "load_bundled_schema",
    "make_problem",
    "p50",
    "p95",
    "percentile",
    "redact_text",
    "redact_value",
    "result_structured",
    "sha256_text",
    "validate_capability_index_bytes",
    "runtime_blocks_goal",
    "validate_document",
    "validate_runtime",
    "validation_problem",
    "VerifyCheck",
    "VerifyReport",
]
