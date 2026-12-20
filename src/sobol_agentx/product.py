"""Public, product-wide declarations independent of individual scenarios."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
from typing import Any, Literal

from .schema import validate_runtime


def _text(value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected non-empty contract text")


@dataclass(frozen=True, slots=True)
class ProductValue:
    """Who benefits, what changes, why it matters and what remains outside scope."""

    audience: str
    outcome: str
    why: str
    not_for: str

    def __post_init__(self) -> None:
        for value in (self.audience, self.outcome, self.why, self.not_for):
            _text(value)

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class EmpiricalComparison:
    """One paired evaluation. Unknown quantities stay absent until measured."""

    comparison_id: str
    scenario: str
    protocol_ref: str
    baseline_arm: str = "Plain Model [system prompt + skills]"
    product_arm: str = "Same Model + Product"
    models: tuple[str, ...] = ()
    run_date: str | None = None
    commit_or_config: str | None = None
    repetitions: int | None = None
    status: Literal["PASS", "PARTIAL", "FAIL", "NOT_RUN"] = "NOT_RUN"
    outcome_summary: str | None = None
    time_tokens_cost: str | None = None
    violations_and_drift: str | None = None
    human_intervention: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.models, (tuple, list)):
            raise ValueError("Expected model identifiers with versions and effort")
        object.__setattr__(self, "models", tuple(self.models))
        for item in (
            self.comparison_id,
            self.scenario,
            self.protocol_ref,
            self.baseline_arm,
            self.product_arm,
            *self.models,
        ):
            _text(item)
        if self.status not in ("PASS", "PARTIAL", "FAIL", "NOT_RUN"):
            raise ValueError("Invalid comparison status")
        for field in (
            self.run_date,
            self.commit_or_config,
            self.outcome_summary,
            self.time_tokens_cost,
            self.violations_and_drift,
            self.human_intervention,
        ):
            if field is not None:
                _text(field)
        if self.status == "NOT_RUN":
            if any(
                v is not None
                for v in (
                    self.run_date,
                    self.repetitions,
                    self.time_tokens_cost,
                    self.violations_and_drift,
                    self.human_intervention,
                )
            ):
                raise ValueError("Unrun comparisons cannot report measurements")
        elif (
            not self.models
            or not self.run_date
            or not self.commit_or_config
            or not self.outcome_summary
            or type(self.repetitions) is not int
            or self.repetitions < 1
        ):
            raise ValueError("Measured comparisons require provenance, repetitions and an outcome")

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "models": list(self.models)}


@dataclass(frozen=True, slots=True)
class ProductVerification:
    """Declared product evidence. A successful example cannot set this status."""

    method: str
    criteria: tuple[str, ...]
    status: Literal["NOT_RUN", "PASSED", "FAILED"] = "NOT_RUN"
    evidence: tuple[str, ...] = ()
    comparisons: tuple[EmpiricalComparison, ...] = ()
    runtime_conformance: dict[str, Any] | None = None
    scenario_attestations: tuple[dict[str, Any], ...] = ()

    def __post_init__(self) -> None:
        if self.runtime_conformance is not None:
            validate_runtime(self.runtime_conformance)
            object.__setattr__(self, "runtime_conformance", deepcopy(self.runtime_conformance))
        object.__setattr__(self, "scenario_attestations", deepcopy(tuple(self.scenario_attestations)))
        _text(self.method)
        if not isinstance(self.comparisons, (list, tuple)) or not all(
            isinstance(c, EmpiricalComparison) for c in self.comparisons
        ):
            raise ValueError("Expected empirical comparisons")
        object.__setattr__(self, "comparisons", tuple(self.comparisons))
        if len({c.comparison_id for c in self.comparisons}) != len(self.comparisons):
            raise ValueError("Duplicate comparison id")
        if (
            not isinstance(self.criteria, (tuple, list))
            or not self.criteria
            or not isinstance(self.evidence, (tuple, list))
        ):
            raise ValueError("Expected criteria and evidence sequences with at least one criterion")
        object.__setattr__(self, "criteria", tuple(self.criteria))
        object.__setattr__(self, "evidence", tuple(self.evidence))
        for item in (*self.criteria, *self.evidence):
            _text(item)
        if self.status not in ("NOT_RUN", "PASSED", "FAILED"):
            raise ValueError("Invalid verification status")
        if bool(self.evidence) != (self.status != "NOT_RUN"):
            raise ValueError("PASSED and FAILED require evidence. NOT_RUN excludes evidence.")

    def to_dict(self) -> dict[str, Any]:
        data = self._summary()
        if self.runtime_conformance is not None:
            data["runtime_conformance"] = deepcopy(self.runtime_conformance)
        if self.scenario_attestations:
            data["scenario_attestations"] = deepcopy(list(self.scenario_attestations))
        if self.comparisons:
            data["comparisons"] = [c.to_dict() for c in self.comparisons]
        return data

    def _summary(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "criteria": list(self.criteria),
            "status": self.status,
            "evidence": list(self.evidence),
        }

    def index_summary(self) -> dict[str, Any]:
        """Keep the compact summary independent of instance count."""
        data = self._summary()
        if self.runtime_conformance is not None:
            data["drift_status"] = self.runtime_conformance["drift_status"]
            data["freshness"] = deepcopy(self.runtime_conformance["freshness"])
        return data
