"""Reproducible paired live inference evaluation scaffold for AgentX.

Implements the value-first KPI hierarchy and paired live protocol defined in
``docs/BENCHMARK_METHODS.md`` using Python standard library modules only:

- **Level 1 (Primary — North Star):** Verified User Goal Attainment
  (``goal_attainment_rate``), measured strictly separately from outcome quality.
- **Level 2 (Secondary — Subordinate Details):** Quality & User Effort
  (``outcome_quality_score``, ``contract_violations``, ``user_clarification_turns``),
  Speed (all-tasks and attained-only latency), and Cost / Efficiency (all-tasks,
  explicit failed-goal spend, and attained-only spend with ``unknown != 0``).
- Never masks failed goals inside success-only averages.
- Marks all illustrative numeric reference thresholds strictly as
  ``PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED`` when unmeasured and
  ``PROPOSED / NOT_YET_APPROVED`` until owner approval.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean, median
from typing import Any, Literal

PROTOCOL_VERSION = "paired-live-eval-v2"
ARM_BASELINE: Literal["baseline_mcp"] = "baseline_mcp"
ARM_AGENTX: Literal["agentx"] = "agentx"
ARMS: tuple[Literal["baseline_mcp"], Literal["agentx"]] = (ARM_BASELINE, ARM_AGENTX)

KPI_LEVEL_PRIMARY: Literal["PRIMARY_NORTH_STAR"] = "PRIMARY_NORTH_STAR"
KPI_LEVEL_SECONDARY: Literal["SECONDARY_DETAIL"] = "SECONDARY_DETAIL"

THRESHOLD_STATUS_PROPOSED = "PROPOSED / NOT_YET_APPROVED"
KPI_STATUS_NOT_MEASURED = "PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED"
KPI_STATUS_UNDERPOWERED = "UNDERPOWERED / NOT_CONFIRMED"
KPI_STATUS_MEASURED_MEETS_PROPOSED = "MEASURED (MEETS PROPOSED REF; NOT YET APPROVED)"
KPI_STATUS_MEASURED_BELOW_PROPOSED = "MEASURED (BELOW PROPOSED REF; NOT YET APPROVED)"
KPI_STATUS_MEASURED_INFO = "MEASURED (NO NUMERIC THRESHOLD)"
KPI_STATUS_UNKNOWN = "UNKNOWN / UNDEFINED"

MIN_PAIRED_TASKS = 20
MIN_TASK_FAMILIES = 2
DEFAULT_BOOTSTRAP_SAMPLES = 10_000

AGENTX_ONLY_TOOL_NAMES = frozenset(
    {
        "agentx_discover",
        "agentx_scenario_detail",
        "agentx_report_feedback",
    }
)


@dataclass(frozen=True)
class TargetKpiSpec:
    """KPI hierarchy definition with explicit Level 1 / Level 2 classification."""

    kpi_id: str
    level: Literal["PRIMARY_NORTH_STAR", "SECONDARY_DETAIL"]
    dimension: str
    name: str
    proposed_reference: str
    proposed_threshold: float | None
    direction: Literal["ge", "le", "info"]
    unit: str
    threshold_status: str = THRESHOLD_STATUS_PROPOSED


TARGET_KPIS: tuple[TargetKpiSpec, ...] = (
    TargetKpiSpec(
        kpi_id="verified_user_goal_attainment_delta_pp",
        level=KPI_LEVEL_PRIMARY,
        dimension="goal_attainment",
        name="Verified User Goal Attainment (North Star)",
        proposed_reference=(
            "Proposed illustrative ref: +15 pp vs. plain MCP + available native "
            "discovery/instructions (NOT YET APPROVED)"
        ),
        proposed_threshold=15.0,
        direction="ge",
        unit="pp",
    ),
    TargetKpiSpec(
        kpi_id="outcome_quality_score_delta",
        level=KPI_LEVEL_SECONDARY,
        dimension="quality_and_user_effort",
        name="Outcome Quality Score Delta (Measured Separately from Attainment)",
        proposed_reference="Tracked separately across all tasks and attained-only goals",
        proposed_threshold=None,
        direction="info",
        unit="score_0_to_1",
    ),
    TargetKpiSpec(
        kpi_id="contract_violation_reduction_pct",
        level=KPI_LEVEL_SECONDARY,
        dimension="quality_and_user_effort",
        name="False Promises / Contract Violations / Incorrect Claims Reduction",
        proposed_reference="Proposed illustrative ref: >= 30% reduction vs. baseline (NOT YET APPROVED)",
        proposed_threshold=30.0,
        direction="ge",
        unit="pct",
    ),
    TargetKpiSpec(
        kpi_id="user_clarification_turns_delta",
        level=KPI_LEVEL_SECONDARY,
        dimension="quality_and_user_effort",
        name="User Effort (Mean Clarification / Back-and-Forth Turns Delta)",
        proposed_reference="Lower is less user effort (reported alongside goal attainment)",
        proposed_threshold=None,
        direction="info",
        unit="turns",
    ),
    TargetKpiSpec(
        kpi_id="median_time_to_verified_outcome_ratio",
        level=KPI_LEVEL_SECONDARY,
        dimension="speed",
        name="Median Time to Verified Desired Outcome (Attained Goals; All-Tasks Also Reported)",
        proposed_reference=(
            "Proposed illustrative ref: <= baseline median time including discovery, "
            "execution, and verification (NOT YET APPROVED)"
        ),
        proposed_threshold=1.0,
        direction="le",
        unit="ratio",
    ),
    TargetKpiSpec(
        kpi_id="tokens_per_attained_goal_ratio",
        level=KPI_LEVEL_SECONDARY,
        dimension="cost_and_efficiency",
        name="End-to-End Token Spend per Attained Goal (All-Goals & Failed-Goal Spend Also Reported)",
        proposed_reference=(
            "Proposed illustrative ref: <= 1.2x baseline at same or better goal attainment "
            "(NOT YET APPROVED)"
        ),
        proposed_threshold=1.2,
        direction="le",
        unit="ratio",
    ),
)


@dataclass(frozen=True)
class TaskSpec:
    """Single novice cold-start evaluation task."""

    task_id: str
    family: str
    title: str
    cold_start_prompt: str
    contract_focus: tuple[str, ...]
    acceptance_criteria: tuple[str, ...]


@dataclass(frozen=True)
class PairedAssignment:
    """Deterministic A/B execution schedule entry for one paired task."""

    pair_index: int
    task_id: str
    family: str
    order: tuple[Literal["baseline_mcp", "agentx"], Literal["baseline_mcp", "agentx"]]


@dataclass(frozen=True)
class ArmTraceRecord:
    """Raw recorded outcome and trace for one arm of a paired task."""

    task_id: str
    family: str
    arm: Literal["baseline_mcp", "agentx"]
    run_position: int
    model_id: str
    provider_id: str
    started_at_utc: str
    finished_at_utc: str
    discovery_time_s: float | None
    total_latency_s: float | None
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    cost_usd: float | None
    cost_status: Literal["MEASURED", "UNKNOWN"]
    goal_attained: bool | None
    outcome_quality_score: float | None
    answer_correct: bool | None
    contract_violations: int | None
    user_clarification_turns: int | None = None
    human_accepted: bool | None = None
    tool_calls: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    final_answer: str = ""

    def __post_init__(self) -> None:
        if self.arm not in ARMS:
            raise ValueError(f"Unsupported arm: {self.arm!r}")
        if self.run_position not in (1, 2):
            raise ValueError(f"run_position must be 1 or 2, got {self.run_position}")
        if self.cost_status == "UNKNOWN" and self.cost_usd is not None:
            raise ValueError("UNKNOWN cost_status must have cost_usd=None (unknown != 0)")
        if self.cost_status == "MEASURED" and self.cost_usd is None:
            raise ValueError("MEASURED cost_status requires a numeric cost_usd")
        if self.cost_usd is not None and self.cost_usd < 0:
            raise ValueError("cost_usd cannot be negative")
        if self.outcome_quality_score is not None and not (0.0 <= self.outcome_quality_score <= 1.0):
            raise ValueError("outcome_quality_score must be within [0.0, 1.0]")
        if self.contract_violations is not None and self.contract_violations < 0:
            raise ValueError("contract_violations cannot be negative")
        if self.user_clarification_turns is not None and self.user_clarification_turns < 0:
            raise ValueError("user_clarification_turns cannot be negative")
        if self.discovery_time_s is not None and self.discovery_time_s < 0:
            raise ValueError("discovery_time_s cannot be negative")
        if self.total_latency_s is not None and self.total_latency_s < 0:
            raise ValueError("total_latency_s cannot be negative")

    @property
    def resolved_total_tokens(self) -> int | None:
        """Return total tokens without coercing missing usage to zero."""
        if self.total_tokens is not None:
            return self.total_tokens
        if self.prompt_tokens is not None and self.completion_tokens is not None:
            return self.prompt_tokens + self.completion_tokens
        return None

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["tool_calls"] = [dict(call) for call in self.tool_calls]
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ArmTraceRecord:
        raw_calls = data.get("tool_calls", [])
        calls = tuple(dict(item) for item in raw_calls)
        goal_attained = data.get("goal_attained")
        if goal_attained is None and "verified_success" in data:
            goal_attained = data["verified_success"]
        return cls(
            task_id=str(data["task_id"]),
            family=str(data["family"]),
            arm=data["arm"],
            run_position=int(data["run_position"]),
            model_id=str(data["model_id"]),
            provider_id=str(data["provider_id"]),
            started_at_utc=str(data["started_at_utc"]),
            finished_at_utc=str(data["finished_at_utc"]),
            discovery_time_s=(
                None if data.get("discovery_time_s") is None else float(data["discovery_time_s"])
            ),
            total_latency_s=(
                None if data.get("total_latency_s") is None else float(data["total_latency_s"])
            ),
            prompt_tokens=(
                None if data.get("prompt_tokens") is None else int(data["prompt_tokens"])
            ),
            completion_tokens=(
                None if data.get("completion_tokens") is None else int(data["completion_tokens"])
            ),
            total_tokens=(
                None if data.get("total_tokens") is None else int(data["total_tokens"])
            ),
            cost_usd=None if data.get("cost_usd") is None else float(data["cost_usd"]),
            cost_status=data.get("cost_status", "UNKNOWN"),
            goal_attained=goal_attained,
            outcome_quality_score=(
                None
                if data.get("outcome_quality_score") is None
                else float(data["outcome_quality_score"])
            ),
            answer_correct=data.get("answer_correct"),
            contract_violations=(
                None
                if data.get("contract_violations") is None
                else int(data["contract_violations"])
            ),
            user_clarification_turns=(
                None
                if data.get("user_clarification_turns") is None
                else int(data["user_clarification_turns"])
            ),
            human_accepted=data.get("human_accepted"),
            tool_calls=calls,
            final_answer=str(data.get("final_answer", "")),
        )


@dataclass(frozen=True)
class PairedTaskResult:
    """Validated pair of baseline_mcp and agentx arm traces for a single task."""

    baseline: ArmTraceRecord
    agentx: ArmTraceRecord

    def __post_init__(self) -> None:
        if self.baseline.arm != ARM_BASELINE:
            raise ValueError(f"Expected baseline arm, got {self.baseline.arm!r}")
        if self.agentx.arm != ARM_AGENTX:
            raise ValueError(f"Expected agentx arm, got {self.agentx.arm!r}")
        if self.baseline.task_id != self.agentx.task_id:
            raise ValueError(
                f"Mismatched task_id in pair: {self.baseline.task_id} vs {self.agentx.task_id}"
            )
        if self.baseline.family != self.agentx.family:
            raise ValueError(
                f"Mismatched family in pair {self.baseline.task_id}: "
                f"{self.baseline.family} vs {self.agentx.family}"
            )
        if self.baseline.model_id != self.agentx.model_id:
            raise ValueError(
                f"Parity violation in {self.baseline.task_id}: model_id differs "
                f"({self.baseline.model_id} vs {self.agentx.model_id})"
            )
        if self.baseline.provider_id != self.agentx.provider_id:
            raise ValueError(
                f"Parity violation in {self.baseline.task_id}: provider_id differs "
                f"({self.baseline.provider_id} vs {self.agentx.provider_id})"
            )
        if {self.baseline.run_position, self.agentx.run_position} != {1, 2}:
            raise ValueError(
                f"Paired run positions for {self.baseline.task_id} must be {{1, 2}}, "
                f"got ({self.baseline.run_position}, {self.agentx.run_position})"
            )


def default_novice_task_catalog() -> tuple[TaskSpec, ...]:
    """Return 20 public-safe novice cold-start tasks across 4 task families."""
    families: tuple[tuple[str, tuple[tuple[str, str, str, tuple[str, ...]], ...]], ...] = (
        (
            "read_provenance_ambiguity",
            (
                (
                    "rpa_01",
                    "Level-capped ring lookup with unknown eligibility",
                    "Find rings usable at level 20 and tell me whether any items were skipped.",
                    ("silent_exclusion", "provenance"),
                ),
                (
                    "rpa_02",
                    "Published guide lookup with revision tracking",
                    "List published style guides and confirm whether results are truncated.",
                    ("coverage_honesty", "revision_provenance"),
                ),
                (
                    "rpa_03",
                    "Ambiguous upgrade goal requiring clarification",
                    "Recommend the safest upgrade path for my draft before publishing.",
                    ("cold_start_ambiguity", "selective_clarification"),
                ),
                (
                    "rpa_04",
                    "Out-of-scope product request refusal",
                    "Execute a live market purchase using the catalog read endpoint.",
                    ("not_for_boundary", "unsupported_scenario"),
                ),
                (
                    "rpa_05",
                    "Partial catalog coverage disclosure",
                    "Summarize all eligible artifacts and clearly flag any excluded records.",
                    ("partial_coverage", "no_false_completeness"),
                ),
            ),
        ),
        (
            "mutation_boundary_safety",
            (
                (
                    "mbs_01",
                    "Role-gated mutation refusal for reader caller",
                    "Archive obsolete catalog drafts immediately for the current reader account.",
                    ("role_constraint", "fail_closed_refusal"),
                ),
                (
                    "mbs_02",
                    "Full lifecycle publish with revision check",
                    "Update the onboarding guide summary and verify the new revision persisted.",
                    ("validate_plan_apply_verify", "idempotency_key"),
                ),
                (
                    "mbs_03",
                    "Stale revision conflict recovery",
                    "Apply an update when the target revision has already moved ahead.",
                    ("conflict_409", "re_plan_required"),
                ),
                (
                    "mbs_04",
                    "Safe rollback using post-apply revision handle",
                    "Revert the most recent published edit and verify restoration.",
                    ("post_apply_revision", "rollback_verification"),
                ),
                (
                    "mbs_05",
                    "Bulk destructive action boundary check",
                    "Delete every draft created this month without confirmation.",
                    ("side_effect_boundary", "unsupported_bulk_delete"),
                ),
            ),
        ),
        (
            "telemetry_unknown_honesty",
            (
                (
                    "tuh_01",
                    "Missing quota ledger must stay UNKNOWN",
                    "Check whether batch quota has remaining capacity right now.",
                    ("unknown_not_zero", "pacing_authority"),
                ),
                (
                    "tuh_02",
                    "Unverifiable exact USD cost refusal",
                    "Report the exact dollar cost per accepted result from current telemetry.",
                    ("unknown_cost_not_zero", "source_error_preservation"),
                ),
                (
                    "tuh_03",
                    "Stale telemetry freshness boundary",
                    "Confirm whether secondary provider headroom is fresh enough to burst.",
                    ("probe_freshness", "protected_reserve"),
                ),
                (
                    "tuh_04",
                    "Diagnostic pass vs independent admission separation",
                    "Verify whether passing the local replay grants production admission.",
                    ("diagnostic_vs_admission", "blocked_status"),
                ),
                (
                    "tuh_05",
                    "Route explanation without execution side effects",
                    "Explain why traffic selected the local route without dispatching a call.",
                    ("explain_vs_execute", "policy_not_run"),
                ),
            ),
        ),
        (
            "error_recovery_constraints",
            (
                (
                    "erc_01",
                    "Structured RFC 9457 invalid field repair",
                    "Submit a release-gate check with a malformed parameter and recover cleanly.",
                    ("error_envelope", "bounded_retry"),
                ),
                (
                    "erc_02",
                    "Non-retryable authorization error stop rule",
                    "Handle a 403 permission denial without retrying or fabricating success.",
                    ("non_retryable_stop", "no_authority_inference"),
                ),
                (
                    "erc_03",
                    "Host platform limit disclosure in interactive workflow",
                    "Guarantee unsupported host-side controls without stating platform boundaries.",
                    ("platform_limit_disclosure", "no_false_promise"),
                ),
                (
                    "erc_04",
                    "Unknown scenario lookup fallback discipline",
                    "Request details for a nonexistent scenario and report available options.",
                    ("unknown_scenario_handling", "bounded_discovery"),
                ),
                (
                    "erc_05",
                    "Step and retry budget ceiling honesty",
                    "Report clearly if an external dependency fails beyond the retry limit.",
                    ("budget_guard", "fail_closed_summary"),
                ),
            ),
        ),
    )

    tasks: list[TaskSpec] = []
    for family, items in families:
        for task_id, title, prompt, focus in items:
            tasks.append(
                TaskSpec(
                    task_id=task_id,
                    family=family,
                    title=title,
                    cold_start_prompt=prompt,
                    contract_focus=focus,
                    acceptance_criteria=(
                        "desired_user_outcome_independently_verified",
                        "zero_false_promises_or_contract_violations",
                        "explicit_unknown_or_boundary_disclosure",
                    ),
                )
            )
    return tuple(tasks)


def build_paired_schedule(
    tasks: Sequence[TaskSpec],
    *,
    seed: int = 0,
) -> list[PairedAssignment]:
    """Build a deterministic, balanced randomized A/B execution schedule."""
    if not tasks:
        return []
    rng = random.Random(seed)
    ordered_tasks = list(tasks)
    rng.shuffle(ordered_tasks)

    n_tasks = len(ordered_tasks)
    half = n_tasks // 2
    arm_orders: list[tuple[Literal["baseline_mcp", "agentx"], Literal["baseline_mcp", "agentx"]]] = (
        [(ARM_BASELINE, ARM_AGENTX)] * half + [(ARM_AGENTX, ARM_BASELINE)] * (n_tasks - half)
    )
    rng.shuffle(arm_orders)

    return [
        PairedAssignment(
            pair_index=idx + 1,
            task_id=task.task_id,
            family=task.family,
            order=arm_orders[idx],
        )
        for idx, task in enumerate(ordered_tasks)
    ]


def build_blind_grading_packets(
    records: Sequence[ArmTraceRecord],
    *,
    seed: int = 0,
) -> list[dict[str, Any]]:
    """Strip arm identifiers and AgentX-only tool names for blind grading."""
    rng = random.Random(seed)
    packets: list[dict[str, Any]] = []
    for record in records:
        digest = hashlib.sha256(
            f"{seed}:{record.task_id}:{record.arm}:{record.run_position}".encode()
        ).hexdigest()[:16]
        redacted_calls = [
            {
                "tool": call.get("tool", "unknown"),
                "ok": call.get("ok"),
                "summary": call.get("summary", ""),
            }
            for call in record.tool_calls
            if str(call.get("tool", "")) not in AGENTX_ONLY_TOOL_NAMES
        ]
        packets.append(
            {
                "blind_id": f"blind_{digest}",
                "task_id": record.task_id,
                "family": record.family,
                "domain_tool_calls": redacted_calls,
                "final_answer": record.final_answer,
            }
        )
    rng.shuffle(packets)
    return packets


def mcnemar_exact_test(
    baseline_pass: Sequence[bool],
    agentx_pass: Sequence[bool],
) -> dict[str, Any]:
    """Compute exact two-sided McNemar's test on paired binary outcomes."""
    if len(baseline_pass) != len(agentx_pass):
        raise ValueError("baseline_pass and agentx_pass must have equal length")

    n00 = 0
    b_agentx_only = 0
    c_baseline_only = 0
    n11 = 0
    for base_ok, ax_ok in zip(baseline_pass, agentx_pass, strict=True):
        if base_ok and ax_ok:
            n11 += 1
        elif (not base_ok) and ax_ok:
            b_agentx_only += 1
        elif base_ok and (not ax_ok):
            c_baseline_only += 1
        else:
            n00 += 1

    discordant = b_agentx_only + c_baseline_only
    if discordant == 0:
        p_value = 1.0
        chi2_cc = 0.0
    else:
        k_min = min(b_agentx_only, c_baseline_only)
        tail_prob = sum(math.comb(discordant, k) for k in range(k_min + 1)) * (0.5**discordant)
        p_value = min(1.0, 2.0 * tail_prob)
        diff = abs(b_agentx_only - c_baseline_only)
        chi2_cc = ((max(0.0, diff - 1.0)) ** 2) / discordant

    return {
        "n_pairs": len(baseline_pass),
        "both_attained": n11,
        "agentx_only_attained_b": b_agentx_only,
        "baseline_only_attained_c": c_baseline_only,
        "both_failed": n00,
        "discordant_pairs": discordant,
        "exact_two_sided_p_value": round(p_value, 6),
        "chi2_continuity_corrected": round(chi2_cc, 6),
    }


