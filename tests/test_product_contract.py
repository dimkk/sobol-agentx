"""Product declarations, transport parity and the product-independent Explorer."""

import json
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from jsonschema import Draft202012Validator
from playground.discovery import ROOT, Probe, discover, factories
from playground.export_static import export
from playground.server import serve

from sobol_agentx import (
    AgentXApp,
    Capability,
    InMemoryFeedbackSink,
    InMemoryMcpClient,
    ProductValue,
    ProductVerification,
    Scenario,
    ScenarioExample,
    ScenarioGuidance,
    ScenarioStep,
    canonical_json_bytes,
    is_valid,
    load_bundled_schema,
)

PARTS = ("value", "scenarios", "capabilities", "constraints", "verification", "feedback")


def test_legacy_app_and_compact_index():
    app = AgentXApp(name="legacy", version="7", summary="Technical subtitle")
    app.register_capability(Capability("count", "Count", lambda: 1, public_read_only=True))
    catalog = app.catalog()
    assert catalog["version"] == "7"
    assert catalog["value"] is catalog["verification"] is None
    assert catalog["feedback"]["enabled"] is False
    index = catalog["capability_index"]
    assert index == app.build_capability_index()
    assert index["version"] == 1 and "value" not in index and "verification" not in index
    assert is_valid(index, "capability-index")
    assert discover(app)["scenarios"][0]["id"] == "count"


def test_invalid_declarations():
    with pytest.raises(ValueError):
        ProductValue("reader", " ", "why", "scope")
    for status, evidence in [("PASSED", ()), ("FAILED", ()), ("NOT_RUN", ("claim",)), ("OK", ())]:
        with pytest.raises(ValueError):
            ProductVerification("Inspect", ("Read back",), status, evidence)
    with pytest.raises(ValueError):
        ProductVerification("Inspect", ())


def test_all_factories_publish_both_versions_and_keep_evidence_separate():
    registry = factories()
    assert len(registry) >= 8
    for make in registry.values():
        app = make()
        index = app.build_capability_index()
        assert index["version"] == 2 and len(canonical_json_bytes(index)) <= 2048
        assert is_valid(index, "capability-index")
        catalog = Probe(app).call("agentx_discover", {})
        assert catalog["capability_index"]["version"] == 1
        assert catalog["contract_version"] == 2
        spec = discover(app)
        for key in PARTS:
            assert spec[key]
            if key != "scenarios":
                assert spec[key] == catalog[key] == app.contract_summary()[key]
        assert spec["value"] == index["value"]
        assert index["verification"] == {
            k: v for k, v in spec["verification"].items() if k != "comparisons"
        }
        assert spec["verification"]["status"] == "NOT_RUN"
        assert not spec["verification"]["evidence"]
        assert spec["value"]["outcome"] != spec["summary"]
        assert "fixture" not in str(spec["value"])
        for row in spec["scenarios"] + spec["capabilities"]:
            if row["status"] != "supported":
                assert row["reason"]


def build_sample():
    app = AgentXApp(
        name="library",
        version="1",
        summary="Reservation lookup",
        value=ProductValue("Readers", "Find a reserved book", "Avoid a wasted trip", "No loans"),
        verification=ProductVerification(
            "Compare the shelf with the hold record",
            ("Reader locates the book",),
            "PASSED",
            ("Sample inspection of shelf seven",),
        ),
        policies={"loan_owner": "Desk"},
        default_caller={"roles": ["reader"], "permissions": ["read", "local:feedback"]},
        feedback_permission="local:feedback",
        feedback_sink=InMemoryFeedbackSink(),
    )
    app.register_capability(
        Capability(
            "locate",
            "Look up a shelf",
            lambda: 7,
            permission="read",
            output_schema={"type": "integer"},
        )
    )
    app.register_capability(Capability("loan", "Loan a book", lambda: None, permission="issue"))
    app.register_scenario(
        Scenario(
            "collect",
            "Find my book",
            "Go to the correct shelf",
            capability_refs=["locate"],
            guidance=ScenarioGuidance([ScenarioStep("Check the shelf")]),
            examples=[ScenarioExample("Check", {"tool": "locate", "arguments": {}})],
            acceptance_criteria=["Shelf number is visible"],
        )
    )
    app.register_scenario(
        Scenario("issue", "Issue book", "Record a loan", capability_refs=["loan"])
    )
    return app


