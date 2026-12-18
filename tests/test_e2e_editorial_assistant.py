"""End-to-end MCP tests for demo_editorial_assistant (RBAC + lifecycle + stdio)."""

from __future__ import annotations

import sys
from pathlib import Path

from examples.demo_editorial_assistant.server import build_app
from sobol_agentx import (
    InMemoryMcpClient,
    McpServer,
    StdioMcpClient,
    result_structured,
    validate_document,
)
from tests.scan_helpers import REPO_ROOT

READER = {"subject": "reader-1", "roles": ["reader"]}
EDITOR = {"subject": "editor-1", "roles": ["editor"]}
ADMIN = {"subject": "admin-1", "roles": ["admin"]}


def _client(tmp_path: Path, identity=EDITOR) -> InMemoryMcpClient:
    app = build_app(tmp_path / "feedback.jsonl")
    return InMemoryMcpClient(McpServer(app, default_caller=app.policy.resolve_caller(identity)))


def _assert_problem(result: dict, *, status: int, code: str) -> dict:
    assert result["isError"] is True
    problem = result_structured(result)
    assert problem["status"] == status
    assert problem["code"] == code
    assert problem["type"].startswith("urn:agentx:problem:")
    assert problem["title"] and problem["detail"]
    assert "retryable" in problem
    assert "recovery_hints" in problem
    assert problem["correlation_id"].startswith("corr_")
    return problem


def _plan_args(**overrides: object) -> dict:
    payload = {
        "article_id": "article_release_notes",
        "title": "Release notes v2",
        "summary": "Updated notes for the catalog release.",
        "status": "published",
    }
    payload.update(overrides)
    return payload


def test_ac3_ac4_discovery_rbac_boundaries(tmp_path: Path) -> None:
    client = _client(tmp_path, READER)
    editor = _client(tmp_path, EDITOR)
    admin = _client(tmp_path, ADMIN)
    reader_init = client.initialize()
    instructions = reader_init["instructions"]
    assert len(instructions) <= 2048
    assert "catalog_search" in instructions
    assert "draft_publish_update" in instructions
    assert "bulk_archive_delete" in instructions
    assert "external_ad_bidding" in instructions
    assert "permission_denied:missing_permission:catalog:write" in instructions

    reader_catalog = result_structured(client.call_tool("agentx_discover", {}))
    statuses = {
        item["id"]: (item["status"], item["reason"]) for item in reader_catalog["scenarios"]
    }
    assert statuses["catalog_search"] == ("supported", None)
    assert statuses["draft_publish_update"] == (
        "gated",
        "permission_denied:missing_permission:catalog:write",
    )
    assert statuses["bulk_archive_delete"] == (
        "gated",
        "permission_denied:missing_permission:catalog:admin",
    )
    assert statuses["external_ad_bidding"] == (
        "unsupported",
        "editorial_assistant_no_advertising_bidding",
    )
    assert reader_catalog["counts"] == {"supported": 1, "gated": 2, "unsupported": 1}

    editor_catalog = result_structured(editor.call_tool("agentx_discover", {}))
    editor_statuses = {item["id"]: item["status"] for item in editor_catalog["scenarios"]}
    assert editor_statuses["catalog_search"] == "supported"
    assert editor_statuses["draft_publish_update"] == "supported"
    assert editor_statuses["bulk_archive_delete"] == "gated"
    assert editor_statuses["external_ad_bidding"] == "unsupported"

    admin_catalog = result_structured(admin.call_tool("agentx_discover", {}))
    admin_statuses = {item["id"]: item["status"] for item in admin_catalog["scenarios"]}
    assert admin_statuses["bulk_archive_delete"] == "supported"
    assert admin_statuses["external_ad_bidding"] == "unsupported"

    reader_tools = {tool["name"] for tool in client.list_tools()}
    assert "catalog_search" in reader_tools
    assert "plan_draft_publish_update" not in reader_tools
    assert "plan_bulk_archive_delete" not in reader_tools
    assert {"agentx_discover", "agentx_scenario_detail", "agentx_report_feedback"} <= reader_tools
    editor_tools = {tool["name"] for tool in editor.list_tools()}
    assert {
        "plan_draft_publish_update",
        "apply_draft_publish_update",
        "verify_draft_publish_update",
        "rollback_draft_publish_update",
    } <= editor_tools
    assert "plan_bulk_archive_delete" not in editor_tools
    admin_tools = {tool["name"] for tool in admin.list_tools()}
    assert "plan_bulk_archive_delete" in admin_tools
    assert "apply_bulk_archive_delete" in admin_tools

    reader_search = client.call_tool("catalog_search", {"query": "guide"})
    assert reader_search["isError"] is False
    data = result_structured(reader_search)["data"]
    assert data["coverage"] == "covered"
    assert data["total"] == 2
    assert all(article["status"] == "published" for article in data["articles"])

    reader_plan = client.call_tool("plan_draft_publish_update", _plan_args())
    problem = _assert_problem(reader_plan, status=403, code="E_PERMISSION_DENIED")
    assert problem["retryable"] is False
    assert problem["recovery_hints"]
    for tool, args in (
        ("apply_draft_publish_update", {"plan_id": "plan_dummy_0001"}),
        ("verify_draft_publish_update", {"plan_id": "plan_dummy_0001"}),
        ("rollback_draft_publish_update", {"plan_id": "plan_dummy_0001", "expected_revision": 2}),
        ("plan_bulk_archive_delete", {"from_status": "draft", "to_status": "archived"}),
    ):
        denied = client.call_tool(tool, args)
        _assert_problem(denied, status=403, code="E_PERMISSION_DENIED")

    editor_bulk = editor.call_tool(
        "plan_bulk_archive_delete",
        {"from_status": "draft", "to_status": "archived"},
    )
    _assert_problem(editor_bulk, status=403, code="E_PERMISSION_DENIED")

    prompts = client.list_prompts()
    assert {prompt["name"] for prompt in prompts} == {"agentx_scenario_catalog_search"}
    editor_prompts = editor.list_prompts()
    assert {prompt["name"] for prompt in editor_prompts} == {
        "agentx_scenario_catalog_search",
        "agentx_scenario_draft_publish_update",
    }