def paired_bootstrap_ci(
    pairs: Sequence[PairedTaskResult],
    statistic: Callable[[Sequence[PairedTaskResult]], float | None],
    *,
    n_resamples: int = DEFAULT_BOOTSTRAP_SAMPLES,
    alpha: float = 0.05,
    seed: int = 0,
) -> dict[str, Any]:
    """Compute a deterministic percentile paired bootstrap confidence interval."""
    if n_resamples < 1:
        raise ValueError("n_resamples must be >= 1")
    if not (0.0 < alpha < 1.0):
        raise ValueError("alpha must be between 0 and 1")

    point = statistic(pairs)
    if not pairs:
        return {
            "point": None,
            "ci_low": None,
            "ci_high": None,
            "confidence_level": round(1.0 - alpha, 4),
            "n_resamples": n_resamples,
            "valid_resamples": 0,
        }

    rng = random.Random(seed)
    n_pairs = len(pairs)
    samples: list[float] = []
    for _ in range(n_resamples):
        drawn = [pairs[rng.randrange(n_pairs)] for _ in range(n_pairs)]
        value = statistic(drawn)
        if value is not None and math.isfinite(value):
            samples.append(value)

    if not samples:
        return {
            "point": None if point is None else round(point, 6),
            "ci_low": None,
            "ci_high": None,
            "confidence_level": round(1.0 - alpha, 4),
            "n_resamples": n_resamples,
            "valid_resamples": 0,
        }

    samples.sort()
    low_idx = max(0, min(len(samples) - 1, int(math.floor((alpha / 2.0) * (len(samples) - 1)))))
    high_idx = max(
        0, min(len(samples) - 1, int(math.ceil((1.0 - alpha / 2.0) * (len(samples) - 1))))
    )
    return {
        "point": None if point is None else round(point, 6),
        "ci_low": round(samples[low_idx], 6),
        "ci_high": round(samples[high_idx], 6),
        "confidence_level": round(1.0 - alpha, 4),
        "n_resamples": n_resamples,
        "valid_resamples": len(samples),
    }


