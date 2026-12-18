"""End-to-end MCP tests for demo_game_advisor (in-memory and real stdio subprocess)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from examples.demo_game_advisor.server import (
    DEEP_QUERY_COUNTEREXAMPLE,
    DPS_QUERY,
    ITEM_LOOKUP_QUERY,
    build_app,
)
from sobol_agentx import (
    InMemoryMcpClient,
    McpClientError,
    McpServer,
    StdioMcpClient,
    result_structured,
    validate_document,
)
from tests.scan_helpers import REPO_ROOT, secret_fixtures


def _client(tmp_path: Path) -> InMemoryMcpClient:
    return InMemoryMcpClient(build_app(tmp_path / "feedback.jsonl"))


def test_ac3_ac4_discovery_resources_prompts(tmp_path: Path) -> None:
    client = _client(tmp_path)
    init = client.initialize()
    assert init["protocolVersion"] == "2025-06-18"
    assert init["serverInfo"] == {"name": "arpg-advisor", "version": "0.1.0"}
    assert {"tools", "resources", "prompts"} <= set(init["capabilities"])
    instructions = init["instructions"]
    assert len(instructions) <= 2048
    for needle in (
        "item_lookup",
        "build_dps_estimate",
        "league_economy_prices",
        "auto_trade_execution",
        "feature_flag_disabled:live_economy_feed",
    ):
        assert needle in instructions
    client.notify_initialized()

    tools = client.list_tools()
    names = {tool["name"] for tool in tools}
    assert {
        "graphql_introspect",
        "graphql_search",
        "graphql_validate",
        "graphql_execute",
        "agentx_discover",
        "agentx_scenario_detail",
        "agentx_report_feedback",
    } <= names
    assert "economy_snapshot" not in names  # gated by feature flag for default caller
    for tool in tools:
        assert tool["inputSchema"]["type"] == "object"
        assert tool["inputSchema"]["additionalProperties"] is False
        assert isinstance(tool["annotations"], dict)
        assert tool["annotations"]["openWorldHint"] is False
    execute_tool = next(tool for tool in tools if tool["name"] == "graphql_execute")
    assert execute_tool["annotations"]["readOnlyHint"] is True

    resources = client.list_resources()
    uris = {resource["uri"] for resource in resources}
    assert "agentx://scenarios" in uris
    assert "agentx://scenarios/item_lookup" in uris
    assert "agentx://examples/item_lookup" in uris
    catalog = client.read_resource_json("agentx://scenarios")
    statuses = {item["id"]: (item["status"], item["reason"]) for item in catalog["scenarios"]}
    assert statuses["item_lookup"] == ("supported", None)
    assert statuses["build_dps_estimate"] == ("supported", None)
    assert statuses["league_economy_prices"] == ("gated", "feature_flag_disabled:live_economy_feed")
    assert statuses["auto_trade_execution"] == (
        "unsupported",
        "read_only_advisor_no_trade_execution",
    )
    assert catalog["counts"] == {"supported": 2, "gated": 1, "unsupported": 1}
    detail = client.read_resource_json("agentx://scenarios/item_lookup")
    assert detail["title"] == "Lookup items by slot and level"
    assert detail["acceptance_criteria"]
    assert len(detail["examples"]) >= 1
    assert len(detail["counterexamples"]) >= 2
    examples = client.read_resource_json("agentx://examples/item_lookup")
    assert examples["examples"][0]["expected_outcome"]
    assert examples["counterexamples"]

    discover = result_structured(client.call_tool("agentx_discover", {}))
    assert discover["ok"] is True
    assert discover["product"] == "arpg-advisor"
    assert discover["version"] == "0.1.0"
    assert discover["counts"] == {"supported": 2, "gated": 1, "unsupported": 1}
    index = discover["capability_index"]
    assert len(json.dumps(index).encode("utf-8")) <= 2048
    assert not validate_document(index, "capability-index").errors
    supported_only = result_structured(
        client.call_tool("agentx_discover", {"include_unavailable": False})
    )
    assert {item["id"] for item in supported_only["scenarios"]} == {
        "item_lookup",
        "build_dps_estimate",
    }
    tagged = result_structured(client.call_tool("agentx_discover", {"tag": "economy"}))
    assert [item["id"] for item in tagged["scenarios"]] == ["league_economy_prices"]

    scenario_detail = result_structured(
        client.call_tool("agentx_scenario_detail", {"scenario_id": "build_dps_estimate"})
    )
    assert scenario_detail["id"] == "build_dps_estimate"
    assert scenario_detail["status"] == "supported"
    assert scenario_detail["examples"][0]["input"]["tool"] == "graphql_execute"
    missing = client.call_tool("agentx_scenario_detail", {"scenario_id": "nope"})
    assert missing["isError"] is True
    assert result_structured(missing)["status"] == 404
    assert result_structured(missing)["code"] == "E_SCENARIO_NOT_FOUND"

    prompts = client.list_prompts()
    prompt_names = {prompt["name"] for prompt in prompts}
    assert prompt_names == {
        "agentx_scenario_item_lookup",
        "agentx_scenario_build_dps_estimate",
    }
    prompt = client.get_prompt("agentx_scenario_item_lookup", {"context": "level 20 helmet"})
    message = prompt["messages"][0]["content"]["text"]
    assert "item_lookup" in message
    assert "Acceptance criteria" in message
    assert "Free composition" in message
    with pytest.raises(McpClientError) as denied_prompt:
        client.get_prompt("agentx_scenario_league_economy_prices")
    assert denied_prompt.value.data["code"] == "E_PROMPT_NOT_FOUND"
    with pytest.raises(McpClientError) as denied_resource:
        client.read_resource("agentx://unknown/thing")
    assert denied_resource.value.data["code"] == "E_RESOURCE_NOT_FOUND"


def test_ac4_dynamic_feature_flag_and_boundaries(tmp_path: Path) -> None:
    client = _client(tmp_path)
    flagged = {"subject": "tool-client", "roles": ["reader"], "feature_flags": ["live_economy_feed"]}
    app = client.server.app
    trusted = InMemoryMcpClient(McpServer(app, default_caller=app.policy.resolve_caller(flagged)))
    catalog = result_structured(trusted.call_tool("agentx_discover", {}))
    statuses = {item["id"]: item["status"] for item in catalog["scenarios"]}
    assert statuses["league_economy_prices"] == "supported"
    assert statuses["auto_trade_execution"] == "unsupported"
    flagged_tools = {tool["name"] for tool in trusted.list_tools()}
    assert "economy_snapshot" in flagged_tools
    snapshot = trusted.call_tool("economy_snapshot", {"itemId": "item_ember_ring"})
    assert snapshot["isError"] is False
    data = result_structured(snapshot)["data"]["data"]["economySnapshot"]
    assert data["source"] == "bundled-demo-snapshot"
    assert data["estimatedPrice"] > 0

    # Gate is enforced at the capability boundary too, not only in discovery.
    gated_call = client.call_tool("economy_snapshot", {"itemId": "item_ember_ring"})
    assert gated_call["isError"] is True
    problem = result_structured(gated_call)
    assert problem["status"] == 403 and problem["code"] == "E_PERMISSION_DENIED"
    auto = result_structured(
        client.call_tool("agentx_discover", {}, caller=flagged)
    )["scenarios"]
    auto_entry = next(item for item in auto if item["id"] == "auto_trade_execution")
    assert auto_entry["status"] == "unsupported"
    assert auto_entry["reason"] == "read_only_advisor_no_trade_execution"


def test_ac5_graphql_tools_over_mcp(tmp_path: Path) -> None:
    client = _client(tmp_path)
    intro = result_structured(
        client.call_tool("graphql_introspect", {"type_name": "Item"})
    )
    assert intro["ok"] is True
    assert {field["name"] for field in intro["data"]["fields"]} >= {"id", "name", "requiredLevel"}
    root = result_structured(client.call_tool("graphql_introspect", {}))
    assert root["data"]["mutationsEnabled"] is False
    assert any(field["name"] == "estimateDps" for field in root["data"]["queryFields"])
    search = result_structured(client.call_tool("graphql_search", {"query": "dps"}))
    assert any(match["field"] == "estimateDps" for match in search["data"]["matches"])

    valid = result_structured(
        client.call_tool(
            "graphql_validate",
            {"document": ITEM_LOOKUP_QUERY, "variables": {"slot": "helmet", "maxLevel": 20}},
        )
    )
    assert valid["data"]["valid"] is True

    executed = result_structured(
        client.call_tool(
            "graphql_execute",
            {"document": ITEM_LOOKUP_QUERY, "variables": {"slot": "helmet", "maxLevel": 20}},
        )
    )
    payload = executed["data"]["data"]["items"]
    assert payload["coverage"] == "covered"
    assert payload["excludedUnknownLevelCount"] == 0
    assert payload["excludedAboveLevelCount"] == 1  # iron helm requires level 28
    assert {item["id"] for item in payload["items"]} == {
        "item_vanguard_helm",
        "item_scout_hood",
    }
    assert payload["provenance"][0]["source"] == "bundled-catalog"

    ring = result_structured(
        client.call_tool(
            "graphql_execute",
            {"document": ITEM_LOOKUP_QUERY, "variables": {"slot": "ring", "maxLevel": 20}},
        )
    )
    ring_payload = ring["data"]["data"]["items"]
    assert ring_payload["coverage"] == "covered"
    assert ring_payload["excludedUnknownLevelCount"] == 1
    assert ring_payload["items"] == []

    dps = result_structured(
        client.call_tool(
            "graphql_execute",
            {
                "document": DPS_QUERY,
                "variables": {
                    "skillId": "skill_cleave",
                    "weaponDps": 120.0,
                    "attackSpeed": 1.4,
                    "critChance": 25.0,
                    "critMultiplier": 1.8,
                },
            },
        )
    )
    estimate = dps["data"]["data"]["estimateDps"]
    assert estimate["coverage"] == "covered"
    assert estimate["estimatedDps"] == pytest.approx(322.56)
    assert estimate["assumptions"]

    mutation = client.call_tool(
        "graphql_execute",
        {"document": 'mutation { deleteItem(id: "item_iron_rod") { id } }'},
    )
    assert mutation["isError"] is True
    problem = result_structured(mutation)
    assert problem["status"] == 422
    assert problem["code"] == "E_GRAPHQL_MUTATION_FORBIDDEN"
    assert problem["retryable"] is False
    assert problem["type"] == "urn:agentx:problem:e-graphql-mutation-forbidden"
    assert problem["title"] and problem["detail"]
    assert problem["recovery_hints"]
    assert problem["correlation_id"].startswith("corr_")

    deep = client.call_tool(
        "graphql_execute", {"document": DEEP_QUERY_COUNTEREXAMPLE}
    )
    assert deep["isError"] is True
    deep_problem = result_structured(deep)
    assert deep_problem["status"] == 422
    assert deep_problem["code"] == "E_GRAPHQL_DEPTH_EXCEEDED"
    assert deep_problem["recovery_hints"]

    invalid = client.call_tool("graphql_validate", {"document": "{ unknownField }"})
    assert invalid["isError"] is True
    invalid_problem = result_structured(invalid)
    assert invalid_problem["code"] == "E_GRAPHQL_VALIDATION_FAILED"
    assert invalid_problem["errors"]

    bad_args = client.call_tool("graphql_execute", {"document": ITEM_LOOKUP_QUERY, "extra": 1})
    assert bad_args["isError"] is True
    bad_args_problem = result_structured(bad_args)
    assert bad_args_problem["code"] == "E_VALIDATION_FAILED"
    assert bad_args_problem["status"] == 422
    assert bad_args_problem["errors"][0]["field_path"] == ""
    assert bad_args_problem["errors"][0]["code"] == "E_ADDITIONAL_PROPERTY"

    unknown = client.call_tool("not_a_tool", {})
    assert unknown["isError"] is True
    assert result_structured(unknown)["code"] == "E_TOOL_NOT_FOUND"


def test_ac7_feedback_jsonl_redaction_dedup_and_rate_limit(tmp_path: Path) -> None:
    secrets = secret_fixtures()
    client = _client(tmp_path)
    feedback_path = tmp_path / "feedback.jsonl"
    summary = (
        "Crash with "
        + secrets["bearer"]
        + " jwt "
        + secrets["jwt"]
        + " key "
        + secrets["api_key"]
        + " gh "
        + secrets["gh_token"]
        + " pat "
        + secrets["pat"]
    )
    excerpt = (
        "path "
        + secrets["windows_path"]
        + " posix "
        + secrets["posix_path"]
        + " home "
        + secrets["home_path"]
        + " email "
        + secrets["email"]
        + " pk "
        + secrets["private_key"]
    )
    result = client.call_tool(
        "agentx_report_feedback",
        {
            "category": "wrong_boundary",
            "severity": "high",
            "summary": summary,
            "scenario_id": "item_lookup",
            "tool_name": "graphql_execute",
            "input_excerpt": excerpt,
            "correlation_id": "corr_feedback_e2e",
        },

    )
    assert result["isError"] is False
    receipt = result_structured(result)
    assert receipt["ok"] is True
    assert receipt["receipt_id"].startswith("rcpt_")
    assert receipt["recorded"] is True
    assert receipt["deduplicated"] is False
    assert receipt["sink"] == "jsonl_file"
    assert receipt["receipt_id"] in result["content"][0]["text"]

    lines = feedback_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    raw_line = lines[0]
    assert len(raw_line.encode("utf-8")) <= 4096
    stored = json.loads(raw_line)
    for value in secrets.values():
        assert value not in raw_line, value
    assert "alice" not in raw_line and "example" not in raw_line
    assert "[REDACTED]" in stored["summary"]
    assert stored["correlation_id"] == "corr_feedback_e2e"
    assert stored["product_version"] == "0.1.0"

    duplicate = result_structured(
        client.call_tool(
            "agentx_report_feedback",
            {
                "category": "wrong_boundary",
                "severity": "low",
                "summary": summary,
                "scenario_id": "item_lookup",
                "tool_name": "graphql_execute",
            },
        )
    )
    assert duplicate["deduplicated"] is True
    assert duplicate["receipt_id"] == receipt["receipt_id"]
    assert len(feedback_path.read_text(encoding="utf-8").splitlines()) == 1

    # Rate limit: 20 accepted events per 60s window, dedup does not consume quota.
    rate_app = build_app(tmp_path / "rate.jsonl")
    rate_client = InMemoryMcpClient(rate_app)
    for index in range(20):
        ok = rate_client.call_tool(
            "agentx_report_feedback",
            {"category": "other", "severity": "low", "summary": f"distinct event {index}"},
        )
        assert ok["isError"] is False, index
    limited = rate_client.call_tool(
        "agentx_report_feedback",
        {"category": "other", "severity": "low", "summary": "distinct event 20"},
    )
    assert limited["isError"] is True
    problem = result_structured(limited)
    assert problem["status"] == 429
    assert problem["code"] == "E_FEEDBACK_RATE_LIMITED"
    assert problem["retryable"] is True
    assert problem["recovery_hints"]
    assert len((tmp_path / "rate.jsonl").read_text(encoding="utf-8").splitlines()) == 20


def test_ac3_ac5_ac7_stdio_subprocess_e2e(tmp_path: Path, subprocess_env: dict[str, str]) -> None:
    feedback_path = tmp_path / "stdio_feedback.jsonl"
    env = dict(subprocess_env)
    env["AGENTX_FEEDBACK_PATH"] = str(feedback_path)
    command = [sys.executable, "-m", "examples.demo_game_advisor.server"]
    with StdioMcpClient(command, cwd=REPO_ROOT, env=env) as client:
        init = client.initialize(client_info={"name": "pytest-stdio", "version": "0.1.0"})
        assert init["serverInfo"] == {"name": "arpg-advisor", "version": "0.1.0"}
        assert len(init["instructions"]) <= 2048
        assert "item_lookup" in init["instructions"]
        client.notify_initialized()
        tool_names = {tool["name"] for tool in client.list_tools()}
        assert {"graphql_execute", "agentx_discover", "agentx_report_feedback"} <= tool_names
        discover = result_structured(client.call_tool("agentx_discover", {}))
        assert discover["counts"] == {"supported": 2, "gated": 1, "unsupported": 1}
        executed = result_structured(
            client.call_tool(
                "graphql_execute",
                {"document": ITEM_LOOKUP_QUERY, "variables": {"slot": "helmet", "maxLevel": 20}},
            )
        )
        assert executed["data"]["data"]["items"]["coverage"] == "covered"
        mutation = client.call_tool(
            "graphql_execute", {"document": 'mutation { deleteItem(id: "x") { id } }'}
        )
        assert mutation["isError"] is True
        assert result_structured(mutation)["code"] == "E_GRAPHQL_MUTATION_FORBIDDEN"
        feedback = result_structured(
            client.call_tool(
                "agentx_report_feedback",
                {"category": "bug", "severity": "low", "summary": "stdio feedback event"},
            )
        )
        assert feedback["receipt_id"].startswith("rcpt_")
        catalog = client.read_resource_json("agentx://scenarios")
        assert catalog["counts"]["unsupported"] == 1
        prompts = {prompt["name"] for prompt in client.list_prompts()}
        assert "agentx_scenario_item_lookup" in prompts
        assert client.stray_stdout_lines == []
    assert feedback_path.exists()
    stored = json.loads(feedback_path.read_text(encoding="utf-8").splitlines()[0])
    assert stored["summary"] == "stdio feedback event"
    assert stored["receipt_id"] == feedback["receipt_id"]
