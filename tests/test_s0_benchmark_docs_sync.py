"""Drift-prevention tests for S0 benchmark documentation sync."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "sync_s0_benchmark_docs.py"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DOCS = (
    "docs/BENCHMARK_METHODS.md",
    "docs/benchmarks/s0-discovery-overhead.md",
    "docs/WHITEPAPER.md",
    "docs/DOGFOOD-FINDINGS.md",
    "README.md",
)


def run_sync(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", "-S", "-B", str(root / "tools" / "sync_s0_benchmark_docs.py"), *args],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        creationflags=CREATE_NO_WINDOW,
    )


def make_repo_copy(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "tools").mkdir(parents=True)
    (root / "benchmarks").mkdir(parents=True)
    for rel in DOCS:
        dest = root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dest)
    shutil.copy2(SCRIPT, root / "tools" / "sync_s0_benchmark_docs.py")
    shutil.copy2(
        ROOT / "benchmarks" / "s0-deterministic-results.json",
        root / "benchmarks" / "s0-deterministic-results.json",
    )
    return root


def test_repo_docs_match_s0_artifact() -> None:
    result = run_sync(ROOT, "--check")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "OK" in result.stdout


def test_check_detects_drift_and_write_repairs_idempotently(tmp_path: Path) -> None:
    root = make_repo_copy(tmp_path)
    doc = root / "docs" / "BENCHMARK_METHODS.md"
    original = doc.read_text(encoding="utf-8")
    assert "`4,412`" in original

    mutated = original.replace("`4,412`", "`4,413`", 1)
    assert mutated != original
    doc.write_text(mutated, encoding="utf-8", newline="\n")

    drift = run_sync(root, "--check")
    assert drift.returncode != 0
    combined = drift.stdout + drift.stderr
    assert "drifted" in combined
    assert "4,413" in combined

    repaired = run_sync(root, "--write")
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    first_written = doc.read_text(encoding="utf-8")
    assert first_written == original

    clean = run_sync(root, "--check")
    assert clean.returncode == 0, clean.stdout + clean.stderr

    again = run_sync(root, "--write")
    assert again.returncode == 0, again.stdout + again.stderr
    assert "unchanged docs/BENCHMARK_METHODS.md" in again.stdout
    assert doc.read_text(encoding="utf-8") == first_written


def test_check_rejects_stale_two_thousand_nine_sixty_eight_figure(tmp_path: Path) -> None:
    root = make_repo_copy(tmp_path)
    artifact = json.loads(
        (root / "benchmarks" / "s0-deterministic-results.json").read_text(encoding="utf-8")
    )
    game_row = next(
        r for r in artifact["rows"] if r["product"] == "demo_game_advisor" and r["view"] == "agentx"
    )
    expected_bytes = f"{game_row['discovery_bytes']:,}"
    doc = root / "docs" / "benchmarks" / "s0-discovery-overhead.md"
    original = doc.read_text(encoding="utf-8")
    assert f"`{expected_bytes}`" in original

    mutated = original.replace(f"`{expected_bytes}`", "`2,968`", 2)
    assert mutated != original
    assert "`2,968`" in mutated
    doc.write_text(mutated, encoding="utf-8", newline="\n")

    drift = run_sync(root, "--check")
    assert drift.returncode != 0
    combined = drift.stdout + drift.stderr
    assert "drifted from artifact" in combined
    assert "`2,968`" in combined
    assert f"`{expected_bytes}`" in combined

    repaired = run_sync(root, "--write")
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    assert doc.read_text(encoding="utf-8") == original
    assert run_sync(root, "--check").returncode == 0


def test_check_rejects_stale_figure_outside_generated_blocks(tmp_path: Path) -> None:
    root = make_repo_copy(tmp_path)
    doc = root / "docs" / "benchmarks" / "s0-discovery-overhead.md"
    original = doc.read_text(encoding="utf-8")
    mutated = original.replace(
        "## Reconciled Totals",
        "Legacy runs reported 2,968 discovery bytes (2968 unformatted).\n\n## Reconciled Totals",
        1,
    )
    assert mutated != original
    doc.write_text(mutated, encoding="utf-8", newline="\n")

    drift = run_sync(root, "--check")
    assert drift.returncode != 0
    combined = drift.stdout + drift.stderr
    assert "outside generated block" in combined
    assert "2,968" in combined
    assert "2968" in combined

    # --write must not bless unmanaged stale prose from outside a managed block.
    write = run_sync(root, "--write")
    assert write.returncode != 0
    write_output = write.stdout + write.stderr
    assert "outside generated block" in write_output
    assert "2,968" in write_output


def test_check_rejects_unmanaged_score_fraction(tmp_path: Path) -> None:
    root = make_repo_copy(tmp_path)
    doc = root / "docs" / "BENCHMARK_METHODS.md"
    original = doc.read_text(encoding="utf-8")
    mutated = original.replace(
        "Every figure below is computed directly",
        "Both arms previously passed 4/6 checks.\n\nEvery figure below is computed directly",
        1,
    )
    assert mutated != original
    doc.write_text(mutated, encoding="utf-8", newline="\n")

    drift = run_sync(root, "--check")
    assert drift.returncode != 0
    combined = drift.stdout + drift.stderr
    assert "outside generated block" in combined
    assert "4/6" in combined


def test_write_propagates_artifact_change_across_all_docs(tmp_path: Path) -> None:
    root = make_repo_copy(tmp_path)
    artifact_path = root / "benchmarks" / "s0-deterministic-results.json"
    artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
    agentx_rows = [r for r in artifact["rows"] if r["view"] == "agentx"]
    old_total_bytes = sum(r["discovery_bytes"] for r in agentx_rows)
    old_total_tokens = sum(r["discovery_token_proxy"] for r in agentx_rows)
    old_game_bytes = 0
    old_game_tokens = 0
    for row in artifact["rows"]:
        if row["product"] == "demo_game_advisor" and row["view"] == "agentx":
            old_game_bytes = row["discovery_bytes"]
            old_game_tokens = row["discovery_token_proxy"]
            row["discovery_bytes"] = old_game_bytes + 1000
            row["discovery_token_proxy"] = old_game_tokens + 250
    new_game_bytes = old_game_bytes + 1000
    new_game_tokens = old_game_tokens + 250
    new_total_bytes = old_total_bytes + 1000
    new_total_tokens = old_total_tokens + 250
    expected_sum = " + ".join(
        f"{r['discovery_bytes']:,}" for r in artifact["rows"] if r["view"] == "agentx"
    )
    artifact_path.write_text(
        json.dumps(artifact, indent=2) + "\n", encoding="utf-8", newline="\n"
    )

    drift = run_sync(root, "--check")
    assert drift.returncode != 0
    drift_output = drift.stdout + drift.stderr
    assert f"{old_game_bytes:,}" in drift_output
    assert f"{old_game_tokens:,}" in drift_output

    write = run_sync(root, "--write")
    assert write.returncode == 0, write.stdout + write.stderr

    for rel in ("docs/BENCHMARK_METHODS.md", "docs/benchmarks/s0-discovery-overhead.md"):
        text = (root / rel).read_text(encoding="utf-8")
        assert f"{new_game_bytes:,}" in text
        assert f"{new_game_tokens:,}" in text
        assert f"{new_total_bytes:,}" in text
        assert f"{new_total_tokens:,}" in text
        for stale in (
            f"{old_game_bytes:,}",
            f"{old_game_tokens:,}",
            f"{old_total_bytes:,}",
            f"{old_total_tokens:,}",
        ):
            assert stale not in text
        assert expected_sum in text

    whitepaper = (root / "docs" / "WHITEPAPER.md").read_text(encoding="utf-8")
    assert f"{new_total_bytes:,}" in whitepaper
    assert f"{old_total_bytes:,}" not in whitepaper

    dogfood = (root / "docs" / "DOGFOOD-FINDINGS.md").read_text(encoding="utf-8")
    assert f"{new_total_bytes:,}" in dogfood
    assert f"{old_total_bytes:,}" not in dogfood

    assert run_sync(root, "--check").returncode == 0


def test_check_rejects_unformatted_metric_sentence(tmp_path: Path) -> None:
    root = make_repo_copy(tmp_path)
    doc = root / "docs" / "benchmarks" / "s0-discovery-overhead.md"
    original = doc.read_text(encoding="utf-8")
    mutated = original.replace(
        "## Reconciled Totals",
        "S0 discovery bytes totaled 2968.\n\n## Reconciled Totals",
        1,
    )
    assert mutated != original
    doc.write_text(mutated, encoding="utf-8", newline="\n")

    drift = run_sync(root, "--check")
    assert drift.returncode != 0
    combined = drift.stdout + drift.stderr
    assert "2968" in combined
    assert "outside generated block" in combined


def test_check_rejects_backticked_tool_call_metric(tmp_path: Path) -> None:
    root = make_repo_copy(tmp_path)
    doc = root / "docs" / "benchmarks" / "s0-discovery-overhead.md"
    original = doc.read_text(encoding="utf-8")
    mutated = original.replace(
        "## Reconciled Totals",
        "AgentX used `28` tool calls.\n\n## Reconciled Totals",
        1,
    )
    assert mutated != original
    doc.write_text(mutated, encoding="utf-8", newline="\n")

    drift = run_sync(root, "--check")
    assert drift.returncode != 0
    combined = drift.stdout + drift.stderr
    assert "28 tool calls" in combined
    assert "outside generated block" in combined


def test_check_rejects_figure_in_whitepaper_51_readme_and_headings(tmp_path: Path) -> None:
    cases = (
        (
            "whitepaper_51",
            "docs/WHITEPAPER.md",
            lambda text: text.replace(
                "### 5.2",
                "Legacy S0 discovery bytes totaled 2,968.\n\n### 5.2",
                1,
            ),
        ),
        (
            "readme",
            "README.md",
            lambda text: text.replace(
                "## Research, Benchmarks & Documentation",
                "Legacy S0 discovery bytes totaled 2,968.\n\n"
                "## Research, Benchmarks & Documentation",
                1,
            ),
        ),
        (
            "s0_heading",
            "docs/benchmarks/s0-discovery-overhead.md",
            lambda text: text.replace(
                "# S0 Discovery Overhead Microbenchmark",
                "# S0 Discovery Overhead 2,968 Microbenchmark",
                1,
            ),
        ),
    )
    for name, rel, mutate in cases:
        root = make_repo_copy(tmp_path / name)
        doc = root / rel
        original = doc.read_text(encoding="utf-8")
        mutated = mutate(original)
        assert mutated != original, name
        assert "2,968" in mutated, name
        doc.write_text(mutated, encoding="utf-8", newline="\n")

        drift = run_sync(root, "--check")
        assert drift.returncode != 0, name
        combined = drift.stdout + drift.stderr
        assert "2,968" in combined, name
        assert "outside generated block" in combined, name


def test_check_rejects_stale_figure_in_readme_intro(tmp_path: Path) -> None:
    root = make_repo_copy(tmp_path)
    doc = root / "README.md"
    original = doc.read_text(encoding="utf-8")
    title = "# Sobol AgentX — a UI framework for LLMs\n"
    assert title in original
    mutated = original.replace(
        title,
        title + "\nS0 discovery bytes totaled 2,968.\n",
        1,
    )
    assert mutated != original
    doc.write_text(mutated, encoding="utf-8", newline="\n")

    drift = run_sync(root, "--check")
    assert drift.returncode == 1
    combined = drift.stdout + drift.stderr
    assert "2,968" in combined
    assert "outside generated block" in combined


def test_check_rejects_stale_figure_in_readme_heading_before_section(tmp_path: Path) -> None:
    root = make_repo_copy(tmp_path)
    doc = root / "README.md"
    original = doc.read_text(encoding="utf-8")
    marker = "## How AgentX Measures Value"
    assert marker in original
    mutated = original.replace(
        marker,
        "## S0 Benchmark (2,968 bytes)\n\n" + marker,
        1,
    )
    assert mutated != original
    doc.write_text(mutated, encoding="utf-8", newline="\n")

    drift = run_sync(root, "--check")
    assert drift.returncode == 1
    combined = drift.stdout + drift.stderr
    assert "2,968" in combined
    assert "outside generated block" in combined


def test_check_rejects_stale_figure_in_benchmark_methods_title(tmp_path: Path) -> None:
    root = make_repo_copy(tmp_path)
    doc = root / "docs" / "BENCHMARK_METHODS.md"
    original = doc.read_text(encoding="utf-8")
    title = (
        "# AgentX Benchmark Methods, Archived S0 Overhead, "
        "and Paired Live Evaluation Protocol"
    )
    assert title in original
    mutated = original.replace(
        title,
        "# AgentX Benchmark Methods, Archived S0 Overhead (2,968 bytes), "
        "and Paired Live Evaluation Protocol",
        1,
    )
    assert mutated != original
    doc.write_text(mutated, encoding="utf-8", newline="\n")

    drift = run_sync(root, "--check")
    assert drift.returncode == 1
    combined = drift.stdout + drift.stderr
    assert "2,968" in combined
    assert "outside generated block" in combined


def test_write_generates_distinct_unequal_score_narrative(tmp_path: Path) -> None:
    root = make_repo_copy(tmp_path)
    artifact_path = root / "benchmarks" / "s0-deterministic-results.json"
    artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
    for row in artifact["rows"]:
        if row["view"] == "agentx" and row["product"] == "quickstart_release_gate":
            row["passed"] = False
    artifact_path.write_text(
        json.dumps(artifact, indent=2) + "\n", encoding="utf-8", newline="\n"
    )

    drift = run_sync(root, "--check")
    assert drift.returncode != 0
    combined = drift.stdout + drift.stderr
    assert "5/6" in combined
    assert "4/6" in combined

    write = run_sync(root, "--write")
    assert write.returncode == 0, write.stdout + write.stderr
    unequal = "Baseline passed 5/6 tasks and AgentX passed 4/6 tasks"
    for rel in (
        "docs/BENCHMARK_METHODS.md",
        "docs/benchmarks/s0-discovery-overhead.md",
        "docs/WHITEPAPER.md",
        "docs/DOGFOOD-FINDINGS.md",
    ):
        text = (root / rel).read_text(encoding="utf-8")
        assert unequal in text, rel
        assert "both arms scored" not in text, rel
        assert "Both arms passed five of six" not in text, rel
        assert "each scoring" not in text, rel

    assert run_sync(root, "--check").returncode == 0

    # Equal-score prose inside a generated block must be rejected against the
    # unequal canonical artifact.
    whitepaper_path = root / "docs" / "WHITEPAPER.md"
    whitepaper = whitepaper_path.read_text(encoding="utf-8")
    assert unequal in whitepaper
    stale = whitepaper.replace(
        unequal,
        "Both arms passed five of six evidence checks",
        1,
    )
    assert stale != whitepaper
    whitepaper_path.write_text(stale, encoding="utf-8", newline="\n")

    equal_prose_drift = run_sync(root, "--check")
    assert equal_prose_drift.returncode != 0
    assert "whitepaper-s0-summary" in (equal_prose_drift.stdout + equal_prose_drift.stderr)