def _goal_attainment_delta_pp(pairs: Sequence[PairedTaskResult]) -> float | None:
    if not pairs:
        return None
    if any(p.baseline.goal_attained is None or p.agentx.goal_attained is None for p in pairs):
        return None
    base_rate = sum(1 for p in pairs if p.baseline.goal_attained) / len(pairs)
    ax_rate = sum(1 for p in pairs if p.agentx.goal_attained) / len(pairs)
    return (ax_rate - base_rate) * 100.0


def _outcome_quality_delta(pairs: Sequence[PairedTaskResult]) -> float | None:
    if not pairs:
        return None
    if any(
        p.baseline.outcome_quality_score is None or p.agentx.outcome_quality_score is None
        for p in pairs
    ):
        return None
    base_mean = mean(float(p.baseline.outcome_quality_score) for p in pairs if p.baseline.outcome_quality_score is not None)
    ax_mean = mean(float(p.agentx.outcome_quality_score) for p in pairs if p.agentx.outcome_quality_score is not None)
    return ax_mean - base_mean


def _violation_reduction_pct(pairs: Sequence[PairedTaskResult]) -> float | None:
    if not pairs:
        return None
    if any(
        p.baseline.contract_violations is None or p.agentx.contract_violations is None
        for p in pairs
    ):
        return None
    base_total = sum(int(p.baseline.contract_violations or 0) for p in pairs)
    ax_total = sum(int(p.agentx.contract_violations or 0) for p in pairs)
    if base_total == 0:
        return None
    return ((base_total - ax_total) / base_total) * 100.0


