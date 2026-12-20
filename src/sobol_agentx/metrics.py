"""Local opt-in metrics, CpAO and quantiles with fail-closed semantics."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from .schema import matching_observations, validate_document

_LIVE_CLASSES = ("live_paired_eval", "live_acceptance")

Outcome = Literal["accepted", "rejected", "not_run"]

_RUN_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{8,64}$")
_SCENARIO_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,47}$")
_EFFORT_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_EFFORT_ACTUAL_RE = re.compile(r"^([a-z][a-z0-9_-]{0,31}|not_supported)$")
_WORKLOAD_GRADES: frozenset[str] = frozenset({"LOW", "MID", "HIGH"})


@dataclass(slots=True)
class Tokens:
    """Token usage aligned with ``telemetry-event.schema.json``."""

    input: int = 0
    output: int = 0
    cached: int = 0
    reasoning: int = 0

    def __post_init__(self) -> None:
        for name in ("input", "output", "cached", "reasoning"):
            value = int(getattr(self, name))
            if value < 0:
                raise ValueError(f"tokens.{name} must be >= 0")
            setattr(self, name, value)

    @property
    def total(self) -> int:
        return self.input + self.output + self.cached + self.reasoning

    def to_dict(self) -> dict[str, int]:
        return {
            "input": self.input,
            "output": self.output,
            "cached": self.cached,
            "reasoning": self.reasoning,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> Tokens:
        raw = data or {}
        return cls(
            input=int(raw.get("input", 0)),
            output=int(raw.get("output", 0)),
            cached=int(raw.get("cached", 0)),
            reasoning=int(raw.get("reasoning", 0)),
        )


@dataclass(slots=True)
class TelemetryEvent:
    """De-identified run record matching ``telemetry-event.schema.json``."""

    run_id: str
    run_status: Literal["RUN", "NOT_RUN"] = "NOT_RUN"
    quality_verdict: Literal["PASS", "FAIL", "NOT_EVALUATED"] = "NOT_EVALUATED"
    grade: Literal["LOW", "MID", "HIGH"] = "MID"
    reasoning_effort_requested: str = "medium"
    effort_supported: bool = False
    effort_actual: str = "not_supported"
    tokens: Tokens | Mapping[str, Any] = field(default_factory=Tokens)
    task_cost_usd: float | Literal["UNKNOWN", "NOT_RUN"] | None = None
    iar: float | None = None
    false_success: bool | None = None
    scenario_id: str | None = None
    event_version: int = 1
    goal_scope_id: str | None = None
    goal_summary: str | None = None
    verified_user_goal_attainment: str | None = None
    independent_acceptance: dict[str, Any] | None = None
    duration_ms: float | str | None = None
    quality: dict[str, Any] | None = None
    user_effort: dict[str, Any] | None = None
    runtime_provenance: dict[str, Any] | None = None
    baseline_cohort: str | None = None
    evidence_class: str | None = None

    def __post_init__(self) -> None:
        if not _RUN_ID_RE.match(str(self.run_id)):
            raise ValueError("run_id must match ^[A-Za-z0-9._:-]{8,64}$")
        if self.run_status not in {"RUN", "NOT_RUN"}:
            raise ValueError(f"Unsupported run_status: {self.run_status!r}")
        if self.grade not in _WORKLOAD_GRADES:
            raise ValueError(f"Unsupported grade: {self.grade!r}")
        if not _EFFORT_RE.match(str(self.reasoning_effort_requested)):
            raise ValueError("reasoning_effort_requested must match ^[a-z][a-z0-9_-]{0,31}$")
        self.effort_supported = bool(self.effort_supported)
        self.effort_actual = str(self.effort_actual)
        if not _EFFORT_ACTUAL_RE.match(self.effort_actual):
            raise ValueError("effort_actual does not match the schema pattern")
        if not self.effort_supported and self.effort_actual != "not_supported":
            raise ValueError("effort_supported=false requires effort_actual='not_supported'")
        if self.effort_supported and self.effort_actual == "not_supported":
            raise ValueError("effort_supported=true forbids effort_actual='not_supported'")
        if self.run_status == "NOT_RUN":
            if self.quality_verdict != "NOT_EVALUATED":
                raise ValueError("run_status=NOT_RUN requires quality_verdict=NOT_EVALUATED")
            self.iar = None
            self.false_success = None
        elif self.quality_verdict == "NOT_EVALUATED":
            raise ValueError("run_status=RUN requires an evaluated quality_verdict")
        elif self.quality_verdict in {"PASS", "FAIL"}:
            if self.iar is None or self.false_success is None:
                raise ValueError("an evaluated verdict requires iar and false_success")
            iar_value = float(self.iar)
            if math.isnan(iar_value) or iar_value < 0 or iar_value > 100:
                raise ValueError("iar must be within [0, 100]")
            self.iar = iar_value
            self.false_success = bool(self.false_success)
        else:
            raise ValueError(f"Unsupported quality_verdict: {self.quality_verdict!r}")
        if not isinstance(self.tokens, Tokens):
            self.tokens = Tokens.from_dict(dict(self.tokens))
        if self.scenario_id is not None and not _SCENARIO_ID_RE.match(str(self.scenario_id)):
            raise ValueError("scenario_id must match ^[A-Za-z][A-Za-z0-9_-]{0,47}$")
        errors = validate_document(self.to_dict(), "telemetry-event").errors
        if errors:
            raise ValueError(f"Invalid telemetry field {errors[0].field_path}")

    def accepts_goal(
        self, goal_scope_id: str, observations=(), *,
        required_components: Mapping[str, str] | None = None, now=None,
    ) -> bool:
        """Check one event against its runtime and any additional pinned components."""
        if required_components is not None and not required_components:
            return False
        matched = matching_observations(
            observations, goal_scope_id, required_components or {}, now=now
        )
        return self._matches_goal(goal_scope_id, matched)

    def _matches_goal(self, goal_scope_id, matched) -> bool:
        provenance = self.runtime_provenance
        if (
            self.verified_user_goal_attainment != "PASSED"
            or self.evidence_class not in _LIVE_CLASSES
            or self.goal_scope_id != goal_scope_id
            or not provenance
            or validate_document(self.to_dict(), "telemetry-event").errors
        ):
            return False
        runtime = matched.get(provenance["runtime_artifact_id"])
        return runtime is not None and all(runtime.get(k) == v for k, v in provenance.items())

    @classmethod
    def not_run(
        cls,
        run_id: str,
        *,
        grade: Literal["LOW", "MID", "HIGH"] = "MID",
        scenario_id: str | None = None,
        reasoning_effort_requested: str = "medium",
        effort_supported: bool = False,
        effort_actual: str = "not_supported",
    ) -> TelemetryEvent:
        return cls(
            run_id=run_id,
            run_status="NOT_RUN",
            quality_verdict="NOT_EVALUATED",
            grade=grade,
            reasoning_effort_requested=reasoning_effort_requested,
            effort_supported=effort_supported,
            effort_actual=effort_actual,
            scenario_id=scenario_id,
        )

    def to_dict(self) -> dict[str, Any]:
        assert isinstance(self.tokens, Tokens)
        data: dict[str, Any] = {
            "event_version": self.event_version,
            "run_id": self.run_id,
        }
        if self.scenario_id is not None:
            data["scenario_id"] = self.scenario_id
        data.update(
            {
                "run_status": self.run_status,
                "quality_verdict": self.quality_verdict,
                "grade": self.grade,
                "reasoning_effort_requested": self.reasoning_effort_requested,
                "effort_supported": self.effort_supported,
                "effort_actual": self.effort_actual,
                "tokens": self.tokens.to_dict(),
                "task_cost_usd": self.task_cost_usd,
                "iar": self.iar,
                "false_success": self.false_success,
            }
        )
        for name in _PRODUCT_FIELDS:
            value = getattr(self, name)
            if value is not None or (name == "baseline_cohort" and self.event_version == 2):
                data[name] = value
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TelemetryEvent:
        if data.get("event_version") == 2:
            errors = validate_document(dict(data), "telemetry-event").errors
            if errors:
                raise ValueError(f"Invalid telemetry field {errors[0].field_path}")
        return cls(
            run_id=str(data["run_id"]),
            run_status=data.get("run_status", "NOT_RUN"),
            quality_verdict=data.get("quality_verdict", "NOT_EVALUATED"),
            grade=data.get("grade", "MID"),
            reasoning_effort_requested=data.get("reasoning_effort_requested", "medium"),
            effort_supported=bool(data.get("effort_supported", False)),
            effort_actual=data.get("effort_actual", "not_supported"),
            tokens=Tokens.from_dict(data.get("tokens")),
            task_cost_usd=data.get("task_cost_usd"),
            event_version=data.get("event_version", 1),
            **{name: data.get(name) for name in _PRODUCT_FIELDS},
            iar=data.get("iar"),
            false_success=data.get("false_success"),
            scenario_id=data.get("scenario_id"),
        )


_PRODUCT_FIELDS = (
    "goal_scope_id", "goal_summary", "verified_user_goal_attainment", "independent_acceptance",
    "duration_ms", "quality", "user_effort", "runtime_provenance", "baseline_cohort",
    "evidence_class",
)


def accepts_product(
    contract: Mapping[str, Any],
    goal_scope_id: str,
    events: Iterable[TelemetryEvent],
    observations: Iterable[Mapping[str, Any]],
    *,
    required_scenario_ids: Iterable[str],
    required_components: Mapping[str, str],
    now=None,
) -> bool:
    """Check a full contract against the release's independently pinned goals and digests.

    Supply trusted events and observations for this release. A discovery subset or
    an event passing its individual runtime check cannot establish product readiness.
    """
    required = set(required_scenario_ids)
    if (
        not required
        or not required_components
        or validate_document(contract, "agentx-contract.v2").errors
    ):
        return False
    scenarios = contract["scenarios"]
    verification = contract["verification"]
    goals = {s["id"] for s in scenarios if s.get("kind") == "user_goal"}
    if (
        contract["provenance"] != "LIVE"
        or contract.get("tag") is not None
        or not contract.get("include_unavailable", True)
        or contract.get("total", len(scenarios)) != len(scenarios)
        or any("kind" not in s for s in scenarios)
        or len({s["id"] for s in scenarios}) != len(scenarios)
        or ("counts" in contract and sum(contract["counts"].values()) != len(scenarios))
        or goals != required
        or any(s["status"] != "supported" for s in scenarios if s["id"] in goals)
        or verification["status"] != "PASSED"
    ):
        return False

    target = verification["runtime_conformance"]
    component = target["runtime_artifact_id"]
    current = matching_observations(observations, goal_scope_id, required_components, now=now)
    if (
        component not in required_components
        or not matching_observations([target], goal_scope_id, {}, now=now)
        or component not in current
        or any(
            current[component].get(key) != target[key]
            for key in (
                "artifact_digest", "config_digest", "attestation_mode", "source_ref",
                "dynamic_policy_digest", "secret_binding_id",
            )
            if key in target
        )
    ):
        return False

    attestations = {}
    seen = set()
    for item in verification["scenario_attestations"]:
        scenario = item["scenario_id"]
        if scenario not in goals or item["evidence_class"] not in _LIVE_CLASSES:
            continue
        if (
            scenario in attestations
            or not item.get("attestation_id")
            or item["attestation_id"] in seen
            or item["user_goal_attainment"]["status"] != "PASSED"
            or item.get("runtime_digest") != target["loaded_revision_digest"]
        ):
            return False
        seen.add(item["attestation_id"])
        attestations[scenario] = item["evidence_class"]

    covered = set()
    for event in events:
        if event.scenario_id not in goals:
            continue
        if (
            event.scenario_id in covered
            or event.evidence_class != attestations.get(event.scenario_id)
            or not event._matches_goal(goal_scope_id, current)
            or event.runtime_provenance["runtime_artifact_id"] != component
        ):
            return False
        covered.add(event.scenario_id)
    return covered == goals


def percentile(values: Iterable[float], q: float) -> float | None:
    """Linear-interpolated percentile; returns None for empty input."""
    data = sorted(float(value) for value in values)
    if not data:
        return None
    if q <= 0:
        return data[0]
    if q >= 100:
        return data[-1]
    position = (len(data) - 1) * (q / 100.0)
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return data[lower]
    weight = position - lower
    return data[lower] * (1.0 - weight) + data[upper] * weight


def p50(values: Iterable[float]) -> float | None:
    return percentile(values, 50)


def p95(values: Iterable[float]) -> float | None:
    return percentile(values, 95)


@dataclass(slots=True)
class MetricSample:
    """One local observation for a scenario outcome."""

    scenario_id: str
    outcome: Outcome = "not_run"
    calls: int = 1
    rounds: int = 1
    errors: int = 0
    latency_ms: float | None = None
    tokens: int | None = None
    cost_usd: float | None = None
    human_interventions: int = 0

    def __post_init__(self) -> None:
        if self.outcome not in {"accepted", "rejected", "not_run"}:
            raise ValueError(f"Unsupported outcome: {self.outcome!r}")
        self.calls = max(0, int(self.calls))
        self.rounds = max(0, int(self.rounds))
        self.errors = max(0, int(self.errors))
        self.human_interventions = max(0, int(self.human_interventions))
        if self.cost_usd is not None and float(self.cost_usd) < 0:
            raise ValueError("cost_usd must be >= 0")
        if self.latency_ms is not None and float(self.latency_ms) < 0:
            raise ValueError("latency_ms must be >= 0")
        if self.tokens is not None and int(self.tokens) < 0:
            raise ValueError("tokens must be >= 0")


class MetricsCollector:
    """Strictly local, opt-in scenario metrics collector."""

    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = bool(enabled)
        self.samples: list[MetricSample] = []

    def record(self, sample: MetricSample) -> None:
        if self.enabled:
            self.samples.append(sample)

    def record_outcome(
        self,
        scenario_id: str,
        outcome: Outcome,
        *,
        calls: int = 1,
        rounds: int = 1,
        errors: int = 0,
        latency_ms: float | None = None,
        tokens: int | None = None,
        cost_usd: float | None = None,
        human_interventions: int = 0,
    ) -> MetricSample:
        sample = MetricSample(
            scenario_id=scenario_id,
            outcome=outcome,
            calls=calls,
            rounds=rounds,
            errors=errors,
            latency_ms=latency_ms,
            tokens=tokens,
            cost_usd=cost_usd,
            human_interventions=human_interventions,
        )
        self.record(sample)
        return sample

    @property
    def calls(self) -> int:
        return sum(sample.calls for sample in self.samples)

    @property
    def rounds(self) -> int:
        return sum(sample.rounds for sample in self.samples)

    @property
    def errors(self) -> int:
        return sum(sample.errors for sample in self.samples)

    @property
    def human_interventions(self) -> int:
        return sum(sample.human_interventions for sample in self.samples)

    @property
    def accepted_outcomes(self) -> int:
        return sum(1 for sample in self.samples if sample.outcome == "accepted")

    @property
    def rejected_outcomes(self) -> int:
        return sum(1 for sample in self.samples if sample.outcome == "rejected")

    @property
    def not_evaluated_count(self) -> int:
        return sum(1 for sample in self.samples if sample.outcome == "not_run")

    @property
    def evaluated_count(self) -> int:
        return self.accepted_outcomes + self.rejected_outcomes

    @property
    def failure_share(self) -> float | None:
        if self.evaluated_count == 0:
            return None
        return self.rejected_outcomes / self.evaluated_count

    @property
    def iar(self) -> float | None:
        if self.evaluated_count == 0:
            return None
        assert self.failure_share is not None
        return 100.0 * (1.0 - self.failure_share)

    @property
    def cpao(self) -> float | None:
        if self.accepted_outcomes == 0:
            return None
        costs = [
            float(sample.cost_usd)
            for sample in self.samples
            if sample.cost_usd is not None and sample.outcome in {"accepted", "rejected"}
        ]
        if not costs:
            return None
        return sum(costs) / self.accepted_outcomes

    @property
    def total_cost_usd(self) -> float:
        return sum(float(sample.cost_usd) for sample in self.samples if sample.cost_usd is not None)

    @property
    def tokens_per_accepted_outcome(self) -> float | None:
        if self.accepted_outcomes == 0:
            return None
        tokens = [float(sample.tokens) for sample in self.samples if sample.tokens is not None]
        if not tokens:
            return None
        return sum(tokens) / self.accepted_outcomes

    def _evaluated_samples(self) -> list[MetricSample]:
        return [sample for sample in self.samples if sample.outcome != "not_run"]

    def latency_p50(self) -> float | None:
        return p50(
            sample.latency_ms for sample in self._evaluated_samples() if sample.latency_ms is not None
        )

    def latency_p95(self) -> float | None:
        return p95(
            sample.latency_ms for sample in self._evaluated_samples() if sample.latency_ms is not None
        )

    def rounds_p50(self) -> float | None:
        return p50(sample.rounds for sample in self._evaluated_samples())

    def rounds_p95(self) -> float | None:
        return p95(sample.rounds for sample in self._evaluated_samples())

    def tokens_p50(self) -> float | None:
        return p50(
            sample.tokens for sample in self._evaluated_samples() if sample.tokens is not None
        )

    def tokens_p95(self) -> float | None:
        return p95(
            sample.tokens for sample in self._evaluated_samples() if sample.tokens is not None
        )

    def to_summary(self) -> dict[str, Any]:
        return {
            "samples": len(self.samples),
            "calls": self.calls,
            "rounds": self.rounds,
            "errors": self.errors,
            "accepted_outcomes": self.accepted_outcomes,
            "rejected_outcomes": self.rejected_outcomes,
            "not_evaluated_count": self.not_evaluated_count,
            "failure_share": self.failure_share,
            "iar": self.iar,
            "cpao": self.cpao,
            "total_cost_usd": self.total_cost_usd,
            "tokens_per_accepted_outcome": self.tokens_per_accepted_outcome,
            "human_interventions": self.human_interventions,
            "latency_p50": self.latency_p50(),
            "latency_p95": self.latency_p95(),
            "rounds_p50": self.rounds_p50(),
            "rounds_p95": self.rounds_p95(),
            "tokens_p50": self.tokens_p50(),
            "tokens_p95": self.tokens_p95(),
        }
