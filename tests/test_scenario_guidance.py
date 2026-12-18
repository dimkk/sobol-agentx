import pytest
from playground.discovery import Probe, discover

from sobol_agentx import AgentXApp, Scenario, ScenarioGuidance, ScenarioStep
from sobol_agentx.mcp.protocol import TOOL_DISCOVER, TOOL_SCENARIO_DETAIL


def test_optional_guidance_both_discovery_views():
    app = AgentXApp(name="test", version="1", summary="Test")
    bare = Scenario("bare", "Old", "Old contract")
    app.register_scenario(bare)
    guidance = ScenarioGuidance(
        [
            ScenarioStep(
                "ask", ["name"], ["choice"], ["which?"], {"no": "stop"}, ["confirmed"], "retry"
            )
        ],
        "report optionally",
    )
    app.register_scenario(Scenario("guided", "New", "New contract", guidance=guidance))
    p = Probe(app)
    old, new = p.call(TOOL_DISCOVER, {})["scenarios"]
    assert "guidance" not in old and "guidance" not in bare.to_detail("supported", None)
    assert (
        new["guidance"]
        == guidance.to_dict()
        == p.call(TOOL_SCENARIO_DETAIL, {"scenario_id": "guided"})["guidance"]
    )
    new["guidance"]["steps"][0]["inputs"].clear()
    assert discover(app)["scenarios"][1]["guidance"]["steps"][0]["inputs"] == ["name"]
    assert not any("guidance" in s for s in discover(app, "baseline")["scenarios"])


@pytest.mark.parametrize(
    "construct",
    [
        lambda: ScenarioStep(" "),
        lambda: ScenarioStep("read", inputs="text"),
        lambda: ScenarioStep("read", branches={"yes": " "}),
        lambda: ScenarioStep("read", checks=[False]),
        lambda: ScenarioStep("read", clarify=[""]),
        lambda: ScenarioStep("read", recovery=1),
        lambda: ScenarioGuidance([]),
        lambda: ScenarioGuidance(["read"]),
        lambda: ScenarioGuidance([ScenarioStep("read")], gap_policy=False),
        lambda: Scenario("test", "Read", "Read a book", guidance={}),
    ],
)
def test_bad_guidance(construct):
    with pytest.raises(ValueError):
        construct()