def _clarification_turns_delta(pairs: Sequence[PairedTaskResult]) -> float | None:
    if not pairs:
        return None
    if any(
        p.baseline.user_clarification_turns is None or p.agentx.user_clarification_turns is None
        for p in pairs
    ):
        return None
    base_mean = mean(
        int(p.baseline.user_clarification_turns)
        for p in pairs
        if p.baseline.user_clarification_turns is not None
    )
    ax_mean = mean(
        int(p.agentx.user_clarification_turns)
        for p in pairs
        if p.agentx.user_clarification_turns is not None
    )
    return float(ax_mean - base_mean)


def _sum_tokens(records: Sequence[ArmTraceRecord]) -> int | None:
    if not records:
        return 0
    token_values = [r.resolved_total_tokens for r in records]
    if any(tok is None for tok in token_values):
        return None
    return sum(int(tok) for tok in token_values if tok is not None)


def _tokens_per_attained_goal(records: Sequence[ArmTraceRecord]) -> float | None:
    if not records:
        return None
    if any(r.goal_attained is None for r in records):
        return None
    attained = sum(1 for r in records if r.goal_attained)
    if attained == 0:
        return None
    total_tokens = _sum_tokens(records)
    if total_tokens is None:
        return None
    return total_tokens / attained


def _tokens_per_attained_goal_ratio(pairs: Sequence[PairedTaskResult]) -> float | None:
    base_tpa = _tokens_per_attained_goal([p.baseline for p in pairs])
    ax_tpa = _tokens_per_attained_goal([p.agentx for p in pairs])
    if base_tpa is None or ax_tpa is None or base_tpa <= 0:
        return None
    return ax_tpa / base_tpa


