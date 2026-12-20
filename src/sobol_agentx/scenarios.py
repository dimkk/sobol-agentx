"""Declarative value scenarios with dynamic, honest availability status."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from .capabilities import AuthPolicy, CallerContext, CapabilityRegistry

ScenarioStatus = Literal["supported", "gated", "unsupported"]
SCENARIO_STATUSES: frozenset[str] = frozenset({"supported", "gated", "unsupported"})
SCENARIO_ID_PATTERN = r"^[A-Za-z][A-Za-z0-9_-]{0,47}$"
SCENARIO_ID_RE = re.compile(r"\A[A-Za-z][A-Za-z0-9_-]{0,47}\Z")
CAPABILITY_REF_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")


@dataclass(slots=True)
class ScenarioExample:
    """A concrete positive or negative example of a scenario."""

    title: str
    input: dict[str, Any] = field(default_factory=dict)
    expected_outcome: str = ""

    def __post_init__(self) -> None:
        self.title = str(self.title).strip()[:160]
        if not self.title:
            raise ValueError("ScenarioExample.title must not be empty")
        self.input = dict(self.input or {})
        self.expected_outcome = str(self.expected_outcome).strip()[:400]

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "input": self.input,
            "expected_outcome": self.expected_outcome,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ScenarioExample:
        return cls(
            title=data["title"],
            input=dict(data.get("input") or {}),
            expected_outcome=data.get("expected_outcome", ""),
        )


@dataclass(slots=True)
class ScenarioStep:
    """Ordered advice for a caller. Branch keys are observed values or conditions."""

    action: str
    inputs: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    clarify: list[str] = field(default_factory=list)
    branches: dict[str, str] = field(default_factory=dict)
    checks: list[str] = field(default_factory=list)
    recovery: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.action, str) or not self.action.strip():
            raise ValueError("A step requires an action")
        if not isinstance(self.recovery, str) or not isinstance(self.branches, dict):
            raise ValueError("Expected recovery text and a branch mapping")
        for values in (
            self.inputs,
            self.outputs,
            self.clarify,
            self.checks,
            list(self.branches),
            list(self.branches.values()),
        ):
            if not isinstance(values, list) or any(
                not isinstance(v, str) or not v.strip() for v in values
            ):
                raise ValueError("Step entries must be non-empty strings")


@dataclass(slots=True)
class ScenarioGuidance:
    """Optional model-readable advice. Execution stays with the caller."""

    steps: list[ScenarioStep]
    gap_policy: str = ""
    reference: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if (
            not isinstance(self.steps, list)
            or not self.steps
            or not all(isinstance(step, ScenarioStep) for step in self.steps)
        ):
            raise ValueError("Guidance requires one or more ScenarioStep entries")
        if not isinstance(self.reference, dict):
            raise ValueError("Expected a reference mapping")
        if not isinstance(self.gap_policy, str):
            raise ValueError("Expected gap policy text")

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        if not self.reference:
            del result["reference"]
        return result


@dataclass(slots=True)
class Scenario:
    """Value-first scenario description without a prescribed tool workflow."""

    id: str
    title: str
    human_value: str
    preconditions: list[str] = field(default_factory=list)
    required_inputs: list[str] = field(default_factory=list)
    capability_refs: list[str] = field(default_factory=list)
    examples: list[ScenarioExample] = field(default_factory=list)
    counterexamples: list[ScenarioExample] = field(default_factory=list)
    acceptance_criteria: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    required_flags: list[str] = field(default_factory=list)
    required_permissions: list[str] = field(default_factory=list)
    explicit_status: ScenarioStatus | None = None
    status_reason: str | None = None
    guidance: ScenarioGuidance | None = None
    number: str | None = None
    kind: str | None = None
    expected_outcome: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in (None, "user_goal", "technical_operation"):
            raise ValueError("Invalid scenario kind")
        if self.kind == "user_goal" and (
            not isinstance(self.expected_outcome, str)
            or not self.expected_outcome.strip()
            or not isinstance(self.acceptance_criteria, (list, tuple))
            or not self.acceptance_criteria
            or not all(isinstance(item, str) and item.strip() for item in self.acceptance_criteria)
        ):
            raise ValueError("User goals require an expected outcome and acceptance criteria")
        if self.number is not None:
            if not isinstance(self.number, str) or not re.fullmatch(r"[0-9]+", self.number):
                raise ValueError("Expected a numeric scenario number")
            self.number = self.number.zfill(2)
        if self.guidance is not None and not isinstance(self.guidance, ScenarioGuidance):
            raise ValueError("Expected ScenarioGuidance")
        if not SCENARIO_ID_RE.match(self.id):
            raise ValueError(
                "Scenario id must match " + SCENARIO_ID_PATTERN + ": " + repr(self.id)
            )
        self.title = str(self.title).strip()[:120]
        self.human_value = str(self.human_value).strip()[:400]
        if not self.title or not self.human_value:
            raise ValueError(f"Scenario {self.id!r} requires title and human_value")
        for ref in self.capability_refs:
            if not CAPABILITY_REF_RE.match(ref):
                raise ValueError(f"Invalid capability_ref {ref!r} in scenario {self.id!r}")
        if self.explicit_status is not None and self.explicit_status not in SCENARIO_STATUSES:
            raise ValueError(f"Invalid explicit_status: {self.explicit_status!r}")
        self.preconditions = [str(item) for item in self.preconditions]
        self.required_inputs = [str(item) for item in self.required_inputs]
        self.capability_refs = list(dict.fromkeys(self.capability_refs))
        self.acceptance_criteria = [str(item) for item in self.acceptance_criteria]
        self.tags = [str(item) for item in self.tags]
        self.required_flags = [str(item) for item in self.required_flags]
        self.required_permissions = [str(item) for item in self.required_permissions]
        self.examples = [
            item if isinstance(item, ScenarioExample) else ScenarioExample.from_dict(dict(item))
            for item in self.examples
        ]
        self.counterexamples = [
            item if isinstance(item, ScenarioExample) else ScenarioExample.from_dict(dict(item))
            for item in self.counterexamples
        ]
        if self.status_reason is not None:
            self.status_reason = str(self.status_reason)[:1024]

    def to_summary(self, status: ScenarioStatus, reason: str | None) -> dict[str, Any]:
        return {
            "id": self.id,
            **({"kind": self.kind} if self.kind is not None else {}),
            **({"expected_outcome": self.expected_outcome} if self.expected_outcome else {}),
            **({"acceptance_criteria": list(self.acceptance_criteria)}
               if self.kind == "user_goal" else {}),
            **({"number": self.number} if self.number is not None else {}),
            "title": self.title,
            "human_value": self.human_value,
            "status": status,
            "reason": reason,
            "tags": list(self.tags),
            **({"guidance": self.guidance.to_dict()} if self.guidance else {}),
        }

    def to_detail(self, status: ScenarioStatus, reason: str | None) -> dict[str, Any]:
        data = self.to_summary(status, reason)
        data.update(
            {
                "preconditions": list(self.preconditions),
                "required_inputs": list(self.required_inputs),
                "capability_refs": list(self.capability_refs),
                "examples": [example.to_dict() for example in self.examples],
                "counterexamples": [example.to_dict() for example in self.counterexamples],
                "acceptance_criteria": list(self.acceptance_criteria),
                "required_flags": list(self.required_flags),
                "required_permissions": list(self.required_permissions),
                "status_reason": reason,
            }
        )
        return data


@dataclass(slots=True)
class ScenarioResolution:
    """A scenario paired with its dynamically resolved availability."""

    scenario: Scenario
    status: ScenarioStatus
    reason: str | None = None

    @property
    def available(self) -> bool:
        return self.status == "supported"

    def summary(self) -> dict[str, Any]:
        return self.scenario.to_summary(self.status, self.reason)

    def detail(self) -> dict[str, Any]:
        return self.scenario.to_detail(self.status, self.reason)

    def examples(self) -> dict[str, Any]:
        return {
            "scenario_id": self.scenario.id,
            "status": self.status,
            "reason": self.reason,
            "examples": [example.to_dict() for example in self.scenario.examples],
            "counterexamples": [example.to_dict() for example in self.scenario.counterexamples],
        }


class ScenarioRegistry:
    """Registry that computes scenario status from live capabilities and permissions."""

    def __init__(self) -> None:
        self._scenarios: dict[str, Scenario] = {}

    def register(self, scenario: Scenario) -> Scenario:
        if scenario.id in self._scenarios:
            raise ValueError(f"Scenario already registered: {scenario.id!r}")
        self._scenarios[scenario.id] = scenario
        return scenario

    def get(self, scenario_id: str) -> Scenario | None:
        return self._scenarios.get(scenario_id)

    def all(self) -> list[Scenario]:
        return list(self._scenarios.values())

    def ids(self) -> list[str]:
        return list(self._scenarios.keys())

    @staticmethod
    def resolve_one(
        scenario: Scenario,
        capabilities: CapabilityRegistry,
        policy: AuthPolicy,
        caller: CallerContext,
    ) -> ScenarioResolution:
        if scenario.explicit_status == "unsupported":
            return ScenarioResolution(
                scenario, "unsupported", scenario.status_reason or "explicit_unsupported"
            )
        for ref in scenario.capability_refs:
            if capabilities.get(ref) is None:
                return ScenarioResolution(scenario, "unsupported", f"missing_capability:{ref}")
        for ref in scenario.capability_refs:
            capability = capabilities.get(ref)
            assert capability is not None
            if not capability.enabled:
                return ScenarioResolution(scenario, "gated", f"capability_disabled:{ref}")
        for flag in scenario.required_flags:
            if flag not in caller.feature_flags:
                return ScenarioResolution(scenario, "gated", f"feature_flag_disabled:{flag}")
        for permission in scenario.required_permissions:
            if permission not in caller.permissions and "*" not in caller.permissions:
                return ScenarioResolution(
                    scenario, "gated", f"permission_denied:missing_permission:{permission}"
                )
        for ref in scenario.capability_refs:
            capability = capabilities.get(ref)
            assert capability is not None
            decision = policy.authorize(caller, capability, {})
            if not decision.allowed:
                return ScenarioResolution(
                    scenario, "gated", f"permission_denied:{decision.reason or 'denied'}"
                )
        if scenario.explicit_status == "gated":
            return ScenarioResolution(scenario, "gated", scenario.status_reason or "explicit_gated")
        return ScenarioResolution(scenario, "supported", None)

    def resolve(
        self,
        scenario_id: str,
        capabilities: CapabilityRegistry,
        policy: AuthPolicy,
        caller: CallerContext,
    ) -> ScenarioResolution:
        scenario = self._scenarios.get(scenario_id)
        if scenario is None:
            raise KeyError(scenario_id)
        return self.resolve_one(scenario, capabilities, policy, caller)

    def resolve_all(
        self,
        capabilities: CapabilityRegistry,
        policy: AuthPolicy,
        caller: CallerContext,
    ) -> list[ScenarioResolution]:
        return [
            self.resolve_one(scenario, capabilities, policy, caller)
            for scenario in self._scenarios.values()
        ]

    def catalog(
        self,
        capabilities: CapabilityRegistry,
        policy: AuthPolicy,
        caller: CallerContext,
        *,
        include_unavailable: bool = True,
        tag: str | None = None,
    ) -> dict[str, Any]:
        resolutions = self.resolve_all(capabilities, policy, caller)
        counts = {"supported": 0, "gated": 0, "unsupported": 0}
        for resolution in resolutions:
            counts[resolution.status] += 1
        selected: list[dict[str, Any]] = []
        for resolution in resolutions:
            if tag is not None and tag not in resolution.scenario.tags:
                continue
            if not include_unavailable and resolution.status != "supported":
                continue
            selected.append(resolution.summary())
        return {
            "scenarios": selected,
            "counts": counts,
            "total": len(selected),
            "include_unavailable": bool(include_unavailable),
            "tag": tag,
        }

    def detail(
        self,
        scenario_id: str,
        capabilities: CapabilityRegistry,
        policy: AuthPolicy,
        caller: CallerContext,
    ) -> dict[str, Any]:
        resolution = self.resolve(scenario_id, capabilities, policy, caller)
        return resolution.detail()

    def examples(
        self,
        scenario_id: str,
        capabilities: CapabilityRegistry,
        policy: AuthPolicy,
        caller: CallerContext,
    ) -> dict[str, Any]:
        resolution = self.resolve(scenario_id, capabilities, policy, caller)
        return resolution.examples()

    def supported_ids(
        self,
        capabilities: CapabilityRegistry,
        policy: AuthPolicy,
        caller: CallerContext,
    ) -> list[str]:
        return [
            resolution.scenario.id
            for resolution in self.resolve_all(capabilities, policy, caller)
            if resolution.status == "supported"
        ]

    def instructions(
        self,
        capabilities: CapabilityRegistry,
        policy: AuthPolicy,
        caller: CallerContext,
        *,
        max_chars: int = 2048,
        header: str = "",
    ) -> str:
        """Build a compact bounded instructions summary for cold-start discovery."""
        resolutions = self.resolve_all(capabilities, policy, caller)
        supported = [item for item in resolutions if item.status == "supported"]
        gated = [item for item in resolutions if item.status == "gated"]
        unsupported = [item for item in resolutions if item.status == "unsupported"]
        lines: list[str] = []
        if header.strip():
            lines.extend(header.strip().splitlines())
        if supported:
            lines.append("Available scenarios:")
            for item in supported:
                lines.append(f"- {item.scenario.id}: {item.scenario.human_value}")
        else:
            lines.append("No scenario is currently available for this caller.")
        if gated:
            lines.append("Gated scenarios (not available now):")
            for item in gated:
                lines.append(f"- {item.scenario.id}: {item.reason}")
        if unsupported:
            lines.append("Unsupported scenarios (do not offer):")
            for item in unsupported:
                lines.append(f"- {item.scenario.id}: {item.reason}")
        lines.append(
            "Discover with agentx_discover or resource agentx://scenarios; "
            "load examples with agentx_scenario_detail."
        )
        text = "\n".join(lines).strip()
        if len(text) <= max_chars and len(text.encode("utf-8")) <= max_chars:
            return text
        suffix = "\n..."
        budget_bytes = max(16, max_chars - len(suffix.encode("utf-8")))
        encoded = text.encode("utf-8")[:budget_bytes]
        clipped = encoded.decode("utf-8", errors="ignore")[: max(16, max_chars - len(suffix))].rstrip()
        if "\n" in clipped:
            clipped = clipped.rsplit("\n", 1)[0].rstrip()
        result = clipped + suffix
        while len(result.encode("utf-8")) > max_chars and clipped:
            clipped = clipped[:-1].rstrip()
            result = clipped + suffix
        return result[:max_chars]
