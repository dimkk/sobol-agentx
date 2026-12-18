"""Public, product-wide declarations independent of individual scenarios."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal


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
class ProductVerification:
    """Declared product evidence. A successful example cannot set this status."""

    method: str
    criteria: tuple[str, ...]
    status: Literal["NOT_RUN", "PASSED", "FAILED"] = "NOT_RUN"
    evidence: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _text(self.method)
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
        return {
            "method": self.method,
            "criteria": list(self.criteria),
            "status": self.status,
            "evidence": list(self.evidence),
        }
