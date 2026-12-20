"""Reproducible dogfooding extractor for AgentX ``5. Verification`` evidence.

Extracts public verification contracts and receipts from AgentX implementations
using Python standard library modules only, producing structured JSON and
Markdown summaries that enforce two non-negotiable methodological separations:

1. **Absolute Implementation Evidence** vs. **Comparative Paired-Baseline Lift**
   (comparative AgentX lift is admitted ONLY with a fair paired baseline
   ``plain MCP + available native discovery/instructions``).
2. **``live_paired_eval`` / ``live_acceptance`` (``live_outcome``)** vs.
   **``sandbox_diagnostic``** (sandbox/scripted diagnostics are never mixed
   into live user outcomes).

Unmeasured primary or secondary dimensions remain strictly ``UNKNOWN`` or
``NOT_RUN`` (never coerced to ``0`` and never masking failed goals).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

EXTRACTOR_VERSION = "verification-evidence-v1"
EvidenceClass = Literal["live_paired_eval", "live_acceptance", "sandbox_diagnostic"]
VALID_EVIDENCE_CLASSES: frozenset[str] = frozenset(
    {"live_paired_eval", "live_acceptance", "sandbox_diagnostic"}
)
LIVE_EVIDENCE_CLASSES: frozenset[str] = frozenset({"live_paired_eval", "live_acceptance"})


class EvidenceMixingError(ValueError):
    """Raised when sandbox diagnostics are mixed into live outcomes or unbacked lift."""


@dataclass(frozen=True)
class VerificationEvidenceRecord:
    """Normalized ``5. Verification`` evidence record for one product or scenario."""

    product_id: str
    scenario_id: str
    evidence_class: EvidenceClass
    verified_user_goal_attainment: dict[str, Any]
    secondary: dict[str, Any]
    runtime_digest: str
    provenance: dict[str, Any]
    freshness: str
    independent_acceptance: str
    method: str
    baseline_ref: str | None = None
    source_ref: str = ""

    def __post_init__(self) -> None:
        if self.evidence_class not in VALID_EVIDENCE_CLASSES:
            raise ValueError(f"Unsupported evidence_class: {self.evidence_class!r}")
        if self.evidence_class == "live_paired_eval" and not (
            self.baseline_ref and self.baseline_ref.strip()
        ):
            raise EvidenceMixingError(
                f"live_paired_eval record {self.product_id}/{self.scenario_id} requires baseline_ref"
            )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _canonical_digest(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _normalize_secondary(raw: dict[str, Any] | None, *, default_label: str) -> dict[str, Any]:
    raw = raw or {}

    def _pick(key: str) -> Any:
        val = raw.get(key)
        if val is None or (isinstance(val, str) and not val.strip()):
            return default_label
        return val

    return {
        "quality": _pick("quality"),
        "user_effort": _pick("user_effort"),
        "time": _pick("time"),
        "cost": _pick("cost"),
    }


def _infer_evidence_class(
    raw_class: str | None,
    *,
    status: str,
    has_paired_baseline: bool,
    mode_hint: str | None = None,
) -> EvidenceClass:
    if raw_class in VALID_EVIDENCE_CLASSES:
        return raw_class  # type: ignore[return-value]
    normalized_mode = (mode_hint or "").upper()
    if normalized_mode in {"DETERMINISTIC_SANDBOX", "RECORDED_REPLAY", "SANDBOX"}:
        return "sandbox_diagnostic"
    if status == "NOT_RUN":
        return "sandbox_diagnostic"
    if normalized_mode == "LIVE_INFERENCE":
        return "live_paired_eval" if has_paired_baseline else "live_acceptance"
    # Fail closed: anything without explicit live classification stays sandbox_diagnostic.
    return "sandbox_diagnostic"


def extract_from_contract(
    contract: dict[str, Any],
    *,
    source_ref: str = "",
    mode_hint: str | None = None,
) -> list[VerificationEvidenceRecord]:
    """Extract normalized evidence records from an AgentX v2 ``contract_summary`` dict."""
    product_id = str(contract.get("product") or contract.get("product_id") or "unknown_product")
    verification = contract.get("verification")
    if not isinstance(verification, dict):
        return []

    method = str(verification.get("method") or "UNKNOWN")
    status = str(verification.get("status") or "NOT_RUN")
    default_missing = "NOT_RUN" if status == "NOT_RUN" else "UNKNOWN"
    runtime_digest = str(verification.get("runtime_digest") or _canonical_digest(verification))
    freshness = str(verification.get("freshness") or verification.get("run_date") or "UNKNOWN")
    independent_acceptance = str(
        verification.get("independent_acceptance")
        or ("NOT_EVALUATED" if status == "NOT_RUN" else "UNKNOWN")
    )

    records: list[VerificationEvidenceRecord] = []

    raw_comparisons = verification.get("comparisons")
    if isinstance(raw_comparisons, list) and raw_comparisons:
        for comp in raw_comparisons:
            if not isinstance(comp, dict):
                continue
            comp_status = str(comp.get("status") or "NOT_RUN")
            comp_default = "NOT_RUN" if comp_status == "NOT_RUN" else "UNKNOWN"
            baseline_arm = comp.get("baseline_arm")
            baseline_ref = (
                str(baseline_arm).strip()
                if isinstance(baseline_arm, str) and baseline_arm.strip()
                else None
            )
            evidence_class = _infer_evidence_class(
                comp.get("evidence_class"),
                status=comp_status,
                has_paired_baseline=baseline_ref is not None,
                mode_hint=comp.get("mode") or mode_hint,
            )
            secondary = _normalize_secondary(
                {
                    "quality": comp.get("violations_and_drift"),
                    "user_effort": comp.get("human_intervention"),
                    "time": comp.get("time_tokens_cost"),
                    "cost": comp.get("time_tokens_cost"),
                },
                default_label=comp_default,
            )
            records.append(
                VerificationEvidenceRecord(
                    product_id=product_id,
                    scenario_id=str(comp.get("scenario") or comp.get("comparison_id") or "product"),
                    evidence_class=evidence_class,
                    verified_user_goal_attainment={
                        "status": comp_status,
                        "goal_attainment_rate": comp.get("goal_attainment_rate"),
                        "failed_goals_count": comp.get("failed_goals_count"),
                        "summary": comp.get("outcome_summary") or comp_default,
                    },
                    secondary=secondary,
                    runtime_digest=str(comp.get("runtime_digest") or _canonical_digest(comp)),
                    provenance={
                        "source_kind": "contract_comparison",
                        "comparison_id": comp.get("comparison_id"),
                        "protocol_ref": comp.get("protocol_ref"),
                        "commit_or_config": comp.get("commit_or_config") or "UNKNOWN",
                        "models": list(comp.get("models") or []),
                        "repetitions": comp.get("repetitions"),
                    },
                    freshness=str(comp.get("run_date") or "UNKNOWN"),
                    independent_acceptance=str(
                        comp.get("independent_acceptance")
                        or ("NOT_EVALUATED" if comp_status == "NOT_RUN" else "UNKNOWN")
                    ),
                    method=method,
                    baseline_ref=baseline_ref,
                    source_ref=source_ref,
                )
            )
        return records

    evidence_class = _infer_evidence_class(
        verification.get("evidence_class"),
        status=status,
        has_paired_baseline=bool(verification.get("baseline_ref")),
        mode_hint=mode_hint,
    )
    records.append(
        VerificationEvidenceRecord(
            product_id=product_id,
            scenario_id="product_level",
            evidence_class=evidence_class,
            verified_user_goal_attainment={
                "status": status,
                "goal_attainment_rate": verification.get("goal_attainment_rate"),
                "failed_goals_count": verification.get("failed_goals_count"),
                "summary": (
                    "; ".join(str(x) for x in verification.get("evidence", []))
                    if verification.get("evidence")
                    else default_missing
                ),
            },
            secondary=_normalize_secondary(
                verification.get("secondary"), default_label=default_missing
            ),
            runtime_digest=runtime_digest,
            provenance={
                "source_kind": "contract_verification",
                "criteria_count": len(verification.get("criteria") or []),
                "commit_or_config": verification.get("commit_or_config") or "UNKNOWN",
            },
            freshness=freshness,
            independent_acceptance=independent_acceptance,
            method=method,
            baseline_ref=verification.get("baseline_ref"),
            source_ref=source_ref,
        )
    )
    return records


def extract_from_receipt(
    receipt: dict[str, Any],
    *,
    source_ref: str = "",
) -> VerificationEvidenceRecord:
    """Extract a normalized record from a standalone verification receipt JSON dict."""
    product_id = str(receipt.get("product_id") or receipt.get("product") or "unknown_product")
    scenario_id = str(receipt.get("scenario_id") or receipt.get("scenario") or "product_level")
    attainment_raw = receipt.get("verified_user_goal_attainment")
    if isinstance(attainment_raw, dict):
        status = str(attainment_raw.get("status") or receipt.get("status") or "NOT_RUN")
        attainment = {
            "status": status,
            "goal_attainment_rate": attainment_raw.get("goal_attainment_rate"),
            "failed_goals_count": attainment_raw.get("failed_goals_count"),
            "summary": attainment_raw.get("summary")
            or ("NOT_RUN" if status == "NOT_RUN" else "UNKNOWN"),
        }
    else:
        status = str(receipt.get("status") or "NOT_RUN")
        attainment = {
            "status": status,
            "goal_attainment_rate": receipt.get("goal_attainment_rate"),
            "failed_goals_count": receipt.get("failed_goals_count"),
            "summary": receipt.get("outcome_summary")
            or ("NOT_RUN" if status == "NOT_RUN" else "UNKNOWN"),
        }

    default_missing = "NOT_RUN" if status == "NOT_RUN" else "UNKNOWN"
    baseline_raw = receipt.get("baseline_ref")
    baseline_ref = (
        str(baseline_raw).strip() if isinstance(baseline_raw, str) and baseline_raw.strip() else None
    )
    evidence_class = _infer_evidence_class(
        receipt.get("evidence_class"),
        status=status,
        has_paired_baseline=baseline_ref is not None,
        mode_hint=receipt.get("mode"),
    )

    return VerificationEvidenceRecord(
        product_id=product_id,
        scenario_id=scenario_id,
        evidence_class=evidence_class,
        verified_user_goal_attainment=attainment,
        secondary=_normalize_secondary(receipt.get("secondary"), default_label=default_missing),
        runtime_digest=str(receipt.get("runtime_digest") or _canonical_digest(receipt)),
        provenance=dict(
            receipt.get("provenance")
            or {
                "source_kind": "verification_receipt",
                "commit_or_config": receipt.get("commit_or_config") or "UNKNOWN",
            }
        ),
        freshness=str(receipt.get("freshness") or receipt.get("run_date") or "UNKNOWN"),
        independent_acceptance=str(
            receipt.get("independent_acceptance")
            or ("NOT_EVALUATED" if status == "NOT_RUN" else "UNKNOWN")
        ),
        method=str(receipt.get("method") or "UNKNOWN"),
        baseline_ref=baseline_ref,
        source_ref=source_ref,
    )


def extract_from_json_file(path: Path) -> list[VerificationEvidenceRecord]:
    """Load a public contract, receipt, receipt list, or Explorer bundle JSON file."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    source_label = path.name
    if isinstance(payload, list):
        records: list[VerificationEvidenceRecord] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            if "verification" in item and isinstance(item["verification"], dict):
                records.extend(extract_from_contract(item, source_ref=source_label))
            else:
                records.append(extract_from_receipt(item, source_ref=source_label))
        return records

    if not isinstance(payload, dict):
        raise ValueError(f"Expected JSON object or array in {path}")

    if "verification" in payload and isinstance(payload["verification"], dict):
        return extract_from_contract(payload, source_ref=source_label)

    if "receipts" in payload and isinstance(payload["receipts"], list):
        return [
            extract_from_receipt(item, source_ref=source_label)
            for item in payload["receipts"]
            if isinstance(item, dict)
        ]

    # Explorer static bundle shape: extract unique product contracts from discovery traces.
    if "runs" in payload and isinstance(payload["runs"], dict):
        seen_products: set[str] = set()
        extracted: list[VerificationEvidenceRecord] = []
        for run_data in payload["runs"].values():
            if not isinstance(run_data, dict):
                continue
            mode_hint = run_data.get("mode")
            for step in run_data.get("trace") or []:
                if not isinstance(step, dict) or step.get("name") != "agentx_discover":
                    continue
                resp = step.get("response")
                if not isinstance(resp, dict) or "verification" not in resp:
                    continue
                prod = str(resp.get("product") or "")
                if prod and prod not in seen_products:
                    seen_products.add(prod)
                    extracted.extend(
                        extract_from_contract(
                            resp, source_ref=source_label, mode_hint=mode_hint
                        )
                    )
        return extracted

    return [extract_from_receipt(payload, source_ref=source_label)]


