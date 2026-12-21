"""Drift-prevention tests for S0 benchmark documentation sync."""

from __future__ import annotations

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
