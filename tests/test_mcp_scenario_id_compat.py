"""Regression tests for canonical scenario identifiers at the MCP boundary."""

from __future__ import annotations

import pytest

from sobol_agentx import (
    AgentXApp,
    CallerContext,
    InMemoryFeedbackSink,
    InMemoryMcpClient,
    McpServer,
    Scenario,
    load_bundled_schema,
    result_structured,
)
from sobol_agentx.mcp.server import TOOL_REPORT_FEEDBACK_SCHEMA, TOOL_SCENARIO_DETAIL_SCHEMA
from sobol_agentx.scenarios import SCENARIO_ID_PATTERN

CANONICAL_IDS = ("SP-01", "SP-16", "S1", "S01", "s_lower_1", "A" * 48)
TRAILING_NEWLINE_IDS = ("SP-01\n", "A" * 48 + "\n")
INVALID_IDS = (
    "../etc",
    "SP/01",
    "SP 01",
    "",
    "A" * 49,
    "SP\n01",
    "SP\t01",
    "SP\x0001",
    "SP\u00e901",
    *TRAILING_NEWLINE_IDS,
)


def _client() -> InMemoryMcpClient:
    app = AgentXApp(
        name="scenario-id-interop",
        version="0.1.0",
        summary="Scenario identifier interoperability fixture.",
        feedback_sink=InMemoryFeedbackSink(),
        feedback_permission="local:feedback",
        default_caller=CallerContext(permissions=frozenset({"local:feedback"})),
    )
    for scenario_id in CANONICAL_IDS:
        app.register_scenario(
            Scenario(
                id=scenario_id,
                title="Scenario identifier",
                human_value="Verify canonical scenario identifiers.",
            )
        )
    return InMemoryMcpClient(McpServer(app))


@pytest.mark.parametrize("scenario_id", CANONICAL_IDS)
def test_mcp_scenario_tools_accept_canonical_ids(scenario_id: str) -> None:
    client = _client()
    detail = client.call_tool("agentx_scenario_detail", {"scenario_id": scenario_id})
    assert detail["isError"] is False
    detail_payload = result_structured(detail)
    assert detail_payload["ok"] is True
    assert detail_payload["id"] == scenario_id

    feedback = client.call_tool(
        "agentx_report_feedback",
        {
            "category": "bug",
            "severity": "low",
            "summary": "Scenario identifier compatibility check.",
            "scenario_id": scenario_id,
        },
    )
    assert feedback["isError"] is False
    feedback_payload = result_structured(feedback)
    assert feedback_payload["ok"] is True
    assert feedback_payload["recorded"] is True


@pytest.mark.parametrize("scenario_id", INVALID_IDS)
def test_mcp_scenario_tools_reject_invalid_ids(scenario_id: str) -> None:
    client = _client()
    detail = client.call_tool("agentx_scenario_detail", {"scenario_id": scenario_id})
    assert detail["isError"] is True
    detail_payload = result_structured(detail)
    assert detail_payload.get("ok") is not True
    assert detail_payload["status"] == 422
    assert detail_payload["code"] == "E_VALIDATION_FAILED"
    assert detail_payload["errors"][0]["code"] == "E_FIELD_PATTERN"

    feedback = client.call_tool(
        "agentx_report_feedback",
        {
            "category": "bug",
            "severity": "low",
            "summary": "Scenario identifier compatibility check.",
            "scenario_id": scenario_id,
        },
    )
    assert feedback["isError"] is True
    feedback_payload = result_structured(feedback)
    assert feedback_payload.get("ok") is not True
    assert feedback_payload["status"] == 422
    assert feedback_payload["code"] == "E_VALIDATION_FAILED"
    assert feedback_payload["errors"][0]["code"] == "E_FIELD_PATTERN"


@pytest.mark.parametrize("scenario_id", TRAILING_NEWLINE_IDS)
def test_trailing_newline_ids_rejected_at_every_boundary(scenario_id: str) -> None:
    with pytest.raises(ValueError, match="Scenario id must match"):
        Scenario(id=scenario_id, title="Invalid identifier", human_value="Check.")

    client = _client()
    detail = client.call_tool("agentx_scenario_detail", {"scenario_id": scenario_id})
    assert detail["isError"] is True
    detail_payload = result_structured(detail)
    assert detail_payload["status"] == 422
    assert detail_payload["code"] == "E_VALIDATION_FAILED"
    assert detail_payload["errors"][0]["code"] == "E_FIELD_PATTERN"

    feedback = client.call_tool(
        "agentx_report_feedback",
        {
            "category": "bug",
            "severity": "low",
            "summary": "Scenario identifier compatibility check.",
            "scenario_id": scenario_id,
        },
    )
    assert feedback["isError"] is True
    feedback_payload = result_structured(feedback)
    assert feedback_payload["status"] == 422
    assert feedback_payload["code"] == "E_VALIDATION_FAILED"
    assert feedback_payload["errors"][0]["code"] == "E_FIELD_PATTERN"


@pytest.mark.parametrize("scenario_id", CANONICAL_IDS)
def test_scenario_registration_accepts_canonical_ids(scenario_id: str) -> None:
    scenario = Scenario(id=scenario_id, title="Scenario identifier", human_value="Check.")
    assert scenario.id == scenario_id


@pytest.mark.parametrize("scenario_id", INVALID_IDS)
def test_scenario_registration_rejects_invalid_ids(scenario_id: str) -> None:
    with pytest.raises(ValueError, match="Scenario id must match"):
        Scenario(id=scenario_id, title="Invalid identifier", human_value="Check.")


def test_scenario_id_patterns_match_canonical_schemas() -> None:
    contract = load_bundled_schema("agentx-contract.v2")
    telemetry = load_bundled_schema("telemetry-event")
    assert (
        TOOL_SCENARIO_DETAIL_SCHEMA["properties"]["scenario_id"]["pattern"]
        == SCENARIO_ID_PATTERN
    )
    assert (
        TOOL_REPORT_FEEDBACK_SCHEMA["properties"]["scenario_id"]["pattern"]
        == SCENARIO_ID_PATTERN
    )
    assert contract["$defs"]["scenarioId"]["pattern"] == SCENARIO_ID_PATTERN
    assert telemetry["properties"]["scenario_id"]["pattern"] == SCENARIO_ID_PATTERN
