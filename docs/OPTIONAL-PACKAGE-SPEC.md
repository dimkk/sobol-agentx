# Optional Python package specification

The distribution is `sobol-agentx` and the import is `sobol_agentx`. Python 3.11 or later is required. The core has no mandatory third-party runtime dependencies. Installing the package must never start a daemon, modify another repository, send telemetry or contact a service.

The following interface sketches describe the design. For exact exported names and signatures, consult [the implementation](../src/sobol_agentx/__init__.py). The package also provides application assembly, scenario registration, MCP transport, feedback, redaction and local metrics. GraphQL support is optional.

## Errors

```python
from dataclasses import dataclass, field
from typing import Any, Literal, NotRequired, Required, TypedDict

NextStep = Literal["retry", "correct_input", "request_clarification", "escalate", "none"]

PatchOp = TypedDict(
    "PatchOp",
    {
        "op": Required[Literal["add", "remove", "replace", "move", "copy", "test"]],
        "path": Required[str],
        "from": NotRequired[str],
        "value": NotRequired[Any],
    },
)

class ErrorDetails(TypedDict, total=False):
    kind: str
    refs: list[str]

@dataclass(slots=True)
class ErrorItem:
    code: str
    field_path: str
    message: str
    retryable: bool
    recovery_hint: str | None = None
    next_step: NextStep | None = None
    suggested_patch: list[PatchOp] | None = None
    docs_ref: str | None = None
    details: ErrorDetails | None = None

    def to_dict(self) -> dict[str, Any]: ...

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ErrorItem": ...

@dataclass(slots=True)
class ErrorEnvelope:
    code: str
    message: str
    retryable: bool
    errors: list[ErrorItem]
    total: int
    truncated: bool = False
    version: int = 1
    docs_ref: str | None = None

    @classmethod
    def from_items(
        cls,
        items: list[ErrorItem],
        *,
        code: str,
        message: str,
        retryable: bool = False,
        docs_ref: str | None = None,
        limit: int = 20,
    ) -> "ErrorEnvelope": ...

    def to_dict(self) -> dict[str, Any]: ...
```

Sort errors by field path, code and message. Preserve the total before truncating to 20 items. Limit messages to 160 characters, recovery hints to 200 characters and suggested patches to eight operations. Use stable uppercase codes and RFC 6901 pointers. Exclude credentials from messages, details, references and patches. Validate serialized results against [the error schema](../schemas/error-envelope.schema.json).

## Capabilities

```python
from dataclasses import dataclass
from typing import Any, Literal

Mutability = Literal["read_only", "mutating"]
CapabilityKind = Literal[
    "validate", "plan", "apply", "rollback", "verify", "doctor",
    "probe", "query", "discover", "other",
]
Surface = Literal["cli", "mcp", "http", "library"]
RiskClass = Literal["low", "medium", "high"]
Idempotency = Literal["idempotent", "non_idempotent", "unknown"]
SideEffect = Literal["none", "local_write", "remote_write", "credential_use", "destructive"]

@dataclass(slots=True)
class CapabilityEntry:
    name: str
    intent: str
    mutability: Mutability
    kind: CapabilityKind
    input_schema_ref: str | None = None
    requires_confirmation: bool | None = None
    aliases: list[str] | None = None

    def to_dict(self) -> dict[str, Any]: ...

@dataclass(slots=True)
class CapabilityIndex:
    product: str
    surface: Surface
    capabilities: list[CapabilityEntry]
    total: int
    truncated: bool = False
    version: int = 1

    def to_json(self, *, max_bytes: int = 2048) -> str: ...
    def to_dict(self) -> dict[str, Any]: ...

@dataclass(slots=True)
class ToolMetadata:
    name: str
    intent: str
    mutability: Mutability
    idempotency: Idempotency
    risk_class: RiskClass
    preconditions: list[str]
    side_effects: list[SideEffect]
    requires_confirmation: bool
    capability_name: str | None = None
    docs_ref: str | None = None
    metadata_version: int = 1

    def to_dict(self) -> dict[str, Any]: ...
```

Sort entries by name and serialize compact UTF-8 JSON with a default budget of 2048 bytes. When the complete list exceeds the limit, truncate the sorted tail and report the original total. Fail if a valid entry cannot fit. Prefer native lazy discovery where available.

Use [capability indexes](../schemas/capability-index.schema.json) and [tool metadata](../schemas/tool-metadata.schema.json) to supplement native annotations. Read-only operations have no side effects. Destructive effects require high risk classification.

The MCP feedback tool requires a declared `feedback_permission` and a matching grant to the trusted caller. Registering a sink alone leaves access denied. A server may specify its own permission when constructing the transport.

## Lifecycle

