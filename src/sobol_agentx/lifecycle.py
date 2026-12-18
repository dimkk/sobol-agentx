"""Finite budgets and the plan/apply/verify/rollback mutation lifecycle."""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

from .canon import canonical_json_sha256, json_pointer
from .capabilities import AuthPolicy, CallerContext, Capability, CapabilityRegistry
from .errors import AgentXError, ErrorEnvelope, ErrorItem, make_problem
from .redact import redact_text

Phase = Literal["validate", "plan", "apply", "rollback", "verify", "doctor"]
LifecycleStatus = Literal["ok", "error", "rejected", "needs_confirmation", "aborted_budget", "not_run"]
CheckStatus = Literal["pass", "fail", "skipped", "not_run"]

LIFECYCLE_FIELDS: frozenset[str] = frozenset(
    {"plan_id", "expected_revision", "document_sha256", "idempotency_key"}
)
_PLAN_ID_RE = re.compile(r"^plan_[A-Za-z0-9._:-]{8,120}$")
_OPAQUE_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_CHECK_ID_RE = re.compile(r"^[a-z][a-z0-9_.:-]{1,63}$")
_CHECK_STATUSES: frozenset[str] = frozenset({"pass", "fail", "skipped", "not_run"})
_PHASES: frozenset[str] = frozenset({"validate", "plan", "apply", "rollback", "verify", "doctor"})