def test_ac6_editor_plan_apply_verify_rollback(tmp_path: Path) -> None:
    client = _client(tmp_path)
    plan_result = client.call_tool("plan_draft_publish_update", _plan_args())
    assert plan_result["isError"] is False
    plan_payload = result_structured(plan_result)
    plan_lifecycle = plan_payload["lifecycle"]
    assert validate_document(plan_lifecycle, "lifecycle-result").errors == []
    assert plan_lifecycle["phase"] == "plan"
    assert plan_lifecycle["status"] == "ok"
    assert plan_lifecycle["evaluation"] == "evaluated"
    assert plan_lifecycle["budget"]["exhausted"] == "none"
    handle = plan_lifecycle["plan_handle"]
    assert handle["plan_id"].startswith("plan_")
    assert len(handle["document_sha256"]) == 64
    assert handle["expected_revision"] == 1
    assert handle["idempotency_key"].startswith("idem_")
    assert plan_payload["phase"] == "plan"

    applied_result = client.call_tool("apply_draft_publish_update", handle)
    assert applied_result["isError"] is False
    applied = result_structured(applied_result)
    assert validate_document(applied["lifecycle"], "lifecycle-result").errors == []
    assert applied["lifecycle"]["phase"] == "apply"
    assert applied["lifecycle"]["status"] == "ok"
    assert applied["idempotent_replay"] is False
    assert applied["data"]["revision"] == 2
    assert applied["data"]["title"] == "Release notes v2"
    assert applied["data"]["status"] == "published"

    replay_result = client.call_tool("apply_draft_publish_update", handle)
    assert replay_result["isError"] is False
    replay = result_structured(replay_result)
    assert replay["idempotent_replay"] is True
    assert replay["lifecycle"]["phase"] == "apply"
    assert replay["lifecycle"]["status"] == "ok"
    assert replay["data"]["revision"] == 2
    assert (
        replay["lifecycle"]["budget"]["steps_used"] == applied["lifecycle"]["budget"]["steps_used"]
    )

    search = result_structured(client.call_tool("catalog_search", {"query": "Release"}))
    article = search["data"]["articles"][0]
    assert article["title"] == "Release notes v2"
    assert article["status"] == "published"
    assert article["revision"] == 2  # replay did not increment again

    verify_result = client.call_tool("verify_draft_publish_update", {"plan_id": handle["plan_id"]})
    assert verify_result["isError"] is False
    verify = result_structured(verify_result)
    assert validate_document(verify["lifecycle"], "lifecycle-result").errors == []
    report = verify["lifecycle"]["verify_report"]
    assert verify["lifecycle"]["phase"] == "verify"
    assert verify["lifecycle"]["status"] == "ok"
    assert report["passed"] is True
    assert report["not_run"] == 0
    assert all(check["status"] == "pass" for check in report["checks"])

    wrong_key = dict(handle)
    wrong_key["idempotency_key"] = "idem_different_0001"
    conflict = client.call_tool("apply_draft_publish_update", wrong_key)
    _assert_problem(conflict, status=409, code="E_IDEMPOTENCY_CONFLICT")

    rollback_result = client.call_tool(
        "rollback_draft_publish_update",
        {"plan_id": handle["plan_id"], "expected_revision": 2},
    )
    assert rollback_result["isError"] is False
    rollback = result_structured(rollback_result)
    assert validate_document(rollback["lifecycle"], "lifecycle-result").errors == []
    assert rollback["lifecycle"]["phase"] == "rollback"
    assert rollback["lifecycle"]["status"] == "ok"
    assert rollback["data"]["restored"]["title"] == "Release notes"
    assert rollback["data"]["restored"]["revision"] == 1

    restored = result_structured(client.call_tool("catalog_search", {"query": "Release"}))["data"][
        "articles"
    ][0]
    assert restored["title"] == "Release notes"
    assert restored["status"] == "draft"
    assert restored["revision"] == 1

    verify_after_rollback = client.call_tool(
        "verify_draft_publish_update", {"plan_id": handle["plan_id"]}
    )
    _assert_problem(verify_after_rollback, status=409, code="E_PLAN_NOT_APPLIED")