def extract_from_bundled_examples(
    product_filter: Sequence[str] | None = None,
) -> list[VerificationEvidenceRecord]:
    """Extract ``5. Verification`` contracts from bundled public example apps in-process."""
    from playground.discovery import factories

    allowed = set(product_filter) if product_filter else None
    records: list[VerificationEvidenceRecord] = []
    for name, factory in factories().items():
        if allowed is not None and name not in allowed:
            continue
        try:
            app = factory()
        except ImportError:
            # Optional extras (such as graphql-core) may be absent in minimal stdlib environments.
            continue
        summary = app.contract_summary()
        records.extend(
            extract_from_contract(
                summary,
                source_ref=f"examples:{name}",
                mode_hint="DETERMINISTIC_SANDBOX",
            )
        )
    return records


def _record_dedup_key(record: VerificationEvidenceRecord) -> tuple[str, str, str, str]:
    payload = record.to_dict()
    payload.pop("source_ref", None)
    return (
        record.product_id,
        record.evidence_class,
        record.scenario_id,
        _canonical_digest(payload),
    )


def deduplicate_records(
    records: Sequence[VerificationEvidenceRecord],
) -> list[VerificationEvidenceRecord]:
    """Drop duplicate records while preserving first-seen order.

    Two records are duplicates when they describe the same product, evidence
    class and scenario with an identical canonical payload (ignoring the
    provenance label in ``source_ref``).
    """
    seen: set[tuple[str, str, str, str]] = set()
    unique: list[VerificationEvidenceRecord] = []
    for record in records:
        key = _record_dedup_key(record)
        if key in seen:
            continue
        seen.add(key)
        unique.append(record)
    return unique


