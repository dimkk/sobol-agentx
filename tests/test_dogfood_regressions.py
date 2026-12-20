"""Regression tests for live P0 dogfooding fixes (CLI help, evidence dedup, session cookie)."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from http.client import HTTPConnection
from pathlib import Path

import pytest
from benchmarks.extract_verification_evidence import main as extract_main
from playground.server import serve


def test_paired_live_eval_help_exits_zero(repo_root: Path, subprocess_env: dict[str, str]) -> None:
    completed = subprocess.run(
        [sys.executable, str(repo_root / "benchmarks" / "paired_live_eval.py"), "--help"],
        cwd=repo_root,
        env=subprocess_env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert completed.returncode == 0, completed.stderr
    assert "ValueError" not in completed.stderr
    assert "95% CIs" in completed.stdout


def test_extract_verification_evidence_deduplicates_bundle_and_bundled_examples(
    repo_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = repo_root / "docs" / "site" / "bundle.json"

    assert extract_main([str(bundle), "--format", "json"]) == 0
    single = json.loads(capsys.readouterr().out)

    assert extract_main([str(bundle), "--include-bundled-examples", "--format", "json"]) == 0
    combined = json.loads(capsys.readouterr().out)

    assert single["counts"]["total_records"] == 24
    assert combined["counts"] == single["counts"]
    assert combined["counts"]["total_records"] == 24

    single_records = single["absolute_implementation_evidence"]["sandbox_diagnostics"]
    combined_records = combined["absolute_implementation_evidence"]["sandbox_diagnostics"]
    assert len(single_records) == 24
    assert len(combined_records) == 24

    def canonical(record: dict[str, object]) -> str:
        payload = {key: value for key, value in record.items() if key != "source_ref"}
        return json.dumps(payload, sort_keys=True, separators=(",", ":"))

    single_keys = [canonical(record) for record in single_records]
    combined_keys = [canonical(record) for record in combined_records]
    assert combined_keys == single_keys
    assert len(set(combined_keys)) == len(combined_keys)


def test_live_playground_root_does_not_leak_session_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AGENTX_EXPLORER_TOKEN", raising=False)
    server = serve(host="127.0.0.1", port=0)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
    )
    thread.start()
    try:
        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            conn.request("GET", "/", headers={"Host": f"127.0.0.1:{server.server_port}"})
            response = conn.getresponse()
            body = response.read().decode("utf-8")
            assert response.status == 200
            assert server.session_token not in body
            cookie = response.getheader("Set-Cookie")
            assert cookie is not None
            assert "HttpOnly" in cookie
            assert "SameSite=Strict" in cookie
        finally:
            conn.close()
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