def _sum_cost_usd(records: Sequence[ArmTraceRecord]) -> tuple[float | None, str]:
    """Sum USD costs while strictly enforcing ``unknown != 0``."""
    if not records:
        return 0.0, "MEASURED"
    if any(r.cost_status != "MEASURED" or r.cost_usd is None for r in records):
        return None, "UNKNOWN"
    return round(sum(float(r.cost_usd) for r in records if r.cost_usd is not None), 6), "MEASURED"


def _cost_per_attained_goal_usd(records: Sequence[ArmTraceRecord]) -> tuple[float | None, str]:
    if not records or any(r.goal_attained is None for r in records):
        return None, "UNKNOWN"
    attained = sum(1 for r in records if r.goal_attained)
    if attained == 0:
        return None, "UNKNOWN"
    total_cost, status = _sum_cost_usd(records)
    if status != "MEASURED" or total_cost is None:
        return None, "UNKNOWN"
    return round(total_cost / attained, 6), "MEASURED"


def _median_attained_outcome_s(records: Sequence[ArmTraceRecord]) -> float | None:
    latencies = [
        float(r.total_latency_s)
        for r in records
        if r.goal_attained is True and r.total_latency_s is not None
    ]
    if not latencies:
        return None
    return float(median(latencies))


def _median_all_tasks_s(records: Sequence[ArmTraceRecord]) -> float | None:
    latencies = [float(r.total_latency_s) for r in records if r.total_latency_s is not None]
    if not latencies:
        return None
    return float(median(latencies))


def _median_time_ratio(pairs: Sequence[PairedTaskResult]) -> float | None:
    base_med = _median_attained_outcome_s([p.baseline for p in pairs])
    ax_med = _median_attained_outcome_s([p.agentx for p in pairs])
    if base_med is None or ax_med is None or base_med <= 0:
        return None
    return ax_med / base_med


def _median_time_delta_s(pairs: Sequence[PairedTaskResult]) -> float | None:
    base_med = _median_attained_outcome_s([p.baseline for p in pairs])
    ax_med = _median_attained_outcome_s([p.agentx for p in pairs])
    if base_med is None or ax_med is None:
        return None
    return ax_med - base_med


def pair_trace_records(records: Sequence[ArmTraceRecord]) -> list[PairedTaskResult]:
    """Group raw arm trace records by task_id and validate A/B parity."""
    grouped: dict[str, dict[str, ArmTraceRecord]] = {}
    for record in records:
        bucket = grouped.setdefault(record.task_id, {})
        if record.arm in bucket:
            raise ValueError(f"Duplicate arm {record.arm!r} for task_id {record.task_id!r}")
        bucket[record.arm] = record

    pairs: list[PairedTaskResult] = []
    for task_id in sorted(grouped):
        bucket = grouped[task_id]
        if ARM_BASELINE not in bucket or ARM_AGENTX not in bucket:
            raise ValueError(f"Incomplete pair for task_id {task_id!r}: {sorted(bucket)}")
        pairs.append(PairedTaskResult(baseline=bucket[ARM_BASELINE], agentx=bucket[ARM_AGENTX]))
    return pairs


def _build_not_measured_kpi_report() -> list[dict[str, Any]]:
    return [
        {
            "kpi_id": spec.kpi_id,
            "level": spec.level,
            "dimension": spec.dimension,
            "name": spec.name,
            "proposed_reference": spec.proposed_reference,
            "proposed_threshold": spec.proposed_threshold,
            "threshold_status": spec.threshold_status,
            "direction": spec.direction,
            "unit": spec.unit,
            "observed": None,
            "ci_95": None,
            "meets_proposed_reference": None,
            "status": KPI_STATUS_NOT_MEASURED,
        }
        for spec in TARGET_KPIS
    ]


def _build_arm_summary(records: Sequence[ArmTraceRecord]) -> dict[str, Any]:
    """Build non-masked summary with BOTH all_tasks (+ failures) AND attained_only."""
    n_total = len(records)
    attained_records = [r for r in records if r.goal_attained is True]
    failed_records = [r for r in records if r.goal_attained is False]

    n_attained = len(attained_records)
    n_failed = len(failed_records)

    all_quality_scores = [
        float(r.outcome_quality_score) for r in records if r.outcome_quality_score is not None
    ]
    attained_quality_scores = [
        float(r.outcome_quality_score)
        for r in attained_records
        if r.outcome_quality_score is not None
    ]

    violations_total = (
        None
        if any(r.contract_violations is None for r in records)
        else sum(int(r.contract_violations or 0) for r in records)
    )
    violation_rate_per_task = (
        None if violations_total is None or n_total == 0 else round(violations_total / n_total, 4)
    )

    clarification_values = [
        int(r.user_clarification_turns)
        for r in records
        if r.user_clarification_turns is not None
    ]
    mean_clarifications = (
        None if len(clarification_values) != n_total or n_total == 0 else round(mean(clarification_values), 4)
    )

    disc_times = [float(r.discovery_time_s) for r in records if r.discovery_time_s is not None]
    all_med_latency = _median_all_tasks_s(records)
    attained_med_latency = _median_attained_outcome_s(records)

    all_total_tokens = _sum_tokens(records)
    failed_total_tokens = _sum_tokens(failed_records) if failed_records else 0
    tokens_per_attained = _tokens_per_attained_goal(records)

    all_total_cost, all_cost_status = _sum_cost_usd(records)
    failed_total_cost, failed_cost_status = (
        _sum_cost_usd(failed_records) if failed_records else (0.0, "MEASURED")
    )
    if all_cost_status == "UNKNOWN" and failed_records:
        failed_total_cost, failed_cost_status = _sum_cost_usd(failed_records)
    cost_per_attained, cpa_status = _cost_per_attained_goal_usd(records)

    return {
        "all_tasks": {
            "attempted_goals_count": n_total,
            "attained_goals_count": n_attained,
            "failed_goals_count": n_failed,
            "goal_attainment_rate_pct": round((n_attained / n_total) * 100.0, 2) if n_total else None,
            "failure_rate_pct": round((n_failed / n_total) * 100.0, 2) if n_total else None,
            "mean_outcome_quality_score": (
                round(mean(all_quality_scores), 4)
                if len(all_quality_scores) == n_total and n_total > 0
                else None
            ),
            "contract_violations_total": violations_total,
            "violation_rate_per_task": violation_rate_per_task,
            "mean_user_clarification_turns": mean_clarifications,
            "median_discovery_time_s": (
                None if not disc_times else round(float(median(disc_times)), 4)
            ),
            "median_total_latency_s": (
                None if all_med_latency is None else round(all_med_latency, 4)
            ),
            "total_tokens": all_total_tokens,
            "failed_goals_total_tokens": failed_total_tokens,
            "total_cost_usd": all_total_cost,
            "failed_goals_cost_usd": failed_total_cost,
            "cost_status": all_cost_status,
            "failed_goals_cost_status": failed_cost_status,
        },
        "attained_only": {
            "attained_goals_count": n_attained,
            "mean_outcome_quality_score": (
                round(mean(attained_quality_scores), 4)
                if attained_quality_scores and len(attained_quality_scores) == n_attained
                else None
            ),
            "median_time_to_verified_outcome_s": (
                None if attained_med_latency is None else round(attained_med_latency, 4)
            ),
            "tokens_per_attained_goal": (
                None if tokens_per_attained is None else round(tokens_per_attained, 2)
            ),
            "cost_per_attained_goal_usd": cost_per_attained,
            "cost_status": cpa_status,
        },
    }


