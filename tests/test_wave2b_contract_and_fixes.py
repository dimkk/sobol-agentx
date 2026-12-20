"""Wave 2B regression checks: self-contract, acceptance honesty and live fixes."""

from __future__ import annotations

import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator
from playground import runner as runner_module
from playground.remote import BackendUnavailable, RemoteAgentXMcpClient
from playground.runner import acceptance_checks, run

from sobol_agentx import FeedbackRouter, JsonlFileFeedbackSink

ROOT = Path(__file__).resolve().parents[1]


def _validator(name: str):
    schema = json.loads((ROOT / "schemas" / f"{name}.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def test_self_contract_and_capability_index_are_schema_valid() -> None:
    contract = yaml.safe_load((ROOT / "agentx" / "contract.v2.yaml").read_text(encoding="utf-8"))
    index = json.loads((ROOT / "agentx" / "capability-index.json").read_text(encoding="utf-8"))

    contract_errors = list(_validator("agentx-contract.v2").iter_errors(contract))
    index_errors = list(_validator("capability-index").iter_errors(index))
    assert contract_errors == []
    assert index_errors == []
    assert contract["contract_version"] == 2
    assert contract["product"] == "sobol-agentx"
    assert contract["provenance"] == "DETERMINISTIC_SANDBOX"
    assert index["product"] == "sobol-agentx"
    assert index["truncated"] is False
    assert index["total"] == len(index["capabilities"])

    # Exact capability parity between the contract and the compact index.
    assert [c["name"] for c in index["capabilities"]] == [
        c["name"] for c in contract["capabilities"]
    ]

    # Compact canonical encoding stays inside the documented 2048-byte budget.
    canonical = (
        json.dumps(index, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode("utf-8")
    assert len(canonical) <= 2048

    # Missing proof must remain NOT_RUN with no invented evidence.
    for document in (contract, index):
        verification = document["verification"]
        assert verification["status"] == "NOT_RUN"
        assert verification["evidence"] == []

    scenario_ids = {scenario["id"] for scenario in contract["scenarios"]}
    # Covers the core loop, authoring/onboarding and service lifecycle domains.
    assert {"US-AX-02", "US-AX-01", "US-AX-12", "US-AX-08", "US-AX-09"} <= scenario_ids


def test_text_criteria_report_explicit_unverified_code() -> None:
    checks = acceptance_checks({"decision": "allow"}, ["Review the decision", "decision = allow"])
    assert checks[0] == {
        "criterion": "Review the decision",
        "code": "UNVERIFIED_TEXT_CRITERION",
        "status": "unverified",
        "manual_review_required": True,
        "passed": False,
    }
    assert checks[1]["passed"] is True


def test_native_run_never_reports_deterministic_sandbox(monkeypatch) -> None:
    client = RemoteAgentXMcpClient("http://127.0.0.1:9", token_env="W2B_LABEL_TOKEN")

    class FakeProbe:
        def __init__(self, target, view):
            self.client = client
            self.view = view
            self.trace = {"calls": 0}
            self.app = None

        def call(self, tool, args):
            return {"ok": True, "provenance": "LIVE", "data": {"answer": "ok"}}

    spec = {
        "mode": "DETERMINISTIC_SANDBOX",
        "tools": [{"name": "read_answer"}],
        "capabilities": [
            {"name": "read_answer", "read_only": True, "mutability": "read_only"},
        ],
        "scenarios": [
            {
                "id": "S-1",
                "status": "supported",
                "examples": [{"input": {"tool": "read_answer", "arguments": {}}}],
                "callable_tools": ["read_answer"],
                "acceptance_criteria": ["answer = ok"],
            }
        ],
        "feedback": {"enabled": False, "auto_report_on_run": False},
        "lifecycle": {},
    }
    monkeypatch.setattr(runner_module, "Probe", FakeProbe)
    monkeypatch.setattr(runner_module, "discover", lambda probe: spec)
    report = run(client, "S-1")
    assert report["mode"] == "LIVE_NATIVE_AGENTX"
    assert report["passed"] is True


class _AuthServer:
    """Tiny loopback server that only accepts the current bearer token."""

    def __init__(self) -> None:
        self.holder = {"token": "", "echo": ""}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 - stdlib naming
                expected = "Bearer " + outer.holder["token"]
                if (
                    self.path == "/v1/agentx/scenarios"
                    and self.headers.get("Authorization") == expected
                ):
                    body = {"scenarios": [], "echo": outer.holder["echo"]}
                    status = 200
                else:
                    body = {"error": "unauthorized"}
                    status = 401
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, format, *args):  # pragma: no cover - silence test server
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


def test_remote_token_hot_reload_without_restart(tmp_path: Path, monkeypatch) -> None:
    env = "W2B_HOT_RELOAD_TOKEN"
    monkeypatch.delenv(env + "_FILE", raising=False)
    server = _AuthServer()
    try:
        server.holder["token"] = "tok-one"
        monkeypatch.setenv(env, "tok-one")
        client = RemoteAgentXMcpClient(server.url, token_env=env)
        assert client._request("scenarios")["echo"] == ""

        # Environment-based rotation is picked up on the next request.
        server.holder["token"] = "tok-two-rotated"
        monkeypatch.setenv(env, "tok-two-rotated")
        assert client._request("scenarios")["echo"] == ""

        # A previous token is no longer accepted by the backend.
        server.holder["token"] = "tok-three"
        with pytest.raises(BackendUnavailable):
            client._request("scenarios")

        # A token file takes precedence and is re-read on every request.
        token_file = tmp_path / "bearer.txt"
        token_file.write_text("tok-three\n", encoding="ascii")
        monkeypatch.setenv(env, "tok-two-rotated")
        monkeypatch.setenv(env + "_FILE", str(token_file))
        assert client._request("scenarios")["echo"] == ""
        token_file.write_text("tok-four\r\n", encoding="ascii")
        server.holder["token"] = "tok-four"
        assert client._request("scenarios")["echo"] == ""

        # A configured but empty token file fails closed (no env fallback).
        token_file.write_text("", encoding="ascii")
        with pytest.raises(BackendUnavailable):
            client._request("scenarios")

        # Reflected rotated tokens are still rejected after rotation.
        for leaked in ("tok-two-rotated", "tok-four"):
            with pytest.raises(BackendUnavailable):
                client.check_public({"detail": leaked})
        with pytest.raises(BackendUnavailable):
            client.check_public({"tok-four": True})
        client.check_public({"detail": "public text only"})
    finally:
        server.close()


def test_feedback_sink_correlation_and_permission_hardening(tmp_path: Path) -> None:
    path = tmp_path / "feedback.jsonl"
    sink = JsonlFileFeedbackSink(path)
    router = FeedbackRouter(sink, product_version="0.1.0")
    receipt = router.report({"category": "bug", "severity": "low", "summary": "no correlation"})
    assert receipt.recorded is True
    record = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert re.fullmatch(r"corr_[0-9a-f]{16}", record["correlation_id"])

    explicit = router.report(
        {"category": "bug", "severity": "low", "summary": "explicit correlation"},
        correlation_id="corr_explicit_1",
    )
    assert explicit.recorded is True
    second = json.loads(path.read_text(encoding="utf-8").splitlines()[1])
    assert second["correlation_id"] == "corr_explicit_1"

    diagnostics = sink.security_diagnostics()
    assert "token" not in json.dumps(diagnostics).lower()
    if os.name == "nt":
        assert diagnostics["hardening"] == "windows_owner_only_dacl"
        assert diagnostics["fallback_reason"] is None
    else:
        assert diagnostics["hardening"] == "posix_0600"
        assert (path.stat().st_mode & 0o777) == 0o600