def test_ac6_conflicts_validation_and_errors(tmp_path: Path) -> None:
    client = _client(tmp_path)
    base_args = _plan_args(
        article_id="article_welcome",
        title="Welcome v2",
        summary="Updated onboarding article.",
    )
    plan_a = result_structured(client.call_tool("plan_draft_publish_update", base_args))
    handle_a = plan_a["lifecycle"]["plan_handle"]
    plan_b_args = dict(base_args, title="Welcome v3")
    plan_b = result_structured(client.call_tool("plan_draft_publish_update", plan_b_args))
    handle_b = plan_b["lifecycle"]["plan_handle"]
    apply_b = client.call_tool("apply_draft_publish_update", handle_b)
    assert apply_b["isError"] is False
    assert result_structured(apply_b)["data"]["revision"] == 2

    stale = client.call_tool("apply_draft_publish_update", handle_a)
    stale_problem = _assert_problem(stale, status=409, code="E_REVISION_CONFLICT")
    assert stale_problem["recovery_hints"]
    assert stale_problem["retryable"] is False
    current = result_structured(client.call_tool("catalog_search", {"query": "Welcome"}))["data"][
        "articles"
    ][0]
    assert current["title"] == "Welcome v3"
    assert current["revision"] == 2

    plan_c = result_structured(
        client.call_tool(
            "plan_draft_publish_update",
            dict(base_args, title="Welcome v4"),
        )
    )
    handle_c = plan_c["lifecycle"]["plan_handle"]
    bad_sha = dict(handle_c, document_sha256="0" * 64)
    doc_conflict = client.call_tool("apply_draft_publish_update", bad_sha)
    _assert_problem(doc_conflict, status=409, code="E_DOCUMENT_CONFLICT")

    missing_field = client.call_tool(
        "apply_draft_publish_update",
        {"plan_id": handle_c["plan_id"]},
    )
    validation = _assert_problem(missing_field, status=422, code="E_VALIDATION_FAILED")
    assert validation["errors"]
    assert any(item["code"] == "E_REQUIRED_FIELD" for item in validation["errors"])

    plan_bad_status = client.call_tool("plan_draft_publish_update", _plan_args(status="deleted"))
    _assert_problem(plan_bad_status, status=422, code="E_VALIDATION_FAILED")

    plan_bad_field = client.call_tool(
        "plan_draft_publish_update", {**_plan_args(), "extra_field": 1}
    )
    bad_field = _assert_problem(plan_bad_field, status=422, code="E_VALIDATION_FAILED")
    assert bad_field["errors"][0]["code"] == "E_ADDITIONAL_PROPERTY"

    unknown_article = client.call_tool(
        "plan_draft_publish_update",
        _plan_args(article_id="article_missing"),
    )
    _assert_problem(unknown_article, status=404, code="E_RESOURCE_NOT_FOUND")

    unknown_plan = client.call_tool(
        "apply_draft_publish_update",
        {
            "plan_id": "plan_missing_0001",
            "expected_revision": 1,
            "document_sha256": "a" * 64,
            "idempotency_key": "idem_missing_0001",
        },
    )
    _assert_problem(unknown_plan, status=404, code="E_PLAN_NOT_FOUND")

    raw_mutating = client.call_tool("draft_publish_update", _plan_args())
    _assert_problem(raw_mutating, status=422, code="E_PLAN_REQUIRED")