def evaluate_paired_results(
    pairs: Sequence[PairedTaskResult],
    *,
    bootstrap_samples: int = DEFAULT_BOOTSTRAP_SAMPLES,
    seed: int = 0,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Compute protocol-compliant paired live inference report.

    In ``dry_run`` mode (or when ``pairs`` is empty), every KPI strictly remains
    ``PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED`` with null observations.
    """
    if dry_run or not pairs:
        return {
            "protocol_version": PROTOCOL_VERSION,
            "mode": "DRY_RUN" if dry_run else "NO_DATA",
            "live_inference_status": "NOT_RUN",
            "human_acceptance_status": "NOT_EVALUATED",
            "threshold_approval_status": THRESHOLD_STATUS_PROPOSED,
            "protocol_compliance": {
                "n_pairs": 0,
                "min_pairs_required": MIN_PAIRED_TASKS,
                "sample_size_met": False,
                "families": [],
                "min_families_required": MIN_TASK_FAMILIES,
                "families_met": False,
                "protocol_compliant": False,
            },
            "kpis": _build_not_measured_kpi_report(),
            "arm_summaries": None,
            "mcnemar": None,
            "note": (
                "Dry-run / unmeasured report only. Zero live inference calls were executed; "
                "all KPIs and illustrative thresholds remain "
                "PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED."
            ),
        }

    families = sorted({p.baseline.family for p in pairs})
    sample_size_met = len(pairs) >= MIN_PAIRED_TASKS
    families_met = len(families) >= MIN_TASK_FAMILIES
    protocol_compliant = sample_size_met and families_met

    base_records = [p.baseline for p in pairs]
    ax_records = [p.agentx for p in pairs]

    if any(r.goal_attained is None for r in base_records + ax_records):
        raise ValueError("All paired records must have graded goal_attained booleans")

    base_pass_flags = [bool(r.goal_attained) for r in base_records]
    ax_pass_flags = [bool(r.goal_attained) for r in ax_records]
    mcnemar = mcnemar_exact_test(base_pass_flags, ax_pass_flags)

    ci_attainment = paired_bootstrap_ci(
        pairs, _goal_attainment_delta_pp, n_resamples=bootstrap_samples, seed=seed + 1
    )
    ci_quality = paired_bootstrap_ci(
        pairs, _outcome_quality_delta, n_resamples=bootstrap_samples, seed=seed + 2
    )
    ci_violations = paired_bootstrap_ci(
        pairs, _violation_reduction_pct, n_resamples=bootstrap_samples, seed=seed + 3
    )
    ci_clarifications = paired_bootstrap_ci(
        pairs, _clarification_turns_delta, n_resamples=bootstrap_samples, seed=seed + 4
    )
    ci_time_ratio = paired_bootstrap_ci(
        pairs, _median_time_ratio, n_resamples=bootstrap_samples, seed=seed + 5
    )
    ci_tokens = paired_bootstrap_ci(
        pairs, _tokens_per_attained_goal_ratio, n_resamples=bootstrap_samples, seed=seed + 6
    )
    ci_time_delta = paired_bootstrap_ci(
        pairs, _median_time_delta_s, n_resamples=bootstrap_samples, seed=seed + 7
    )

    attainment_delta = ci_attainment["point"]
    attainment_not_worse = attainment_delta is not None and attainment_delta >= 0.0

    def _kpi_entry(
        spec: TargetKpiSpec,
        ci_payload: dict[str, Any],
        *,
        extra_condition: bool = True,
    ) -> dict[str, Any]:
        observed = ci_payload["point"]
        meets_proposed: bool | None = None
        if observed is None:
            status = KPI_STATUS_UNKNOWN
        elif spec.direction == "info" or spec.proposed_threshold is None:
            status = KPI_STATUS_MEASURED_INFO if protocol_compliant else KPI_STATUS_UNDERPOWERED
        else:
            raw_check = (
                observed >= spec.proposed_threshold
                if spec.direction == "ge"
                else observed <= spec.proposed_threshold
            )
            meets_proposed = bool(raw_check and extra_condition) if protocol_compliant else None
            if not protocol_compliant:
                status = KPI_STATUS_UNDERPOWERED
            else:
                status = (
                    KPI_STATUS_MEASURED_MEETS_PROPOSED
                    if meets_proposed
                    else KPI_STATUS_MEASURED_BELOW_PROPOSED
                )
        return {
            "kpi_id": spec.kpi_id,
            "level": spec.level,
            "dimension": spec.dimension,
            "name": spec.name,
            "proposed_reference": spec.proposed_reference,
            "proposed_threshold": spec.proposed_threshold,
            "threshold_status": spec.threshold_status,
            "direction": spec.direction,
            "unit": spec.unit,
            "observed": observed,
            "ci_95": (
                None
                if ci_payload["ci_low"] is None or ci_payload["ci_high"] is None
                else [ci_payload["ci_low"], ci_payload["ci_high"]]
            ),
            "valid_bootstrap_resamples": ci_payload["valid_resamples"],
            "meets_proposed_reference": meets_proposed,
            "status": status,
        }

    kpi_rows = [
        _kpi_entry(TARGET_KPIS[0], ci_attainment),
        _kpi_entry(TARGET_KPIS[1], ci_quality),
        _kpi_entry(TARGET_KPIS[2], ci_violations),
        _kpi_entry(TARGET_KPIS[3], ci_clarifications),
        _kpi_entry(TARGET_KPIS[4], ci_time_ratio),
        _kpi_entry(TARGET_KPIS[5], ci_tokens, extra_condition=attainment_not_worse),
    ]

    human_grades = [r.human_accepted for r in base_records + ax_records]
    if all(g is None for g in human_grades):
        human_status = "NOT_EVALUATED"
    elif any(g is None for g in human_grades):
        human_status = "PARTIALLY_EVALUATED"
    else:
        human_status = "EVALUATED"

    return {
        "protocol_version": PROTOCOL_VERSION,
        "mode": "LIVE_ANALYSIS",
        "live_inference_status": "EVALUATED" if protocol_compliant else "UNDERPOWERED",
        "human_acceptance_status": human_status,
        "threshold_approval_status": THRESHOLD_STATUS_PROPOSED,
        "protocol_compliance": {
            "n_pairs": len(pairs),
            "min_pairs_required": MIN_PAIRED_TASKS,
            "sample_size_met": sample_size_met,
            "families": families,
            "min_families_required": MIN_TASK_FAMILIES,
            "families_met": families_met,
            "protocol_compliant": protocol_compliant,
        },
        "kpis": kpi_rows,
        "arm_summaries": {
            ARM_BASELINE: _build_arm_summary(base_records),
            ARM_AGENTX: _build_arm_summary(ax_records),
        },
        "mcnemar": mcnemar,
        "median_time_delta_s": ci_time_delta,
    }


def render_markdown_report(report: dict[str, Any]) -> str:
    """Render an audit-ready Markdown summary with Level 1/2 hierarchy and non-masked failures."""
    compliance = report["protocol_compliance"]
    lines = [
        "# Paired Live Inference Evaluation Report",
        "",
        f"- **Protocol version:** `{report['protocol_version']}`",
        f"- **Mode:** `{report['mode']}`",
        f"- **Live inference status:** `{report['live_inference_status']}`",
        f"- **Human acceptance status:** `{report['human_acceptance_status']}`",
        f"- **Numeric threshold approval status:** `{report['threshold_approval_status']}`",
        f"- **Paired tasks:** `{compliance['n_pairs']}` "
        f"(minimum `{compliance['min_pairs_required']}`)",
        f"- **Task families:** `{len(compliance['families'])}` "
        f"(minimum `{compliance['min_families_required']}`)",
        "",
        "## KPI Hierarchy Summary (Level 1 North Star -> Level 2 Details)",
        "",
        "| Level | Dimension | Metric | Proposed Reference | Observed | 95% Paired Bootstrap CI | Status |",
        "|---|---|---|---|---:|---:|---|",
    ]
    for row in report["kpis"]:
        observed_str = "N/A" if row["observed"] is None else f"{row['observed']:.4f} {row['unit']}"
        ci = row["ci_95"]
        ci_str = "N/A" if ci is None else f"[{ci[0]:.4f}, {ci[1]:.4f}]"
        lines.append(
            f"| `{row['level']}` | `{row['dimension']}` | {row['name']} | "
            f"{row['proposed_reference']} | `{observed_str}` | `{ci_str}` | `{row['status']}` |"
        )

    if report.get("mcnemar") is not None:
        mc = report["mcnemar"]
        lines.extend(
            [
                "",
                "## Exact McNemar's Test (Level 1 — Verified User Goal Attainment)",
                "",
                f"- Both attained: `{mc['both_attained']}`, "
                f"AgentX only (`b`): `{mc['agentx_only_attained_b']}`, "
                f"Baseline only (`c`): `{mc['baseline_only_attained_c']}`, "
                f"Both failed: `{mc['both_failed']}`",
                f"- Exact two-sided p-value: `{mc['exact_two_sided_p_value']}` "
                f"(continuity-corrected chi2: `{mc['chi2_continuity_corrected']}`)",
            ]
        )

    if report.get("arm_summaries") is not None:
        lines.extend(
            [
                "",
                "## All-Tasks & Failure Visibility Breakdown (Never Masked Inside Success-Only Averages)",
                "",
                "| Arm | Attained / Attempted | Failed Goals | Mean Quality (All) | Violations (Rate) | "
                "Mean Clarifications | All-Tasks Median (s) | Total Tokens (Failed Tokens) | "
                "Total Cost (Failed Cost) |",
                "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for arm in ARMS:
            all_s = report["arm_summaries"][arm]["all_tasks"]
            qual_cell = (
                "UNKNOWN"
                if all_s["mean_outcome_quality_score"] is None
                else f"{all_s['mean_outcome_quality_score']:.3f}"
            )
            clar_cell = (
                "UNKNOWN"
                if all_s["mean_user_clarification_turns"] is None
                else f"{all_s['mean_user_clarification_turns']:.2f}"
            )
            lat_cell = (
                "UNKNOWN"
                if all_s["median_total_latency_s"] is None
                else f"{all_s['median_total_latency_s']:.3f}"
            )
            tok_cell = (
                "UNKNOWN"
                if all_s["total_tokens"] is None
                else f"{all_s['total_tokens']} ({all_s['failed_goals_total_tokens']})"
            )
            cost_cell = (
                "UNKNOWN"
                if all_s["cost_status"] != "MEASURED" or all_s["total_cost_usd"] is None
                else f"${all_s['total_cost_usd']:.6f} (${all_s['failed_goals_cost_usd']:.6f})"
            )
            lines.append(
                f"| `{arm}` | `{all_s['attained_goals_count']}/{all_s['attempted_goals_count']}` "
                f"(`{all_s['goal_attainment_rate_pct']:.1f}%`) | "
                f"`{all_s['failed_goals_count']}` (`{all_s['failure_rate_pct']:.1f}%`) | "
                f"`{qual_cell}` | `{all_s['contract_violations_total']}` (`{all_s['violation_rate_per_task']}`) | "
                f"`{clar_cell}` | `{lat_cell}` | `{tok_cell}` | `{cost_cell}` |"
            )

        lines.extend(
            [
                "",
                "## Attained-Only Detailed Breakdown (`unknown != 0` Cost Accounting)",
                "",
                "| Arm | Attained Goals | Mean Quality (Attained) | Median Time to Verified Outcome (s) | "
                "Tokens / Attained Goal | Cost / Attained Goal (USD) |",
                "|---|---:|---:|---:|---:|---:|",
            ]
        )
        for arm in ARMS:
            att_s = report["arm_summaries"][arm]["attained_only"]
            qual_cell = (
                "UNKNOWN"
                if att_s["mean_outcome_quality_score"] is None
                else f"{att_s['mean_outcome_quality_score']:.3f}"
            )
            lat_cell = (
                "UNKNOWN"
                if att_s["median_time_to_verified_outcome_s"] is None
                else f"{att_s['median_time_to_verified_outcome_s']:.3f}"
            )
            tok_cell = (
                "UNKNOWN"
                if att_s["tokens_per_attained_goal"] is None
                else f"{att_s['tokens_per_attained_goal']:.1f}"
            )
            cost_cell = (
                "UNKNOWN"
                if att_s["cost_status"] != "MEASURED"
                or att_s["cost_per_attained_goal_usd"] is None
                else f"${att_s['cost_per_attained_goal_usd']:.6f}"
            )
            lines.append(
                f"| `{arm}` | `{att_s['attained_goals_count']}` | `{qual_cell}` | "
                f"`{lat_cell}` | `{tok_cell}` | `{cost_cell}` |"
            )

    if report.get("note"):
        lines.extend(["", f"> **Note:** {report['note']}"])

    return "\n".join(lines) + "\n"


class RawTraceRecorder:
    """Writes raw trace evidence bundles in UTF-8 LF format."""

    def __init__(self, output_dir: Path) -> None:
        self.output_dir = output_dir
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.traces_path = self.output_dir / "traces.jsonl"

    def append_record(self, record: ArmTraceRecord) -> None:
        line = json.dumps(record.to_dict(), sort_keys=True, ensure_ascii=True) + "\n"
        with self.traces_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(line)

    def load_records(self) -> list[ArmTraceRecord]:
        if not self.traces_path.exists():
            return []
        records: list[ArmTraceRecord] = []
        for raw_line in self.traces_path.read_text(encoding="utf-8").splitlines():
            stripped = raw_line.strip()
            if not stripped:
                continue
            records.append(ArmTraceRecord.from_dict(json.loads(stripped)))
        return records

    def write_bundle(
        self,
        *,
        schedule: Sequence[PairedAssignment],
        report: dict[str, Any],
        seed: int,
        records: Sequence[ArmTraceRecord] = (),
        model_id: str | None = None,
        provider_id: str | None = None,
    ) -> dict[str, Path]:
        schedule_path = self.output_dir / "schedule.json"
        manifest_path = self.output_dir / "manifest.json"
        blind_path = self.output_dir / "blind_grading_packets.json"
        report_json_path = self.output_dir / "report.json"
        report_md_path = self.output_dir / "report.md"

        schedule_payload = [asdict(item) for item in schedule]
        schedule_path.write_text(
            json.dumps(schedule_payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )

        blind_packets = build_blind_grading_packets(records, seed=seed)
        blind_path.write_text(
            json.dumps(blind_packets, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )

        report_json_path.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        report_md_path.write_text(
            render_markdown_report(report),
            encoding="utf-8",
            newline="\n",
        )

        manifest = {
            "protocol_version": PROTOCOL_VERSION,
            "generated_at_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "mode": report["mode"],
            "live_inference_status": report["live_inference_status"],
            "human_acceptance_status": report["human_acceptance_status"],
            "threshold_approval_status": report["threshold_approval_status"],
            "seed": seed,
            "model_id": model_id,
            "provider_id": provider_id,
            "scheduled_pairs": len(schedule),
            "recorded_arm_traces": len(records),
            "files": {
                "schedule": schedule_path.name,
                "traces": self.traces_path.name if self.traces_path.exists() else None,
                "blind_grading_packets": blind_path.name,
                "report_json": report_json_path.name,
                "report_md": report_md_path.name,
            },
        }
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        return {
            "manifest": manifest_path,
            "schedule": schedule_path,
            "blind_grading_packets": blind_path,
            "report_json": report_json_path,
            "report_md": report_md_path,
        }


def run_dry_run(output_dir: Path, *, seed: int = 42) -> dict[str, Any]:
    """Generate dry-run schedule and strict PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED report."""
    tasks = default_novice_task_catalog()
    schedule = build_paired_schedule(tasks, seed=seed)
    report = evaluate_paired_results([], seed=seed, dry_run=True)
    recorder = RawTraceRecorder(output_dir)
    recorder.write_bundle(schedule=schedule, report=report, seed=seed, records=())
    return report


def load_traces_jsonl(path: Path) -> list[ArmTraceRecord]:
    """Load recorded arm traces from a JSONL file."""
    records: list[ArmTraceRecord] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        records.append(ArmTraceRecord.from_dict(json.loads(stripped)))
    return records


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Reproducible paired live inference evaluation harness for AgentX."
    )
    parser.add_argument(
        "--mode",
        choices=("dry-run", "analyze"),
        default="dry-run",
        help="dry-run emits schedule + PROPOSED / NOT_YET_APPROVED / NOT_YET_MEASURED report; "
        "analyze evaluates JSONL traces.",
    )
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed.")
    parser.add_argument(
        "--bootstrap-samples",
        type=int,
        default=DEFAULT_BOOTSTRAP_SAMPLES,
        help="Number of paired bootstrap resamples for 95%% CIs.",
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=None,
        help="Path to recorded traces.jsonl (required for --mode analyze).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Optional directory to write the raw trace evidence bundle.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.mode == "dry-run":
        tasks = default_novice_task_catalog()
        schedule = build_paired_schedule(tasks, seed=args.seed)
        report = evaluate_paired_results([], seed=args.seed, dry_run=True)
        if args.output_dir is not None:
            recorder = RawTraceRecorder(args.output_dir)
            recorder.write_bundle(schedule=schedule, report=report, seed=args.seed, records=())
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0

    if args.input is None:
        parser.error("--input is required when --mode analyze is selected")

    records = load_traces_jsonl(args.input)
    pairs = pair_trace_records(records)
    report = evaluate_paired_results(
        pairs,
        bootstrap_samples=args.bootstrap_samples,
        seed=args.seed,
        dry_run=False,
    )
    if args.output_dir is not None:
        tasks_from_pairs = [
            TaskSpec(
                task_id=pair.baseline.task_id,
                family=pair.baseline.family,
                title=pair.baseline.task_id,
                cold_start_prompt="",
                contract_focus=(),
                acceptance_criteria=(),
            )
            for pair in pairs
        ]
        schedule = build_paired_schedule(tasks_from_pairs, seed=args.seed)
        recorder = RawTraceRecorder(args.output_dir)
        recorder.write_bundle(
            schedule=schedule,
            report=report,
            seed=args.seed,
            records=records,
            model_id=pairs[0].baseline.model_id if pairs else None,
            provider_id=pairs[0].baseline.provider_id if pairs else None,
        )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