def build_live_outcome_summary(
    records: Sequence[VerificationEvidenceRecord],
) -> list[dict[str, Any]]:
    """Return ONLY live_outcome records; raise EvidenceMixingError on sandbox_diagnostic."""
    for record in records:
        if record.evidence_class not in LIVE_EVIDENCE_CLASSES:
            raise EvidenceMixingError(
                f"Cannot include sandbox_diagnostic record "
                f"{record.product_id}/{record.scenario_id} in live_outcome summary"
            )
    return [record.to_dict() for record in records]


def build_comparative_lift_summary(
    records: Sequence[VerificationEvidenceRecord],
) -> list[dict[str, Any]]:
    """Return ONLY live_paired_eval records backed by a fair paired baseline_ref."""
    for record in records:
        if record.evidence_class != "live_paired_eval":
            raise EvidenceMixingError(
                f"Cannot claim Comparative Paired-Baseline Lift from {record.evidence_class} "
                f"record {record.product_id}/{record.scenario_id}"
            )
        if not (record.baseline_ref and record.baseline_ref.strip()):
            raise EvidenceMixingError(
                f"Comparative lift record {record.product_id}/{record.scenario_id} "
                f"missing baseline_ref"
            )
    return [record.to_dict() for record in records]


def summarize_evidence(records: Sequence[VerificationEvidenceRecord]) -> dict[str, Any]:
    """Partition extracted verification evidence with strict anti-conflation guarantees."""
    live_acceptance = [r for r in records if r.evidence_class == "live_acceptance"]
    live_paired = [r for r in records if r.evidence_class == "live_paired_eval"]
    sandbox_diag = [r for r in records if r.evidence_class == "sandbox_diagnostic"]

    live_outcomes = build_live_outcome_summary([*live_paired, *live_acceptance])
    comparative_lift = build_comparative_lift_summary(live_paired)

    return {
        "extractor_version": EXTRACTOR_VERSION,
        "anti_conflation_policy": {
            "sandbox_excluded_from_live_outcomes": True,
            "paired_baseline_required_for_comparative_lift": True,
            "missing_values_never_zero": True,
        },
        "counts": {
            "total_records": len(records),
            "live_paired_eval": len(live_paired),
            "live_acceptance": len(live_acceptance),
            "sandbox_diagnostic": len(sandbox_diag),
        },
        "absolute_implementation_evidence": {
            "live_outcomes": live_outcomes,
            "sandbox_diagnostics": [r.to_dict() for r in sandbox_diag],
        },
        "comparative_paired_baseline_lift": {
            "status": "AVAILABLE" if comparative_lift else "NOT_RUN",
            "records": comparative_lift,
        },
    }