def test_ac6_admin_bulk_archive_lifecycle(tmp_path: Path) -> None:
    client = _client(tmp_path, ADMIN)
    plan_payload = result_structured(
        client.call_tool(
            "plan_bulk_archive_delete",
            {"from_status": "draft", "to_status": "archived"},
        )
    )
    handle = plan_payload["lifecycle"]["plan_handle"]
    assert handle["expected_revision"] == 1
    assert validate_document(plan_payload["lifecycle"], "lifecycle-result").errors == []

    not_applied = client.call_tool("verify_bulk_archive_delete", {"plan_id": handle["plan_id"]})
    _assert_problem(not_applied, status=409, code="E_PLAN_NOT_APPLIED")

    for extra in ({}, {"confirm_plan_id": "plan_different"}):
        denied = client.call_tool("apply_bulk_archive_delete", handle | extra)
        assert denied["isError"]
        lifecycle = result_structured(denied)["lifecycle"]
        assert lifecycle["status"] == "needs_confirmation"
        assert not validate_document(lifecycle, "lifecycle-result").errors
    handle["confirm_plan_id"] = handle["plan_id"]
    applied = retry = client.call_tool("apply_bulk_archive_delete", handle)
    assert applied["isError"] is False
    payload = result_structured(applied)
    assert payload["data"]["count"] == 1
    assert payload["data"]["updated"] == ["article_release_notes"]
    assert payload["data"]["globalRevision"] == 2
    assert validate_document(payload["lifecycle"], "lifecycle-result").errors == []

    verify_payload = result_structured(
        client.call_tool("verify_bulk_archive_delete", {"plan_id": handle["plan_id"]})
    )
    report = verify_payload["lifecycle"]["verify_report"]
    assert verify_payload["lifecycle"]["status"] == "ok"
    assert report["passed"] is True and report["not_run"] == 0
    check_ids = {check["id"] for check in report["checks"]}
    assert check_ids == {"bulk.source_status_cleared", "bulk.destination_present"}

    archived = result_structured(client.call_tool("catalog_search", {"status": "archived"}))["data"]
    assert archived["total"] == 1
    assert archived["articles"][0]["id"] == "article_release_notes"

    rollback = result_structured(
        client.call_tool(
            "rollback_bulk_archive_delete",
            {"plan_id": handle["plan_id"], "expected_revision": 2},
        )
    )
    assert rollback["lifecycle"]["status"] == "ok"
    assert rollback["data"]["restoredCount"] == 3
    assert rollback["data"]["globalRevision"] == 1
    drafts = result_structured(client.call_tool("catalog_search", {"status": "draft"}))["data"]
    assert drafts["total"] == 1
    assert drafts["articles"][0]["id"] == "article_release_notes"
    assert drafts["articles"][0]["status"] == "draft"
    assert retry["isError"] is False

    invalid_transition = client.call_tool(
        "plan_bulk_archive_delete",
        {"from_status": "draft", "to_status": "draft"},
    )
    _assert_problem(invalid_transition, status=422, code="E_DOMAIN_REJECTED")