class BudgetExceeded(Exception):
    """Raised when a finite budget cannot accommodate another step."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(slots=True)
class BudgetGuard:
    """Finite step, retry and wall-time budget."""

    max_steps: int = 8
    max_retries: int = 1
    wall_time_s: float = 30.0
    steps_used: int = 0
    retries_used: int = 0
    _started: float = field(default_factory=time.monotonic, repr=False)

    def __post_init__(self) -> None:
        if int(self.max_steps) < 1:
            raise ValueError("max_steps must be >= 1")
        if int(self.max_retries) < 0:
            raise ValueError("max_retries must be >= 0")
        if float(self.wall_time_s) <= 0:
            raise ValueError("wall_time_s must be > 0")
        self.max_steps = int(self.max_steps)
        self.max_retries = int(self.max_retries)
        self.wall_time_s = float(self.wall_time_s)
        self.steps_used = max(0, int(self.steps_used))
        self.retries_used = max(0, int(self.retries_used))

    def elapsed_s(self) -> float:
        return max(0.0, round(time.monotonic() - self._started, 6))

    def exhausted(self) -> str:
        if self.elapsed_s() > self.wall_time_s:
            return "wall_time"
        if self.steps_used >= self.max_steps:
            return "steps"
        if self.retries_used > self.max_retries:
            return "retries"
        return "none"

    def consume_step(self) -> None:
        if self.elapsed_s() > self.wall_time_s:
            raise BudgetExceeded("wall_time")
        if self.steps_used >= self.max_steps:
            raise BudgetExceeded("steps")
        self.steps_used += 1

    def consume_retry(self) -> None:
        if self.retries_used >= self.max_retries:
            raise BudgetExceeded("retries")
        self.retries_used += 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_steps": self.max_steps,
            "max_retries": self.max_retries,
            "wall_time_s": self.wall_time_s,
            "steps_used": self.steps_used,
            "retries_used": self.retries_used,
            "elapsed_s": self.elapsed_s(),
            "exhausted": self.exhausted(),
        }


@dataclass(slots=True)
class PlanHandle:
    """Opaque handle binding an apply call to a validated plan snapshot."""

    plan_id: str
    document_sha256: str
    expected_revision: int
    idempotency_key: str

    def __post_init__(self) -> None:
        if not _PLAN_ID_RE.match(self.plan_id):
            raise ValueError("plan_id must match ^plan_[A-Za-z0-9._:-]{8,120}$")
        if not _SHA256_RE.match(self.document_sha256):
            raise ValueError("document_sha256 must be 64 lowercase hex characters")
        self.expected_revision = int(self.expected_revision)
        if self.expected_revision < 0:
            raise ValueError("expected_revision must be >= 0")
        if not _OPAQUE_ID_RE.match(self.idempotency_key):
            raise ValueError("idempotency_key must match ^[A-Za-z0-9._:-]{8,128}$")

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "document_sha256": self.document_sha256,
            "expected_revision": self.expected_revision,
            "idempotency_key": self.idempotency_key,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PlanHandle:
        return cls(
            plan_id=str(data["plan_id"]),
            document_sha256=str(data["document_sha256"]),
            expected_revision=int(data["expected_revision"]),
            idempotency_key=str(data["idempotency_key"]),
        )


@dataclass(slots=True)
class VerifyCheck:
    """A single deterministic post-condition check."""

    id: str
    status: CheckStatus
    detail: str | None = None

    def __post_init__(self) -> None:
        if not _CHECK_ID_RE.match(self.id):
            raise ValueError(f"Invalid verify check id: {self.id!r}")
        if self.status not in _CHECK_STATUSES:
            raise ValueError(f"Invalid verify check status: {self.status!r}")
        if self.detail is not None:
            text = redact_text(str(self.detail)).strip()[:160]
            self.detail = text or None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"id": self.id, "status": self.status}
        if self.detail is not None:
            data["detail"] = self.detail
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> VerifyCheck:
        return cls(
            id=str(data["id"]),
            status=data["status"],
            detail=data.get("detail"),
        )


@dataclass(slots=True)
class VerifyReport:
    """Fail-closed verification report matching ``verify_report`` schema."""

    passed: bool
    checks: list[VerifyCheck]
    not_run: int

    def __post_init__(self) -> None:
        self.checks = [
            check if isinstance(check, VerifyCheck) else VerifyCheck.from_dict(dict(check))
            for check in self.checks
        ][:64]
        self.not_run = int(self.not_run)
        if self.passed and (
            self.not_run != 0
            or not self.checks
            or not any(check.status == "pass" for check in self.checks)
            or any(check.status in {"fail", "not_run"} for check in self.checks)
        ):
            self.passed = False

    @classmethod
    def build(cls, checks: list[VerifyCheck] | list[Mapping[str, Any]]) -> VerifyReport:
        converted = [
            check if isinstance(check, VerifyCheck) else VerifyCheck.from_dict(dict(check))
            for check in checks
        ]
        if not converted:
            converted = [
                VerifyCheck(
                    id="verify.no_checks",
                    status="not_run",
                    detail="No verification checks were supplied.",
                )
            ]
        not_run = sum(1 for check in converted if check.status == "not_run")
        has_fail = any(check.status == "fail" for check in converted)
        has_pass = any(check.status == "pass" for check in converted)
        passed = not_run == 0 and not has_fail and has_pass
        return cls(passed=passed, checks=converted, not_run=not_run)

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "checks": [check.to_dict() for check in self.checks],
            "not_run": self.not_run,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> VerifyReport:
        return cls(
            passed=bool(data["passed"]),
            checks=[VerifyCheck.from_dict(item) for item in data.get("checks", [])],
            not_run=int(data.get("not_run", 0)),
        )


@dataclass(slots=True)
class LifecycleResult:
    """Typed lifecycle envelope matching ``lifecycle-result.schema.json``."""

    phase: Phase
    status: LifecycleStatus
    evaluation: Literal["evaluated", "not_evaluated"]
    budget: dict[str, Any]
    plan_handle: PlanHandle | None = None
    verify_report: VerifyReport | None = None
    error: ErrorEnvelope | None = None
    artifacts: list[dict[str, Any]] | None = None
    version: int = 1
    data: Any = field(default=None, repr=False)
    replayed: bool = field(default=False, repr=False)

    def __post_init__(self) -> None:
        self.version = 1
        if self.phase not in _PHASES:
            raise ValueError(f"Unsupported lifecycle phase: {self.phase!r}")
        if self.status == "not_run":
            self.evaluation = "not_evaluated"
        if self.plan_handle is not None and not isinstance(self.plan_handle, PlanHandle):
            self.plan_handle = PlanHandle.from_dict(dict(self.plan_handle))
        if self.verify_report is not None and not isinstance(self.verify_report, VerifyReport):
            self.verify_report = VerifyReport.from_dict(dict(self.verify_report))
        if self.error is not None and not isinstance(self.error, ErrorEnvelope):
            self.error = ErrorEnvelope.from_dict(dict(self.error))
        if self.status in {"error", "rejected", "aborted_budget"} and self.error is None:
            self.error = ErrorEnvelope.from_items(
                "E_LIFECYCLE_ERROR",
                "Lifecycle phase did not complete.",
                [],
                retryable=False,
            )
        if self.phase == "plan" and self.status == "ok" and self.plan_handle is None:
            raise ValueError("plan phase with status=ok requires plan_handle")
        if self.phase in {"verify", "doctor"} and self.status == "ok" and self.verify_report is None:
            raise ValueError(f"{self.phase} phase with status=ok requires verify_report")
        if self.artifacts is not None:
            self.artifacts = [dict(item) for item in self.artifacts][:8] or None

    @classmethod
    def build(
        cls,
        *,
        phase: Phase,
        status: LifecycleStatus,
        budget: BudgetGuard | Mapping[str, Any],
        plan_handle: PlanHandle | None = None,
        verify_report: VerifyReport | None = None,
        error: ErrorEnvelope | None = None,
        artifacts: list[dict[str, Any]] | None = None,
        data: Any = None,
        replayed: bool = False,
    ) -> LifecycleResult:
        budget_dict = budget.to_dict() if isinstance(budget, BudgetGuard) else dict(budget)
        evaluation: Literal["evaluated", "not_evaluated"] = (
            "not_evaluated" if status == "not_run" else "evaluated"
        )
        return cls(
            phase=phase,
            status=status,
            evaluation=evaluation,
            budget=budget_dict,
            plan_handle=plan_handle,
            verify_report=verify_report,
            error=error,
            artifacts=artifacts,
            data=data,
            replayed=replayed,
        )

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "version": self.version,
            "phase": self.phase,
            "status": self.status,
            "evaluation": self.evaluation,
            "budget": dict(self.budget),
        }
        if self.plan_handle is not None:
            data["plan_handle"] = self.plan_handle.to_dict()
        if self.verify_report is not None:
            data["verify_report"] = self.verify_report.to_dict()
        if self.error is not None:
            data["error"] = self.error.to_dict()
        if self.artifacts is not None:
            data["artifacts"] = [dict(item) for item in self.artifacts]
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> LifecycleResult:
        error_raw = data.get("error")
        return cls(
            phase=data["phase"],
            status=data["status"],
            evaluation=data["evaluation"],
            budget=dict(data["budget"]),
            plan_handle=(
                PlanHandle.from_dict(data["plan_handle"]) if data.get("plan_handle") else None
            ),
            verify_report=(
                VerifyReport.from_dict(data["verify_report"]) if data.get("verify_report") else None
            ),
            error=ErrorEnvelope.from_dict(error_raw) if error_raw else None,
            artifacts=[dict(item) for item in data["artifacts"]] if data.get("artifacts") else None,
        )


@dataclass(slots=True)
class PlanRecord:
    """Stored plan snapshot used for apply, verify and rollback."""

    handle: PlanHandle
    capability_name: str
    payload: dict[str, Any]
    caller_subject: str
    snapshot: dict[str, Any]
    created_at: float = field(default_factory=time.time)
    applied: bool = False
    applied_revision: int | None = None
    applied_result: Any = None
    lifecycle_result: dict[str, Any] | None = None
    rolled_back: bool = False


class InMemoryPlanStore:
    """In-memory plan and idempotency store."""

    def __init__(
        self,
        *,
        max_entries: int = 1024,
        ttl_seconds: float = 3600,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_entries < 1 or ttl_seconds <= 0:
            raise ValueError("Plan limits must be positive")
        self.max_entries = max_entries
        self.ttl_seconds = ttl_seconds
        self.clock = clock
        self.plans: dict[str, PlanRecord] = {}
        self.idempotency: dict[str, dict[str, Any]] = {}
        self._expires: dict[str, float] = {}

    def _prune(self, *, inserting: bool = False) -> None:
        now = self.clock()
        while self._expires:
            oldest = next(iter(self._expires))
            if self._expires[oldest] > now and not (
                inserting and len(self.plans) >= self.max_entries
            ):
                break
            del self._expires[oldest]
            record = self.plans.pop(oldest)
            key = record.handle.idempotency_key
            if self.idempotency.get(key, {}).get("plan_id") == oldest:
                del self.idempotency[key]

    def put_plan(self, record: PlanRecord) -> None:
        if record.handle.plan_id in self.plans:
            raise ValueError("Duplicate plan ID")
        self._prune(inserting=True)
        self.plans[record.handle.plan_id] = record
        self._expires[record.handle.plan_id] = self.clock() + self.ttl_seconds

    def get_plan(self, plan_id: str) -> PlanRecord | None:
        self._prune()
        return self.plans.get(plan_id)

    def get_idempotent(self, key: str) -> dict[str, Any] | None:
        self._prune()
        return self.idempotency.get(key)

    def put_idempotent(self, key: str, entry: dict[str, Any]) -> None:
        record = self.get_plan(entry["plan_id"])
        if record and record.handle.idempotency_key == key:
            self.idempotency[key] = entry


@runtime_checkable
class MutationDriver(Protocol):
    """Product-owned hooks describing one mutating capability."""

    def current_revision(self, payload: Mapping[str, Any]) -> int: ...

    def snapshot(self, payload: Mapping[str, Any], caller: CallerContext) -> dict[str, Any]: ...

    def apply(
        self,
        payload: Mapping[str, Any],
        caller: CallerContext,
        *,
        expected_revision: int,
    ) -> Any: ...

    def verify(
        self,
        payload: Mapping[str, Any],
        caller: CallerContext,
        result: Any,
        snapshot: Mapping[str, Any],
    ) -> list[VerifyCheck]: ...

    def rollback(
        self,
        payload: Mapping[str, Any],
        caller: CallerContext,
        snapshot: Mapping[str, Any],
    ) -> Any: ...


_BUDGET_CODES: dict[str, str] = {
    "steps": "E_BUDGET_STEPS",
    "retries": "E_BUDGET_RETRIES",
    "wall_time": "E_BUDGET_WALL_TIME",
}


class MutationLifecycle:
    """Fail-closed plan/apply/verify/rollback coordinator for mutating capabilities."""

    def __init__(
        self,
        *,
        capabilities: CapabilityRegistry,
        policy: AuthPolicy,
        store: InMemoryPlanStore | None = None,
        drivers: Mapping[str, MutationDriver] | None = None,
        budget_factory: Callable[[], BudgetGuard] | None = None,
        plan_id_factory: Callable[[], str] | None = None,
        idempotency_key_factory: Callable[[], str] | None = None,
    ) -> None:
        self.capabilities = capabilities
        self.policy = policy
        self.store = store or InMemoryPlanStore()
        self.drivers: dict[str, MutationDriver] = dict(drivers or {})
        self.budget_factory = budget_factory or (lambda: BudgetGuard())
        self.plan_id_factory = plan_id_factory or (lambda: "plan_" + uuid.uuid4().hex)
        self.idempotency_key_factory = idempotency_key_factory or (
            lambda: "idem_" + uuid.uuid4().hex
        )

    def register_driver(self, capability_name: str, driver: MutationDriver) -> None:
        self.drivers[capability_name] = driver

    @staticmethod
    def payload_from(arguments: Mapping[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in arguments.items() if key not in LIFECYCLE_FIELDS}

    def _require_mutating_capability(self, capability_name: str) -> Capability:
        capability = self.capabilities.get(capability_name)
        if capability is None:
            raise AgentXError(
                make_problem(
                    code="E_CAPABILITY_NOT_FOUND",
                    title="Capability not found",
                    status=404,
                    detail=f"Capability '{capability_name}' is not registered.",
                    recovery_hints=["Call agentx_discover to list available scenarios and tools."],
                )
            )
        if not capability.mutating:
            raise AgentXError(
                make_problem(
                    code="E_CAPABILITY_NOT_MUTATING",
                    title="Capability is not mutating",
                    status=422,
                    detail=f"Capability '{capability_name}' is read-only and has no mutation lifecycle.",
                    recovery_hints=["Call the capability directly instead of plan/apply phases."],
                )
            )
        return capability

    def _authorize(
        self,
        capability: Capability,
        caller: CallerContext,
        arguments: Mapping[str, Any],
    ) -> None:
        decision = self.policy.authorize(caller, capability, arguments)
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

    def _driver_for(self, capability_name: str) -> MutationDriver:
        driver = self.drivers.get(capability_name)
        if driver is None:
            raise AgentXError(
                make_problem(
                    code="E_LIFECYCLE_NOT_CONFIGURED",
                    title="Lifecycle driver not configured",
                    status=500,
                    detail=f"Capability '{capability_name}' has no mutation driver.",
                    retryable=False,
                    recovery_hints=["Register a MutationDriver for this capability on the server."],
                )
            )
        return driver

    @staticmethod
    def _budget_abort(phase: Phase, guard: BudgetGuard, exc: BudgetExceeded) -> LifecycleResult:
        code = _BUDGET_CODES.get(exc.reason, "E_BUDGET_EXHAUSTED")
        message = "Finite budget exhausted."
        envelope = ErrorEnvelope.from_items(
            code,
            message,
            [
                ErrorItem(
                    code=code,
                    field_path="",
                    message=message,
                    retryable=False,
                    recovery_hint="Increase the budget or simplify the request.",
                    next_step="none",
                )
            ],
            retryable=False,
        )
        return LifecycleResult.build(
            phase=phase,
            status="aborted_budget",
            budget=guard,
            error=envelope,
        )

    def _require_field(self, arguments: Mapping[str, Any], field_name: str, code: str) -> Any:
        if field_name not in arguments or arguments[field_name] is None:
            raise AgentXError(
                make_problem(
                    code=code,
                    title="Missing lifecycle field",
                    status=422,
                    detail=f"Argument '{field_name}' is required.",
                    retryable=False,
                    recovery_hints=[f"Provide '{field_name}' from the plan_handle returned by plan."],
                )
            )
        return arguments[field_name]

    def _bound_plan(self, plan_id: str, capability_name: str, caller: CallerContext) -> PlanRecord:
        record = self.store.get_plan(plan_id)
        if record is None:
            raise AgentXError(
                make_problem(
                    code="E_PLAN_NOT_FOUND",
                    title="Plan not found",
                    status=404,
                    detail=f"Plan '{plan_id}' does not exist or has expired.",
                    retryable=False,
                    recovery_hints=[
                        f"Call plan_{capability_name} again to obtain a fresh plan_handle."
                    ],
                    correlation_id=caller.correlation_id,
                )
            )
        if record.capability_name != capability_name:
            raise AgentXError(
                make_problem(
                    code="E_PLAN_CAPABILITY_MISMATCH",
                    title="Plan capability mismatch",
                    status=409,
                    detail="The plan was created for a different capability.",
                    retryable=False,
                    recovery_hints=[f"Call plan_{capability_name} to create a matching plan."],
                    correlation_id=caller.correlation_id,
                )
            )
        if record.caller_subject and record.caller_subject != caller.subject:
            raise AgentXError(
                make_problem(
                    code="E_PLAN_CALLER_MISMATCH",
                    title="Plan caller mismatch",
                    status=403,
                    detail="Only the original caller can use this plan.",
                    recovery_hints=["Create a new plan for the current caller."],
                    correlation_id=caller.correlation_id,
                )
            )
        return record

    def plan(
        self,
        capability_name: str,
        arguments: Mapping[str, Any],
        caller: CallerContext,
    ) -> LifecycleResult:
        capability = self._require_mutating_capability(capability_name)
        self._authorize(capability, caller, arguments)
        driver = self._driver_for(capability_name)
        budget = self.budget_factory()
        payload = self.payload_from(arguments)
        idem_raw = arguments.get("idempotency_key")
        if idem_raw is None:
            idempotency_key = self.idempotency_key_factory()
        else:
            idempotency_key = str(idem_raw)
            if not _OPAQUE_ID_RE.match(idempotency_key):
                raise AgentXError(
                    make_problem(
                        code="E_FIELD_PATTERN",
                        title="Invalid idempotency_key",
                        status=422,
                        detail="idempotency_key must match ^[A-Za-z0-9._:-]{8,128}$.",
                        retryable=False,
                        recovery_hints=["Use 8-128 characters from A-Z a-z 0-9 . _ : -."],
                    )
                )
        try:
            budget.consume_step()
            expected_revision = int(driver.current_revision(payload))
            if expected_revision < 0:
                raise ValueError("driver returned negative revision")
            snapshot = driver.snapshot(payload, caller)
            budget.consume_step()
        except BudgetExceeded as exc:
            return self._budget_abort("plan", budget, exc)
        except ValueError as exc:
            raise AgentXError(
                make_problem(
                    code="E_REVISION_INVALID",
                    title="Invalid resource revision",
                    status=409,
                    detail=str(exc),
                    retryable=False,
                    recovery_hints=["Inspect the target resource and retry the plan."],
                    correlation_id=caller.correlation_id,
                )
            ) from exc
        plan_id = self.plan_id_factory()
        document_sha256 = canonical_json_sha256(payload)
        handle = PlanHandle(
            plan_id=plan_id,
            document_sha256=document_sha256,
            expected_revision=expected_revision,
            idempotency_key=idempotency_key,
        )
        record = PlanRecord(
            handle=handle,
            capability_name=capability_name,
            payload=payload,
            caller_subject=caller.subject,
            snapshot=dict(snapshot),
        )
        self.store.put_plan(record)
        artifacts = [
            {
                "kind": "plan",
                "sha256": document_sha256,
                "uri": f"agentx://plans/{plan_id}",
            }
        ]
        return LifecycleResult.build(
            phase="plan",
            status="ok",
            budget=budget,
            plan_handle=handle,
            artifacts=artifacts,
            data={"plan_handle": handle.to_dict(), "capability": capability_name},
        )

    def apply(
        self,
        capability_name: str,
        arguments: Mapping[str, Any],
        caller: CallerContext,
    ) -> LifecycleResult:
        capability = self._require_mutating_capability(capability_name)
        self._authorize(capability, caller, arguments)
        driver = self._driver_for(capability_name)
        plan_id = str(self._require_field(arguments, "plan_id", "E_PLAN_REQUIRED"))
        expected_revision_raw = self._require_field(
            arguments, "expected_revision", "E_EXPECTED_REVISION_REQUIRED"
        )
        document_sha256 = str(
            self._require_field(arguments, "document_sha256", "E_DOCUMENT_SHA256_REQUIRED")
        )
        idempotency_key = str(
            self._require_field(arguments, "idempotency_key", "E_IDEMPOTENCY_KEY_REQUIRED")
        )
        if isinstance(expected_revision_raw, bool) or not isinstance(expected_revision_raw, int):
            raise AgentXError(
                make_problem(
                    code="E_FIELD_TYPE",
                    title="Invalid expected_revision",
                    status=422,
                    detail="expected_revision must be an integer.",
                    retryable=False,
                    recovery_hints=["Copy expected_revision from the plan_handle object."],
                    correlation_id=caller.correlation_id,
                )
            )
        expected_revision = int(expected_revision_raw)
        record = self._bound_plan(plan_id, capability_name, caller)
        if capability.requires_confirmation and arguments.get("confirm_plan_id") != plan_id:
            return LifecycleResult.build(
                phase="apply",
                status="needs_confirmation",
                budget=self.budget_factory(),
                error=ErrorEnvelope.from_items(
                    "E_CONFIRMATION_REQUIRED",
                    "After approval, supply confirm_plan_id matching this plan_id.",
                    [],
                ),
            )
        existing = self.store.get_idempotent(idempotency_key)
        if existing is not None:
            if (
                existing.get("plan_id") != plan_id
                or existing.get("document_sha256") != document_sha256
            ):
                raise AgentXError(
                    make_problem(
                        code="E_IDEMPOTENCY_CONFLICT",
                        title="Idempotency key conflict",
                        status=409,
                        detail="idempotency_key was already used for a different plan or document.",
                        retryable=False,
                        recovery_hints=["Create a new plan to obtain a new idempotency_key."],
                        correlation_id=caller.correlation_id,
                    )
                )
            result = LifecycleResult.from_dict(existing["result"])
            if "data" in existing:
                result.data = existing["data"]
            result.replayed = True
            return result
        if idempotency_key != record.handle.idempotency_key:
            raise AgentXError(
                make_problem(
                    code="E_IDEMPOTENCY_CONFLICT",
                    title="Idempotency key mismatch",
                    status=409,
                    detail="idempotency_key does not match the plan_handle.",
                    retryable=False,
                    recovery_hints=["Use the idempotency_key from the plan_handle."],
                    correlation_id=caller.correlation_id,
                )
            )
        if (
            not _SHA256_RE.match(document_sha256)
            or document_sha256 != record.handle.document_sha256
            or canonical_json_sha256(record.payload) != document_sha256
        ):
            raise AgentXError(
                make_problem(
                    code="E_DOCUMENT_CONFLICT",
                    title="Document conflict",
                    status=409,
                    detail="document_sha256 does not match the planned document snapshot.",
                    retryable=False,
                    recovery_hints=[f"Re-run plan_{capability_name} and apply the returned plan_handle."],
                    correlation_id=caller.correlation_id,
                )
            )
        if expected_revision != record.handle.expected_revision:
            raise AgentXError(
                make_problem(
                    code="E_REVISION_CONFLICT",
                    title="Revision conflict",
                    status=409,
                    detail="expected_revision does not match the planned revision.",
                    retryable=False,
                    recovery_hints=[f"Re-run plan_{capability_name} to refresh expected_revision."],
                    correlation_id=caller.correlation_id,
                )
            )
        budget = self.budget_factory()
        try:
            budget.consume_step()
            current_revision = int(driver.current_revision(record.payload))
            if current_revision != expected_revision:
                raise AgentXError(
                    make_problem(
                        code="E_REVISION_CONFLICT",
                        title="Revision conflict",
                        status=409,
                        detail="The target resource changed after the plan was created.",
                        retryable=False,
                        recovery_hints=[
                            f"Re-run plan_{capability_name} to refresh expected_revision.",
                            "Review the current resource state before applying again.",
                        ],
                        correlation_id=caller.correlation_id,
                    )
                )
            applied = driver.apply(record.payload, caller, expected_revision=expected_revision)
            budget.consume_step()
        except BudgetExceeded as exc:
            return self._budget_abort("apply", budget, exc)
        new_revision = int(driver.current_revision(record.payload))
        result = LifecycleResult.build(
            phase="apply",
            status="ok",
            budget=budget,
            artifacts=[
                {
                    "kind": "document",
                    "sha256": document_sha256,
                    "uri": f"agentx://plans/{plan_id}/apply",
                }
            ],
            data=applied,
        )
        record.applied = True
        record.rolled_back = False
        record.applied_revision = new_revision
        record.applied_result = applied
        record.lifecycle_result = result.to_dict()
        self.store.put_idempotent(
            idempotency_key,
            {
                "plan_id": plan_id,
                "document_sha256": document_sha256,
                "expected_revision": expected_revision,
                "capability_name": capability_name,
                "result": result.to_dict(),
                "data": applied,
            },
        )
        return result

    def verify(
        self,
        capability_name: str,
        arguments: Mapping[str, Any],
        caller: CallerContext,
    ) -> LifecycleResult:
        capability = self._require_mutating_capability(capability_name)
        self._authorize(capability, caller, arguments)
        driver = self._driver_for(capability_name)
        plan_id = str(self._require_field(arguments, "plan_id", "E_PLAN_REQUIRED"))
        record = self._bound_plan(plan_id, capability_name, caller)
        if not record.applied:
            raise AgentXError(
                make_problem(
                    code="E_PLAN_NOT_APPLIED",
                    title="Plan not applied",
                    status=409,
                    detail="Verification requires an applied plan.",
                    retryable=False,
                    recovery_hints=[f"Call apply_{capability_name} before verify_{capability_name}."],
                    correlation_id=caller.correlation_id,
                )
            )
        budget = self.budget_factory()
        try:
            budget.consume_step()
            raw_checks = driver.verify(
                record.payload, caller, record.applied_result, record.snapshot
            )
            budget.consume_step()
        except BudgetExceeded as exc:
            return self._budget_abort("verify", budget, exc)
        report = VerifyReport.build(list(raw_checks))
        report_dict = report.to_dict()
        if report.passed:
            return LifecycleResult.build(
                phase="verify",
                status="ok",
                budget=budget,
                verify_report=report,
                artifacts=[
                    {
                        "kind": "report",
                        "sha256": canonical_json_sha256(report_dict),
                        "uri": f"agentx://plans/{plan_id}/verify",
                    }
                ],
                data=report_dict,
            )
        failing_items: list[ErrorItem] = []
        for index, check in enumerate(report.checks):
            if check.status == "pass" or check.status == "skipped":
                continue
            code = "E_VERIFY_NOT_RUN" if check.status == "not_run" else "E_VERIFY_FAILED"
            failing_items.append(
                ErrorItem(
                    code=code,
                    field_path=json_pointer("checks", index),
                    message=f"Verification check '{check.id}' is {check.status}.",
                    retryable=False,
                    recovery_hint="Inspect verify_report.checks and correct the state.",
                    next_step="correct_input",
                )
            )
        envelope = ErrorEnvelope.from_items(
            "E_VERIFY_FAILED",
            "Verification failed.",
            failing_items,
            retryable=False,
        )
        return LifecycleResult.build(
            phase="verify",
            status="error",
            budget=budget,
            verify_report=report,
            error=envelope,
            data=report_dict,
        )

    def rollback(
        self,
        capability_name: str,
        arguments: Mapping[str, Any],
        caller: CallerContext,
    ) -> LifecycleResult:
        capability = self._require_mutating_capability(capability_name)
        self._authorize(capability, caller, arguments)
        driver = self._driver_for(capability_name)
        plan_id = str(self._require_field(arguments, "plan_id", "E_PLAN_REQUIRED"))
        expected_revision_raw = self._require_field(
            arguments, "expected_revision", "E_EXPECTED_REVISION_REQUIRED"
        )
        if isinstance(expected_revision_raw, bool) or not isinstance(expected_revision_raw, int):
            raise AgentXError(
                make_problem(
                    code="E_FIELD_TYPE",
                    title="Invalid expected_revision",
                    status=422,
                    detail="expected_revision must be an integer.",
                    retryable=False,
                    recovery_hints=["Pass the current resource revision as expected_revision."],
                    correlation_id=caller.correlation_id,
                )
            )
        expected_revision = int(expected_revision_raw)
        record = self._bound_plan(plan_id, capability_name, caller)
        if not record.applied:
            raise AgentXError(
                make_problem(
                    code="E_PLAN_NOT_APPLIED",
                    title="Plan not applied",
                    status=409,
                    detail="Rollback requires an applied plan.",
                    retryable=False,
                    recovery_hints=[f"Call apply_{capability_name} before rollback_{capability_name}."],
                    correlation_id=caller.correlation_id,
                )
            )
        budget = self.budget_factory()
        try:
            budget.consume_step()
            current_revision = int(driver.current_revision(record.payload))
            if current_revision != expected_revision or record.applied_revision != expected_revision:
                raise AgentXError(
                    make_problem(
                        code="E_REVISION_CONFLICT",
                        title="Revision conflict",
                        status=409,
                        detail="The target resource changed after the last apply.",
                        retryable=False,
                        recovery_hints=[
                            "Pass the current resource revision as expected_revision.",
                            f"Re-run plan_{capability_name} if a new change is required.",
                        ],
                        correlation_id=caller.correlation_id,
                    )
                )
            restored = driver.rollback(record.payload, caller, record.snapshot)
            budget.consume_step()
        except BudgetExceeded as exc:
            return self._budget_abort("rollback", budget, exc)
        record.applied = False
        record.rolled_back = True
        record.applied_result = None
        return LifecycleResult.build(
            phase="rollback",
            status="ok",
            budget=budget,
            artifacts=[
                {
                    "kind": "document",
                    "sha256": record.handle.document_sha256,
                    "uri": f"agentx://plans/{plan_id}/rollback",
                }
            ],
            data=restored,
        )

    def execute_phase(
        self,
        phase: str,
        capability_name: str,
        arguments: Mapping[str, Any],
        caller: CallerContext,
    ) -> LifecycleResult:
        dispatch: dict[str, Callable[..., LifecycleResult]] = {
            "plan": self.plan,
            "apply": self.apply,
            "verify": self.verify,
            "rollback": self.rollback,
        }
        handler = dispatch.get(phase)
        if handler is None:
            raise AgentXError(
                make_problem(
                    code="E_LIFECYCLE_PHASE_INVALID",
                    title="Invalid lifecycle phase",
                    status=422,
                    detail=f"Phase '{phase}' is not a supported mutation lifecycle phase.",
                    recovery_hints=["Use one of: plan, apply, verify, rollback."],
                    correlation_id=caller.correlation_id,
                )
            )
        return handler(capability_name, arguments, caller)