```python
from dataclasses import dataclass
from typing import Any, Literal

Phase = Literal["validate", "plan", "apply", "rollback", "verify", "doctor"]
Status = Literal["ok", "error", "rejected", "needs_confirmation", "aborted_budget", "not_run"]
Evaluation = Literal["evaluated", "not_evaluated"]
Exhausted = Literal["none", "steps", "retries", "wall_time"]
CheckStatus = Literal["pass", "fail", "skipped", "not_run"]
ArtifactKind = Literal["schema", "document", "diff", "report", "plan"]

@dataclass(slots=True)
class BudgetGuard:
    max_steps: int
    max_retries: int
    wall_time_s: float
    steps_used: int = 0
    retries_used: int = 0
    elapsed_s: float = 0.0
    exhausted: Exhausted = "none"

    def step(self) -> bool: ...
    def retry(self) -> bool: ...
    def tick(self, delta_s: float) -> bool: ...
    @property
    def aborted(self) -> bool: ...
    def to_dict(self) -> dict[str, Any]: ...

@dataclass(slots=True)
class PlanHandle:
    plan_id: str
    document_sha256: str
    expected_revision: int
    idempotency_key: str

    def to_dict(self) -> dict[str, Any]: ...

@dataclass(slots=True)
class VerifyCheck:
    id: str
    status: CheckStatus
    detail: str | None = None

    def to_dict(self) -> dict[str, Any]: ...

@dataclass(slots=True)
class VerifyReport:
    passed: bool
    checks: list[VerifyCheck]
    not_run: int

    def to_dict(self) -> dict[str, Any]: ...

@dataclass(slots=True)
class Artifact:
    kind: ArtifactKind
    sha256: str
    uri: str

    def to_dict(self) -> dict[str, Any]: ...

@dataclass(slots=True)
class LifecycleResult:
    phase: Phase
    status: Status
    evaluation: Evaluation
    budget: BudgetGuard
    plan_handle: PlanHandle | None = None
    verify_report: VerifyReport | None = None
    error: "ErrorEnvelope | None" = None
    artifacts: list[Artifact] | None = None
    version: int = 1

    def to_dict(self) -> dict[str, Any]: ...
```

Count steps, retries and elapsed time independently. Each guard returns false on exhaustion and records the relevant limit. Return an error and budget details for an aborted operation. Bind plans to revisions, canonical hashes and expiry. Reject stale or altered plans. Preserve idempotency across retries and keep the product responsible for storage and rollback.

Verification must distinguish passed, failed and skipped checks. An all-skipped report cannot pass. Record artifacts with stable identifiers and hashes and validate each phase against [the lifecycle schema](../schemas/lifecycle-result.schema.json).

## Telemetry

```python
from dataclasses import dataclass
from typing import Any, Literal

RunStatus = Literal["RUN", "NOT_RUN"]
QualityVerdict = Literal["PASS", "FAIL", "NOT_EVALUATED"]
Grade = Literal["LOW", "MID", "HIGH"]

@dataclass(slots=True)
class Tokens:
    input: int
    output: int
    cached: int
    reasoning: int

    def to_dict(self) -> dict[str, Any]: ...

@dataclass(slots=True)
class TelemetryEvent:
    run_id: str
    run_status: RunStatus
    quality_verdict: QualityVerdict
    grade: Grade
    reasoning_effort_requested: str
    effort_supported: bool
    effort_actual: str
    tokens: Tokens
    task_cost_usd: float
    iar: float | None
    false_success: bool | None
    scenario_id: str | None = None
    event_version: int = 1

    def validate(self) -> None: ...
    def to_dict(self) -> dict[str, Any]: ...
    def to_jsonl(self) -> str: ...
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TelemetryEvent": ...
```

Validate each [telemetry event](../schemas/telemetry-event.schema.json) before serialization. A run marked `NOT_RUN` requires `NOT_EVALUATED` with null IAR and false-success values. An executed run requires PASS or FAIL, IAR from 0 to 100 and a Boolean false-success indicator.

Record model grade separately from requested reasoning effort. Unsupported effort requires `effort_actual="not_supported"`. Token counts and cost must be nonnegative. Use opaque run IDs. Exclude personal data, credentials and prompt contents. Emit one JSON object per event and let the writer append the line ending.

## Schema validation

```python
from collections.abc import Mapping
from typing import Any, Literal

def validate_document(
    document: object,
    schema: Mapping[str, Any],
) -> ErrorEnvelope: ...
```

An empty error list means the document passed validation. Return ordered field errors for violations. The bundled validator supports the Draft 2020-12 subset used by the package, including local references, conditionals, alternatives, constraints and closed records. Unsupported keywords must produce `E_VALIDATOR_UNSUPPORTED`. Test interoperability with an independent validator. The SDK additionally checks equality of feedback aliases in the [v2 contract](../schemas/agentx-contract.v2.schema.json).

## Canonical representation

```python
from typing import Any

def json_pointer(*parts: str | int) -> str: ...
def canonical_json_sha256(value: object) -> str: ...
```

Escape tildes and slashes in RFC 6901 pointer tokens. Use stable key order, compact separators and UTF-8 for canonical JSON. Reject non-finite numbers. Hash the exact canonical bytes with SHA-256. Test equivalent inputs with different insertion orders and include non-ASCII text.

## Adoption decision

Measure the residual gap after native mechanisms and standards have been applied. Prefer shared code when independent integrations need the same invariant and deterministic tests show a reproducible benefit. Keep domain logic, authorization decisions, secret storage and network policy with the product. Apply the [benchmark thresholds](MINIMAL-BENCHMARK.md) before claiming improvements in acceptance, cost or recovery.