def test_v2_schema_agrees_with_runtime():
    app = build_sample()
    index = app.build_capability_index()
    validator = Draft202012Validator(load_bundled_schema("capability-index"))
    validator.validate(index)
    for invalid in (
        {**index, "version": 1},
        {**app.build_capability_index(compact=True), "version": 2},
        {**index, "value": {**index["value"], "why": " "}},
        {**index, "verification": {**index["verification"], "evidence": []}},
        {**index, "verification": {**index["verification"], "status": "NOT_RUN"}},
    ):
        assert not validator.is_valid(invalid)
        assert not is_valid(invalid, "capability-index")
    with pytest.raises(ValueError):
        app.capabilities.build_capability_index(product=app.name, value=app.value, max_bytes=50)


def test_new_product_through_mcp_and_unmodified_explorer(tmp_path):
    client = InMemoryMcpClient(build_sample())

    class Remote:
        list_tools = client.list_tools
        call_tool = client.call_tool

    spec = discover(Remote())
    assert spec["value"]["audience"] == "Readers"
    assert spec["scenarios"][0]["guidance"]["steps"][0]["action"] == "Check the shelf"
    assert spec["scenarios"][1]["reason"] == "permission_denied:missing_permission:issue"
    assert spec["capabilities"][0]["reason"] == "missing_permission:issue"
    assert spec["constraints"]["policies"]["loan_owner"] == "Desk"
    assert spec["constraints"]["roles"] == ["reader"]
    assert spec["verification"]["evidence"] == ["Sample inspection of shelf seven"]
    assert spec["feedback"]["action"] == "agentx_report_feedback"
    tools = {t["name"]: t for t in spec["tools"]}
    assert "loan" not in tools
    assert tools["locate"]["outputSchema"] == {"type": "integer"}
    assert tools[spec["feedback"]["action"]]["inputSchema"]["required"]
    export(tmp_path, {"sample_library": build_sample})
    replay = json.loads((tmp_path / "bundle.json").read_bytes())
    for key in PARTS:
        assert replay["specs"]["sample_library"]["agentx"][key] == spec[key]
    receipt = replay["runs"]["sample_library/agentx/collect/examples/0"]["receipt"]
    assert receipt is None
    assert spec["feedback"]["auto_report_on_run"] is False
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "sample_library" not in html and "innerHTML" not in html
    assert html == (ROOT / "docs/site/index.html").read_text(encoding="utf-8")
    positions = [html.index(f'<section id="{part}"') for part in PARTS]
    assert positions == sorted(positions) and positions[-1] < html.index("Baseline MCP vs AgentX")


def test_feedback_http_is_local_and_rejects_caller_overrides():
    with serve(port=0, registry={"sample": build_sample}) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/api/products/sample/feedback"

            def send(headers=None, **extra):
                payload = {
                    "category": "bug",
                    "severity": "low",
                    "summary": "Shelf missing",
                    **extra,
                }
                req = Request(
                    url,
                    data=json.dumps(payload).encode(),
                    headers={
                        "Content-Type": "application/json",
                        "X-AgentX-Token": server.session_token,
                        **(headers or {}),
                    },
                )
                with urlopen(req, timeout=5) as response:
                    return json.load(response)

            with pytest.raises(HTTPError) as unauth:
                send({"X-AgentX-Token": "invalid"})
            assert unauth.value.code == 401
            assert send()["recorded"]
            assert send(category="invalid")["ok"] is False
            with pytest.raises(HTTPError) as invalid:
                send(caller={"roles": ["editor"]})
            assert invalid.value.code == 400
            for key in ("Host", "Origin"):
                with pytest.raises(HTTPError) as denied:
                    send({key: "example.invalid"})
                assert denied.value.code == 403
        finally:
            server.shutdown()
            thread.join()