def test_ac3_ac6_ac7_editorial_stdio_subprocess(
    tmp_path: Path, subprocess_env: dict[str, str]
) -> None:
    feedback_path = tmp_path / "editorial_stdio_feedback.jsonl"
    env = dict(subprocess_env)
    env["AGENTX_FEEDBACK_PATH"] = str(feedback_path)
    command = [sys.executable, "-m", "examples.demo_editorial_assistant.server"]
    with StdioMcpClient(command, cwd=REPO_ROOT, env=env) as client:
        init = client.initialize()
        assert init["serverInfo"] == {"name": "editorial-assistant", "version": "0.1.0"}
        assert "permission_denied:missing_permission:catalog:write" in init["instructions"]
        client.notify_initialized()

        reader_catalog = result_structured(client.call_tool("agentx_discover", {}, caller=READER))
        assert reader_catalog["counts"] == {"supported": 1, "gated": 2, "unsupported": 1}

        reader_denied = client.call_tool("plan_draft_publish_update", _plan_args(), caller=READER)
        _assert_problem(reader_denied, status=403, code="E_PERMISSION_DENIED")

        spoof = client.call_tool("plan_draft_publish_update", _plan_args(), caller=ADMIN)
        _assert_problem(spoof, status=403, code="E_PERMISSION_DENIED")

    editor_command = [
        sys.executable,
        "-c",
        "from examples.demo_editorial_assistant.server import build_app; "
        "from sobol_agentx import McpServer, CallerContext; "
        "import os; from pathlib import Path; "
        "app = build_app(Path(os.environ['AGENTX_FEEDBACK_PATH'])); "
        "McpServer(app, default_caller=CallerContext(roles=frozenset({'editor'}))).serve_stdio()",
    ]
    with StdioMcpClient(editor_command, cwd=REPO_ROOT, env=env) as client:
        plan = result_structured(
            client.call_tool("plan_draft_publish_update", _plan_args(), caller=EDITOR)
        )
        handle = plan["lifecycle"]["plan_handle"]
        applied = result_structured(
            client.call_tool("apply_draft_publish_update", handle, caller=EDITOR)
        )
        assert applied["data"]["revision"] == 2
        replay = result_structured(
            client.call_tool("apply_draft_publish_update", handle, caller=EDITOR)
        )
        assert replay["idempotent_replay"] is True
        verified = result_structured(
            client.call_tool(
                "verify_draft_publish_update", {"plan_id": handle["plan_id"]}, caller=EDITOR
            )
        )
        assert verified["lifecycle"]["verify_report"]["passed"] is True
        rolled = result_structured(
            client.call_tool(
                "rollback_draft_publish_update",
                {"plan_id": handle["plan_id"], "expected_revision": 2},
                caller=EDITOR,
            )
        )
        assert rolled["data"]["restored"]["revision"] == 1

        feedback = result_structured(
            client.call_tool(
                "agentx_report_feedback",
                {
                    "category": "unclear_contract",
                    "severity": "medium",
                    "summary": "stdio editorial feedback",
                },
                caller=READER,
            )
        )
        assert feedback["receipt_id"].startswith("rcpt_")
        assert client.stray_stdout_lines == []
    assert feedback_path.exists()