def render_markdown_summary(summary: dict[str, Any]) -> str:
    """Render separated Absolute vs. Comparative and Live vs. Sandbox Markdown tables."""
    counts = summary["counts"]
    lines = [
        "# Extracted `5. Verification` Evidence Summary (Dogfooded)",
        "",
        f"- **Extractor version:** `{summary['extractor_version']}`",
        f"- **Total records:** `{counts['total_records']}` "
        f"(`live_paired_eval={counts['live_paired_eval']}`, "
        f"`live_acceptance={counts['live_acceptance']}`, "
        f"`sandbox_diagnostic={counts['sandbox_diagnostic']}`)",
        "- **Strict separation enforced:** `sandbox_diagnostic` is never mixed into `live_outcome`; "
        "`Comparative Paired-Baseline Lift` requires `live_paired_eval` with a fair paired `baseline_ref`.",
        "",
        "## 1. Comparative Paired-Baseline Lift (AgentX vs. Plain MCP + Native Discovery/Instructions)",
        "",
    ]

    comp_records = summary["comparative_paired_baseline_lift"]["records"]
    if not comp_records:
        lines.append(
            "> **Status: `NOT_RUN`** — No `live_paired_eval` verification receipts with a fair "
            "paired baseline are currently present."
        )
    else:
        lines.extend(
            [
                "| Product | Scenario | Evidence Class | Primary Goal Attainment | Quality | "
                "User Effort | Time | Cost | Baseline Ref | Freshness | Independent Acceptance |",
                "|---|---|---|---|---|---|---|---|---|---|---|",
            ]
        )
        for rec in comp_records:
            prim = rec["verified_user_goal_attainment"]
            sec = rec["secondary"]
            lines.append(
                f"| `{rec['product_id']}` | `{rec['scenario_id']}` | `{rec['evidence_class']}` | "
                f"`{prim['status']}` ({prim['summary']}) | `{sec['quality']}` | "
                f"`{sec['user_effort']}` | `{sec['time']}` | `{sec['cost']}` | "
                f"`{rec['baseline_ref']}` | `{rec['freshness']}` | "
                f"`{rec['independent_acceptance']}` |"
            )

    lines.extend(
        [
            "",
            "## 2. Absolute Implementation Evidence — Live Outcomes (`live_acceptance` / `live_paired_eval`)",
            "",
        ]
    )
    live_records = summary["absolute_implementation_evidence"]["live_outcomes"]
    if not live_records:
        lines.append(
            "> **Status: `NOT_RUN`** — No live user-outcome verification receipts are present."
        )
    else:
        lines.extend(
            [
                "| Product | Scenario | Evidence Class | Primary Goal Attainment | Quality | "
                "User Effort | Time | Cost | Freshness | Independent Acceptance | Digest |",
                "|---|---|---|---|---|---|---|---|---|---|---|",
            ]
        )
        for rec in live_records:
            prim = rec["verified_user_goal_attainment"]
            sec = rec["secondary"]
            lines.append(
                f"| `{rec['product_id']}` | `{rec['scenario_id']}` | `{rec['evidence_class']}` | "
                f"`{prim['status']}` ({prim['summary']}) | `{sec['quality']}` | "
                f"`{sec['user_effort']}` | `{sec['time']}` | `{sec['cost']}` | "
                f"`{rec['freshness']}` | `{rec['independent_acceptance']}` | "
                f"`{rec['runtime_digest'][:19]}` |"
            )

    lines.extend(
        [
            "",
            "## 3. Sandbox & Diagnostic Checks (`sandbox_diagnostic` — Excluded From Live Outcomes)",
            "",
        ]
    )
    sb_records = summary["absolute_implementation_evidence"]["sandbox_diagnostics"]
    if not sb_records:
        lines.append("> None recorded.")
    else:
        lines.extend(
            [
                "| Product | Scenario | Status | Secondary (Quality / Effort / Time / Cost) | "
                "Independent Acceptance | Method |",
                "|---|---|---|---|---|---|",
            ]
        )
        for rec in sb_records:
            prim = rec["verified_user_goal_attainment"]
            sec = rec["secondary"]
            sec_str = f"{sec['quality']} / {sec['user_effort']} / {sec['time']} / {sec['cost']}"
            lines.append(
                f"| `{rec['product_id']}` | `{rec['scenario_id']}` | `{prim['status']}` | "
                f"`{sec_str}` | `{rec['independent_acceptance']}` | {rec['method']} |"
            )

    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Extract reproducible 5. Verification evidence from public AgentX contracts/receipts."
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        type=Path,
        help="Paths to public AgentX contract JSON, verification receipt JSON, or bundle JSON files.",
    )
    parser.add_argument(
        "--include-bundled-examples",
        action="store_true",
        help="Also extract 5. Verification contracts from active bundled example apps.",
    )
    parser.add_argument(
        "--products",
        nargs="*",
        default=None,
        help="Optional subset of bundled example product IDs when --include-bundled-examples is set.",
    )
    parser.add_argument(
        "--format",
        choices=("json", "markdown"),
        default="json",
        help="Stdout output format.",
    )
    parser.add_argument("--output-json", type=Path, default=None, help="Optional JSON output file.")
    parser.add_argument("--output-md", type=Path, default=None, help="Optional Markdown output file.")
    args = parser.parse_args(list(argv) if argv is not None else None)

    records: list[VerificationEvidenceRecord] = []
    for path in args.inputs:
        records.extend(extract_from_json_file(path))
    if args.include_bundled_examples:
        records.extend(extract_from_bundled_examples(args.products))
    records = deduplicate_records(records)

    summary = summarize_evidence(records)
    md_text = render_markdown_summary(summary)

    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(
            json.dumps(summary, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    if args.output_md is not None:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(md_text, encoding="utf-8", newline="\n")

    if args.format == "markdown":
        print(md_text, end="")
    else:
        print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
