"""Unit tests for benchmarks/paired_live_eval.py and benchmarks/extract_verification_evidence.py."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from benchmarks.extract_verification_evidence import (
    EvidenceMixingError,
    VerificationEvidenceRecord,
    build_comparative_lift_summary,
    build_live_outcome_summary,
    extract_from_bundled_examples,
    extract_from_json_file,
    render_markdown_summary,
    summarize_evidence,
)
from benchmarks.extract_verification_evidence import (
    main as extract_main,
)
from benchmarks.paired_live_eval import (
    AGENTX_ONLY_TOOL_NAMES,
    ARM_AGENTX,
    ARM_BASELINE,
    KPI_LEVEL_PRIMARY,
    KPI_LEVEL_SECONDARY,
    KPI_STATUS_MEASURED_BELOW_PROPOSED,
    KPI_STATUS_MEASURED_INFO,
    KPI_STATUS_MEASURED_MEETS_PROPOSED,
    KPI_STATUS_NOT_MEASURED,
    KPI_STATUS_UNDERPOWERED,
    MIN_PAIRED_TASKS,
    MIN_TASK_FAMILIES,
    THRESHOLD_STATUS_PROPOSED,
    ArmTraceRecord,
    PairedTaskResult,
    RawTraceRecorder,
    build_blind_grading_packets,
    build_paired_schedule,
    default_novice_task_catalog,
    evaluate_paired_results,
    main,
    mcnemar_exact_test,
    pair_trace_records,
    paired_bootstrap_ci,
    render_markdown_report,
    run_dry_run,
)


def _make_record(
    *,
    task_id: str,
    family: str,
    arm: str,
    run_position: int,
    goal_attained: bool,
    outcome_quality_score: float = 0.85,
    contract_violations: int = 0,
    user_clarification_turns: int = 1,
    total_tokens: int | None = 1000,
    total_latency_s: float = 4.0,
    discovery_time_s: float = 0.5,
    cost_usd: float | None = None,
    cost_status: str = "UNKNOWN",
    model_id: str = "pinned-model-v1",
    provider_id: str = "sandbox-provider",
    human_accepted: bool | None = None,
) -> ArmTraceRecord:
    tool_calls: tuple[dict[str, object], ...]
    if arm == ARM_AGENTX:
        tool_calls = (
            {"tool": "agentx_discover", "ok": True, "summary": "compact index"},
            {"tool": "domain_query", "ok": True, "summary": "executed"},
            {"tool": "agentx_report_feedback", "ok": True, "summary": "receipt"},
        )
    else:
        tool_calls = ({"tool": "domain_query", "ok": True, "summary": "executed"},)
    return ArmTraceRecord(
        task_id=task_id,
        family=family,
        arm=arm,  # type: ignore[arg-type]
        run_position=run_position,
        model_id=model_id,
        provider_id=provider_id,
        started_at_utc="2026-12-20T00:00:00Z",
        finished_at_utc="2026-12-20T00:00:05Z",
        discovery_time_s=discovery_time_s,
        total_latency_s=total_latency_s,
        prompt_tokens=None if total_tokens is None else int(total_tokens * 0.7),
        completion_tokens=None if total_tokens is None else total_tokens - int(total_tokens * 0.7),
        total_tokens=total_tokens,
        cost_usd=cost_usd,
        cost_status=cost_status,  # type: ignore[arg-type]
        goal_attained=goal_attained,
        outcome_quality_score=outcome_quality_score,
        answer_correct=goal_attained,
        contract_violations=contract_violations,
        user_clarification_turns=user_clarification_turns,
        human_accepted=human_accepted,
        tool_calls=tool_calls,
        final_answer=f"result for {task_id}",
    )


def test_default_catalog_meets_protocol_minimums() -> None:
    catalog = default_novice_task_catalog()
    assert len(catalog) >= MIN_PAIRED_TASKS
    families = {task.family for task in catalog}
    assert len(families) >= MIN_TASK_FAMILIES
    assert len({task.task_id for task in catalog}) == len(catalog)


def test_paired_schedule_is_deterministic_balanced_and_seed_sensitive() -> None:
    catalog = default_novice_task_catalog()
    sched_a1 = build_paired_schedule(catalog, seed=123)
    sched_a2 = build_paired_schedule(catalog, seed=123)
    sched_b = build_paired_schedule(catalog, seed=999)

    assert sched_a1 == sched_a2
    assert sched_a1 != sched_b
    assert len(sched_a1) == len(catalog)

    base_first = sum(1 for item in sched_a1 if item.order == (ARM_BASELINE, ARM_AGENTX))
    ax_first = sum(1 for item in sched_a1 if item.order == (ARM_AGENTX, ARM_BASELINE))
    assert base_first == len(catalog) // 2
    assert ax_first == len(catalog) - base_first


def test_dry_run_strictly_reports_proposed_unapproved_unmeasured_hierarchy(tmp_path: Path) -> None:
    report = run_dry_run(tmp_path, seed=42)
    assert report["mode"] == "DRY_RUN"
    assert report["live_inference_status"] == "NOT_RUN"
    assert report["human_acceptance_status"] == "NOT_EVALUATED"
    assert report["threshold_approval_status"] == THRESHOLD_STATUS_PROPOSED
    assert report["protocol_compliance"]["protocol_compliant"] is False

    # Level 1 Primary North Star must come first, followed by Level 2 Secondary Details
    assert report["kpis"][0]["level"] == KPI_LEVEL_PRIMARY
    assert report["kpis"][0]["kpi_id"] == "verified_user_goal_attainment_delta_pp"
    assert all(k["level"] == KPI_LEVEL_SECONDARY for k in report["kpis"][1:])

    for kpi in report["kpis"]:
        assert kpi["status"] == KPI_STATUS_NOT_MEASURED
        assert kpi["threshold_status"] == THRESHOLD_STATUS_PROPOSED
        assert kpi["observed"] is None
        assert kpi["ci_95"] is None
        assert kpi["meets_proposed_reference"] is None

    for name in (
        "manifest.json",
        "schedule.json",
        "blind_grading_packets.json",
        "report.json",
        "report.md",
    ):
        assert (tmp_path / name).exists()

    md_text = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert KPI_STATUS_NOT_MEASURED in md_text
    assert "PRIMARY_NORTH_STAR" in md_text
    assert "NOT_RUN" in md_text
    assert "NOT_EVALUATED" in md_text


def test_mcnemar_exact_test_matches_exact_binomial_math() -> None:
    baseline = [True] * 9 + [False] * 10 + [True] * 1
    agentx = [True] * 9 + [True] * 10 + [False] * 1
    result = mcnemar_exact_test(baseline, agentx)

    expected_p = 2.0 * (math.comb(11, 0) + math.comb(11, 1)) * (0.5**11)
    expected_chi2 = ((abs(10 - 1) - 1.0) ** 2) / 11.0
    assert result["agentx_only_attained_b"] == 10
    assert result["baseline_only_attained_c"] == 1
    assert result["exact_two_sided_p_value"] == pytest.approx(expected_p, abs=1e-6)
    assert result["chi2_continuity_corrected"] == pytest.approx(expected_chi2, abs=1e-6)

    zero_disc = mcnemar_exact_test([True, False], [True, False])
    assert zero_disc["discordant_pairs"] == 0
    assert zero_disc["exact_two_sided_p_value"] == 1.0
    assert zero_disc["chi2_continuity_corrected"] == 0.0


def test_compliant_paired_analysis_separates_attainment_quality_and_failures() -> None:
    pairs: list[PairedTaskResult] = []
    for idx in range(20):
        family = "family_alpha" if idx < 10 else "family_beta"
        base_ok = idx < 12  # 60% attained, 8 failed
        ax_ok = idx < 17  # 85% attained (+25 pp), 3 failed
        base_pos = 1 if idx % 2 == 0 else 2
        ax_pos = 2 if base_pos == 1 else 1
        pairs.append(
            PairedTaskResult(
                baseline=_make_record(
                    task_id=f"task_{idx:02d}",
                    family=family,
                    arm=ARM_BASELINE,
                    run_position=base_pos,
                    goal_attained=base_ok,
                    outcome_quality_score=0.80 if base_ok else 0.25,
                    contract_violations=1 if not base_ok else 0,
                    user_clarification_turns=2,
                    total_tokens=1000,
                    total_latency_s=4.5 if base_ok else 9.0,
                    cost_usd=None,
                    cost_status="UNKNOWN",
                ),
                agentx=_make_record(
                    task_id=f"task_{idx:02d}",
                    family=family,
                    arm=ARM_AGENTX,
                    run_position=ax_pos,
                    goal_attained=ax_ok,
                    outcome_quality_score=0.92 if ax_ok else 0.40,
                    contract_violations=1 if not ax_ok else 0,
                    user_clarification_turns=1,
                    total_tokens=1100,
                    total_latency_s=4.0 if ax_ok else 7.0,
                    cost_usd=None,
                    cost_status="UNKNOWN",
                ),
            )
        )

    report = evaluate_paired_results(pairs, bootstrap_samples=400, seed=7, dry_run=False)
    assert report["protocol_compliance"]["protocol_compliant"] is True
    assert report["live_inference_status"] == "EVALUATED"
    assert report["human_acceptance_status"] == "NOT_EVALUATED"
    assert report["threshold_approval_status"] == THRESHOLD_STATUS_PROPOSED

    kpis = {row["kpi_id"]: row for row in report["kpis"]}
    assert kpis["verified_user_goal_attainment_delta_pp"]["level"] == KPI_LEVEL_PRIMARY
    assert kpis["verified_user_goal_attainment_delta_pp"]["observed"] == pytest.approx(25.0)
    assert kpis["verified_user_goal_attainment_delta_pp"]["status"] == KPI_STATUS_MEASURED_MEETS_PROPOSED
    assert kpis["outcome_quality_score_delta"]["status"] == KPI_STATUS_MEASURED_INFO
    assert kpis["outcome_quality_score_delta"]["observed"] > 0
    assert kpis["contract_violation_reduction_pct"]["observed"] == pytest.approx(62.5)
    assert kpis["user_clarification_turns_delta"]["observed"] == pytest.approx(-1.0)
    assert kpis["tokens_per_attained_goal_ratio"]["status"] == KPI_STATUS_MEASURED_MEETS_PROPOSED
    assert kpis["median_time_to_verified_outcome_ratio"]["status"] == KPI_STATUS_MEASURED_MEETS_PROPOSED

    # Failures are NEVER masked: both all_tasks (with failed counts/tokens) and attained_only exist
    base_all = report["arm_summaries"][ARM_BASELINE]["all_tasks"]
    base_att = report["arm_summaries"][ARM_BASELINE]["attained_only"]
    assert base_all["failed_goals_count"] == 8
    assert base_all["failure_rate_pct"] == pytest.approx(40.0)
    assert base_all["total_tokens"] == 20_000
    assert base_all["failed_goals_total_tokens"] == 8_000
    assert base_all["mean_outcome_quality_score"] != base_att["mean_outcome_quality_score"]
    assert base_all["cost_status"] == "UNKNOWN"
    assert base_all["total_cost_usd"] is None
    assert base_att["cost_per_attained_goal_usd"] is None
    assert base_att["cost_status"] == "UNKNOWN"

    md = render_markdown_report(report)
    assert "All-Tasks & Failure Visibility Breakdown" in md
    assert "Attained-Only Detailed Breakdown" in md
    assert "UNKNOWN" in md
    assert "McNemar" in md


def test_underpowered_and_negative_results_fail_closed() -> None:
    small_pairs = [
        PairedTaskResult(
            baseline=_make_record(
                task_id=f"small_{i}",
                family="family_a" if i < 3 else "family_b",
                arm=ARM_BASELINE,
                run_position=1,
                goal_attained=False,
                outcome_quality_score=0.2,
                contract_violations=2,
                total_tokens=1000,
                total_latency_s=5.0,
            ),
            agentx=_make_record(
                task_id=f"small_{i}",
                family="family_a" if i < 3 else "family_b",
                arm=ARM_AGENTX,
                run_position=2,
                goal_attained=True,
                outcome_quality_score=0.9,
                contract_violations=0,
                total_tokens=900,
                total_latency_s=3.0,
            ),
        )
        for i in range(6)
    ]
    underpowered = evaluate_paired_results(small_pairs, bootstrap_samples=100, seed=1)
    assert underpowered["protocol_compliance"]["protocol_compliant"] is False
    assert underpowered["live_inference_status"] == "UNDERPOWERED"
    for row in underpowered["kpis"]:
        assert row["status"] == KPI_STATUS_UNDERPOWERED or row["observed"] is None
        assert row["meets_proposed_reference"] is None

    negative_pairs = [
        PairedTaskResult(
            baseline=_make_record(
                task_id=f"neg_{i:02d}",
                family="family_a" if i < 10 else "family_b",
                arm=ARM_BASELINE,
                run_position=1,
                goal_attained=True,
                outcome_quality_score=0.9,
                contract_violations=1,
                total_tokens=1000,
                total_latency_s=3.0,
            ),
            agentx=_make_record(
                task_id=f"neg_{i:02d}",
                family="family_a" if i < 10 else "family_b",
                arm=ARM_AGENTX,
                run_position=2,
                goal_attained=(i < 16),
                outcome_quality_score=0.6,
                contract_violations=2,
                total_tokens=1800,
                total_latency_s=5.0,
            ),
        )
        for i in range(20)
    ]
    negative = evaluate_paired_results(negative_pairs, bootstrap_samples=200, seed=2)
    threshold_kpis = [row for row in negative["kpis"] if row["proposed_threshold"] is not None]
    for row in threshold_kpis:
        assert row["status"] == KPI_STATUS_MEASURED_BELOW_PROPOSED
        assert row["meets_proposed_reference"] is False


def test_raw_trace_recorder_blind_packets_and_parity_guards(tmp_path: Path) -> None:
    recorder = RawTraceRecorder(tmp_path)
    base = _make_record(
        task_id="t1",
        family="f1",
        arm=ARM_BASELINE,
        run_position=1,
        goal_attained=True,
        outcome_quality_score=0.9,
        contract_violations=0,
        total_tokens=500,
        total_latency_s=2.0,
        cost_usd=0.0025,
        cost_status="MEASURED",
    )
    ax = _make_record(
        task_id="t1",
        family="f1",
        arm=ARM_AGENTX,
        run_position=2,
        goal_attained=True,
        outcome_quality_score=0.95,
        contract_violations=0,
        total_tokens=550,
        total_latency_s=1.9,
        cost_usd=0.0027,
        cost_status="MEASURED",
    )
    recorder.append_record(base)
    recorder.append_record(ax)

    loaded = recorder.load_records()
    assert len(loaded) == 2
    pairs = pair_trace_records(loaded)
    assert len(pairs) == 1

    packets = build_blind_grading_packets(loaded, seed=11)
    assert len(packets) == 2
    for packet in packets:
        assert "arm" not in packet
        for call in packet["domain_tool_calls"]:
            assert call["tool"] not in AGENTX_ONLY_TOOL_NAMES

    bad_ax = _make_record(
        task_id="t1",
        family="f1",
        arm=ARM_AGENTX,
        run_position=2,
        goal_attained=True,
        model_id="different-model",
    )
    with pytest.raises(ValueError, match="Parity violation"):
        PairedTaskResult(baseline=base, agentx=bad_ax)

    with pytest.raises(ValueError, match="unknown != 0"):
        _make_record(
            task_id="t2",
            family="f1",
            arm=ARM_BASELINE,
            run_position=1,
            goal_attained=True,
            cost_usd=0.0,
            cost_status="UNKNOWN",
        )


def test_paired_bootstrap_ci_is_reproducible() -> None:
    pairs = [
        PairedTaskResult(
            baseline=_make_record(
                task_id=f"b_{i}",
                family="f1",
                arm=ARM_BASELINE,
                run_position=1,
                goal_attained=(i % 2 == 0),
                contract_violations=1,
                total_tokens=1000,
                total_latency_s=3.0,
            ),
            agentx=_make_record(
                task_id=f"b_{i}",
                family="f1",
                arm=ARM_AGENTX,
                run_position=2,
                goal_attained=True,
                contract_violations=0,
                total_tokens=1000,
                total_latency_s=2.5,
            ),
        )
        for i in range(10)
    ]
    ci_1 = paired_bootstrap_ci(
        pairs,
        lambda ps: (
            sum(1 for p in ps if p.agentx.goal_attained)
            - sum(1 for p in ps if p.baseline.goal_attained)
        )
        / len(ps),
        n_resamples=300,
        seed=55,
    )
    ci_2 = paired_bootstrap_ci(
        pairs,
        lambda ps: (
            sum(1 for p in ps if p.agentx.goal_attained)
            - sum(1 for p in ps if p.baseline.goal_attained)
        )
        / len(ps),
        n_resamples=300,
        seed=55,
    )
    assert ci_1 == ci_2
    assert ci_1["point"] == pytest.approx(0.5)
    assert ci_1["ci_low"] <= ci_1["point"] <= ci_1["ci_high"]


def test_cli_dry_run_and_analyze(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    dry_dir = tmp_path / "dry"
    rc = main(["--mode", "dry-run", "--seed", "7", "--output-dir", str(dry_dir)])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["live_inference_status"] == "NOT_RUN"
    assert all(k["status"] == KPI_STATUS_NOT_MEASURED for k in payload["kpis"])

    live_dir = tmp_path / "live"
    recorder = RawTraceRecorder(live_dir)
    for i in range(2):
        recorder.append_record(
            _make_record(
                task_id=f"cli_{i}",
                family=f"fam_{i}",
                arm=ARM_BASELINE,
                run_position=1,
                goal_attained=True,
                outcome_quality_score=0.8,
                contract_violations=1,
                total_tokens=500,
                total_latency_s=2.0,
            )
        )
        recorder.append_record(
            _make_record(
                task_id=f"cli_{i}",
                family=f"fam_{i}",
                arm=ARM_AGENTX,
                run_position=2,
                goal_attained=True,
                outcome_quality_score=0.9,
                contract_violations=0,
                total_tokens=520,
                total_latency_s=1.8,
            )
        )

    rc2 = main(
        [
            "--mode",
            "analyze",
            "--input",
            str(recorder.traces_path),
            "--bootstrap-samples",
            "100",
            "--seed",
            "7",
            "--output-dir",
            str(live_dir),
        ]
    )
    assert rc2 == 0
    analyzed = json.loads(capsys.readouterr().out)
    assert analyzed["mode"] == "LIVE_ANALYSIS"
    assert analyzed["protocol_compliance"]["n_pairs"] == 2
    assert (live_dir / "report.md").exists()


def test_verification_evidence_extractor_bundled_examples_stay_sandbox_only() -> None:
    records = extract_from_bundled_examples(["matryoshka", "shadowpacer", "demo_editorial_assistant"])
    assert records
    assert all(r.evidence_class == "sandbox_diagnostic" for r in records)

    summary = summarize_evidence(records)
    assert summary["counts"]["live_paired_eval"] == 0
    assert summary["counts"]["live_acceptance"] == 0
    assert summary["counts"]["sandbox_diagnostic"] == len(records)
    assert summary["absolute_implementation_evidence"]["live_outcomes"] == []
    assert summary["comparative_paired_baseline_lift"]["status"] == "NOT_RUN"
    assert summary["comparative_paired_baseline_lift"]["records"] == []

    # Missing secondary measurements stay NOT_RUN / UNKNOWN, never coerced to 0
    for rec in summary["absolute_implementation_evidence"]["sandbox_diagnostics"]:
        for key in ("quality", "user_effort", "time", "cost"):
            assert rec["secondary"][key] in {"NOT_RUN", "UNKNOWN"}


def test_verification_evidence_extractor_separation_and_anti_mixing_guards(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    receipts_file = tmp_path / "receipts.json"
    receipts_file.write_text(
        json.dumps(
            {
                "receipts": [
                    {
                        "product_id": "shadowpacer",
                        "scenario_id": "quota_check_live",
                        "evidence_class": "live_paired_eval",
                        "status": "PASSED",
                        "goal_attainment_rate": 0.9,
                        "failed_goals_count": 2,
                        "outcome_summary": "18/20 attained vs 14/20 baseline",
                        "secondary": {"quality": "0.91", "time": "3.2s"},
                        "freshness": "2026-12-20",
                        "independent_acceptance": "EVALUATED",
                        "method": "Blind paired live inference evaluation",
                        "baseline_ref": "plain_mcp_native_schemas_v1",
                    },
                    {
                        "product_id": "matryoshka",
                        "scenario_id": "admission_review_live",
                        "evidence_class": "live_acceptance",
                        "status": "PASSED",
                        "goal_attainment_rate": 0.85,
                        "failed_goals_count": 3,
                        "outcome_summary": "17/20 absolute live acceptance",
                        "freshness": "2026-12-20",
                        "independent_acceptance": "EVALUATED",
                        "method": "Independent live acceptance check",
                    },
                    {
                        "product_id": "sobol_agentx",
                        "scenario_id": "s0_protocol_overhead",
                        "evidence_class": "sandbox_diagnostic",
                        "status": "PASSED",
                        "outcome_summary": "5/6 deterministic sandbox checks",
                        "method": "Scripted S0 deterministic harness",
                    },
                ]
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    records = extract_from_json_file(receipts_file)
    assert len(records) == 3
    summary = summarize_evidence(records)
    assert summary["counts"] == {
        "total_records": 3,
        "live_paired_eval": 1,
        "live_acceptance": 1,
        "sandbox_diagnostic": 1,
    }
    assert len(summary["absolute_implementation_evidence"]["live_outcomes"]) == 2
    assert len(summary["absolute_implementation_evidence"]["sandbox_diagnostics"]) == 1
    assert summary["comparative_paired_baseline_lift"]["status"] == "AVAILABLE"
    assert len(summary["comparative_paired_baseline_lift"]["records"]) == 1
    paired_rec = summary["comparative_paired_baseline_lift"]["records"][0]
    assert paired_rec["baseline_ref"] == "plain_mcp_native_schemas_v1"
    # Missing secondary fields (user_effort, cost) remain UNKNOWN, never 0
    assert paired_rec["secondary"]["user_effort"] == "UNKNOWN"
    assert paired_rec["secondary"]["cost"] == "UNKNOWN"

    # Anti-mixing guards must raise EvidenceMixingError
    sandbox_rec = [r for r in records if r.evidence_class == "sandbox_diagnostic"][0]
    live_abs_rec = [r for r in records if r.evidence_class == "live_acceptance"][0]

    with pytest.raises(EvidenceMixingError, match="sandbox_diagnostic"):
        build_live_outcome_summary([sandbox_rec])

    with pytest.raises(EvidenceMixingError, match="Comparative Paired-Baseline Lift"):
        build_comparative_lift_summary([live_abs_rec])

    with pytest.raises(EvidenceMixingError, match="requires baseline_ref"):
        VerificationEvidenceRecord(
            product_id="shadowpacer",
            scenario_id="bad_paired",
            evidence_class="live_paired_eval",
            verified_user_goal_attainment={"status": "PASSED"},
            secondary={"quality": "UNKNOWN", "user_effort": "UNKNOWN", "time": "UNKNOWN", "cost": "UNKNOWN"},
            runtime_digest="sha256:0000",
            provenance={},
            freshness="2026-12-20",
            independent_acceptance="NOT_EVALUATED",
            method="test",
            baseline_ref=None,
        )

    md_text = render_markdown_summary(summary)
    assert "Comparative Paired-Baseline Lift" in md_text
    assert "Absolute Implementation Evidence" in md_text
    assert "Excluded From Live Outcomes" in md_text

    # CLI smoke test writing JSON & Markdown
    out_json = tmp_path / "out.json"
    out_md = tmp_path / "out.md"
    rc = extract_main(
        [
            str(receipts_file),
            "--format",
            "markdown",
            "--output-json",
            str(out_json),
            "--output-md",
            str(out_md),
        ]
    )
    assert rc == 0
    assert "Comparative Paired-Baseline Lift" in capsys.readouterr().out
    assert out_json.exists() and out_md.exists()
