"""Tests for read-only contract bundles, registry files and honest provenance."""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import os
import subprocess
import sys
import threading
from contextlib import contextmanager
from http.client import HTTPConnection

import pytest
from playground.contract_bridge import (
    BUNDLE_KIND,
    BUNDLE_VERSION,
    MAX_BUNDLE_BYTES,
    MAX_REGISTRY_BYTES,
    ContractBundleClient,
    load_bundle,
    validate_bundle,
)
from playground.discovery import ROOT, _honest_mode, discover
from playground.remote import NATIVE, RemoteAgentXMcpClient
from playground.server import register_registry_file, serve

from sobol_agentx.mcp.protocol import TOOL_DISCOVER, TOOL_REPORT_FEEDBACK, TOOL_SCENARIO_DETAIL
from sobol_agentx.schema import validate_document
from tests.test_l1_schemas import POSITIVE


def _contract(provenance="CONTRACT_SNAPSHOT"):
    contract = copy.deepcopy(POSITIVE["agentx-contract.v2"])
    contract["provenance"] = provenance
    return contract


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _bundle(provenance="CONTRACT_SNAPSHOT", contract=None):
    contract = contract or _contract(provenance)
    canonical = json.dumps(
        contract, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return {
        "bundle_version": BUNDLE_VERSION,
        "kind": BUNDLE_KIND,
        "provenance": provenance,
        "source_sha256": _sha(canonical),
        "source": {
            "contract_name": "contract.v2.yaml",
            "contract_sha256": _sha(canonical),
            "original_provenance": "LIVE",
        },
        "contract": contract,
    }


def _write_bundle(path, **kwargs):
    bundle = _bundle(**kwargs)
    path.write_text(json.dumps(bundle), encoding="utf-8")
    return bundle


@contextmanager
def running(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def request(server, path, body=None, status=200):
    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    headers = {"Content-Type": "application/json"}
    if body is not None:
        headers["X-AgentX-Token"] = server.session_token
    try:
        conn.request(
            "GET" if body is None else "POST",
            path,
            None if body is None else json.dumps(body),
            headers,
        )
        response = conn.getresponse()
        assert response.status == status
        return json.loads(response.read())
    finally:
        conn.close()


def test_contract_bridge_roundtrip_readonly(tmp_path):
    bundle_path = tmp_path / "bundle.json"
    _write_bundle(bundle_path, provenance="CONTROL_READ_ONLY")
    client = ContractBundleClient(load_bundle(bundle_path), product_id="matryoshka_core")
    names = [tool["name"] for tool in client.list_tools()]
    assert names == [TOOL_DISCOVER, TOOL_SCENARIO_DETAIL]
    assert client.backend_mode == "CONTROL_READ_ONLY"

    discovered = client.call_tool(TOOL_DISCOVER, {})
    assert discovered["isError"] is False
    catalog = discovered["structuredContent"]
    assert catalog["provenance"] == "CONTROL_READ_ONLY"
    assert catalog["feedback"]["enabled"] is False

    scenario_id = catalog["scenarios"][0]["id"]
    detail = client.call_tool(TOOL_SCENARIO_DETAIL, {"scenario_id": scenario_id})
    assert detail["structuredContent"]["id"] == scenario_id
    missing = client.call_tool(TOOL_SCENARIO_DETAIL, {"scenario_id": "missing"})
    assert missing["isError"] is True and missing["structuredContent"]["ok"] is False
    mutation = client.call_tool("agentx_apply", {"plan_handle": "x"})
    assert mutation["isError"] is True
    assert client.call_tool(TOOL_REPORT_FEEDBACK, {"summary": "hi"})["isError"] is True


def test_contract_bundle_rejects_live_and_invalid(tmp_path):
    with pytest.raises(ValueError):
        validate_bundle(_bundle("LIVE", _contract("LIVE")))
    with pytest.raises(ValueError):
        validate_bundle(_bundle("DEGRADED_UNKNOWN", _contract("DEGRADED_UNKNOWN")))
    with pytest.raises(ValueError):
        validate_bundle({"bundle_version": 1})

    bundle_path = tmp_path / "bundle.json"
    _write_bundle(bundle_path, provenance="CONTROL_READ_ONLY")
    raw = json.loads(bundle_path.read_text(encoding="utf-8"))
    raw["contract"]["provenance"] = "LIVE"
    bundle_path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError):
        load_bundle(bundle_path)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        load_bundle(bad)


def test_honest_provenance_mode_mapping():
    assert _honest_mode("LIVE") == NATIVE
    for provenance in ("CONTROL_READ_ONLY", "CONTRACT_SNAPSHOT", "DETERMINISTIC_SANDBOX"):
        assert _honest_mode(provenance) == provenance
    for provenance in ("DEGRADED_UNKNOWN", "PACKAGE_REHEARSAL", "RECORDED_REPLAY", None, "X"):
        assert _honest_mode(provenance) == "DEGRADED_UNKNOWN"


def test_registry_file_products_and_discover(tmp_path):
    bundles = tmp_path / "bundles"
    bundles.mkdir()
    paths = {}
    for product_id, provenance in (
        ("agentx_self", "DETERMINISTIC_SANDBOX"),
        ("matryoshka_core", "CONTROL_READ_ONLY"),
        ("advisor", "CONTRACT_SNAPSHOT"),
    ):
        path = bundles / f"{product_id}.json"
        _write_bundle(path, provenance=provenance)
        paths[product_id] = path
    feedback_log = tmp_path / "feedback.jsonl"
    registry = {
        "products": [
            {
                "type": "contract",
                "id": "agentx_self",
                "display_name": "AgentX Self",
                "bundle_path": "bundles/agentx_self.json",
                "provenance": "DETERMINISTIC_SANDBOX",
            },
            {
                "type": "contract",
                "id": "matryoshka_core",
                "display_name": "Matryoshka Core",
                "bundle_path": str(paths["matryoshka_core"]),
                "provenance": "CONTROL_READ_ONLY",
                "feedback_path": str(feedback_log),
            },
            {
                "type": "contract",
                "id": "advisor",
                "bundle_path": "bundles/advisor.json",
                "provenance": "CONTRACT_SNAPSHOT",
                "status_note": "draft/OFF",
            },
            {
                "type": "live",
                "id": "shadowpacer_live",
                "url": "http://127.0.0.1:9",
                "display_name": "Shadow Pacer (Live)",
            },
        ]
    }
    registry_path = tmp_path / "registry.json"
    registry_path.write_text(json.dumps(registry), encoding="utf-8")

    with running(serve(port=0, registry_file=str(registry_path))) as server:
        listed = {row["id"]: row for row in request(server, "/api/products")}
        assert listed["agentx_self"]["mode"] == "DETERMINISTIC_SANDBOX"
        assert listed["matryoshka_core"]["mode"] == "CONTROL_READ_ONLY"
        assert listed["advisor"]["mode"] == "CONTRACT_SNAPSHOT"
        assert listed["advisor"]["status_note"] == "draft/OFF"
        assert listed["shadowpacer_live"]["registration_mode"] == NATIVE
        assert listed["shadowpacer_live"]["mode"] == "DEGRADED_UNKNOWN"
        assert listed["shadowpacer_live"]["effective_mode"] == "DEGRADED_UNKNOWN"
        assert listed["shadowpacer_live"]["name"] == "Shadow Pacer (Live)"

        for product_id, provenance in (
            ("agentx_self", "DETERMINISTIC_SANDBOX"),
            ("matryoshka_core", "CONTROL_READ_ONLY"),
            ("advisor", "CONTRACT_SNAPSHOT"),
        ):
            payload = request(server, f"/api/products/{product_id}/discover")
            spec = payload["agentx"]
            assert spec["mode"] == provenance
            assert spec["view"] == "agentx"
            assert spec["scenarios"] and spec["tools"]
            assert {tool["name"] for tool in spec["tools"]} <= {
                TOOL_DISCOVER,
                TOOL_SCENARIO_DETAIL,
                TOOL_REPORT_FEEDBACK,
            }
            assert "agentx_apply" not in {tool["name"] for tool in spec["tools"]}
            validate_bundle(load_bundle(paths[product_id]))
            contract_projection = {
                key: spec[key]
                for key in (
                    "contract_version",
                    "product",
                    "provenance",
                    "value",
                    "scenarios",
                    "capabilities",
                    "constraints",
                    "verification",
                )
                if key in spec
            }
            assert contract_projection["product"] == "example-svc"
            assert contract_projection["provenance"] == provenance
            assert not validate_document(
                load_bundle(paths[product_id])["contract"], "agentx-contract.v2"
            ).errors
            if product_id == "matryoshka_core":
                assert spec["feedback"]["enabled"] is True
                assert spec["feedback"]["tool_name"] == TOOL_REPORT_FEEDBACK
            else:
                assert spec["feedback"] is None

        receipt = request(
            server,
            "/api/products/matryoshka_core/feedback",
            {"summary": "read-only snapshot", "category": "other", "severity": "low"},
        )
        assert receipt["receipt_id"]
        assert feedback_log.exists()

        unavailable = request(server, "/api/products/shadowpacer_live/discover", status=503)
        assert unavailable["mode"] == "DEGRADED_UNKNOWN"
        assert unavailable["code"] == "BACKEND_UNAVAILABLE"


def test_registry_file_fails_closed(tmp_path):
    missing = tmp_path / "missing.json"
    with pytest.raises(ValueError):
        register_registry_file({}, missing)
    malformed = tmp_path / "malformed.json"
    malformed.write_text("[] trailing", encoding="utf-8")
    with pytest.raises(ValueError):
        register_registry_file({}, malformed)
    bad_shape = tmp_path / "shape.json"
    bad_shape.write_text(json.dumps({"products": "no"}), encoding="utf-8")
    with pytest.raises(ValueError):
        register_registry_file({}, bad_shape)

    bundle_path = tmp_path / "bundle.json"
    _write_bundle(bundle_path, provenance="CONTROL_READ_ONLY")
    duplicate = tmp_path / "duplicate.json"
    duplicate.write_text(
        json.dumps(
            [
                {"type": "contract", "id": "x", "bundle_path": str(bundle_path)},
                {"type": "contract", "id": "x", "bundle_path": str(bundle_path)},
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        register_registry_file({}, duplicate)

    live_claim = tmp_path / "live.json"
    live_claim.write_text(
        json.dumps(
            [
                {
                    "type": "contract",
                    "id": "x",
                    "bundle_path": str(bundle_path),
                    "provenance": "LIVE",
                }
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        register_registry_file({}, live_claim)

    with pytest.raises(ValueError):
        serve(port=0, registry_file=str(live_claim))


def test_runtime_has_zero_yaml_imports():
    paths = [ROOT / "playground" / "contract_bridge.py", ROOT / "playground" / "server.py"]
    paths.extend((ROOT / "playground").glob("*.py"))
    paths.extend((ROOT / "src").rglob("*.py"))
    for path in set(paths):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert all(alias.name.split(".")[0] != "yaml" for alias in node.names), path
            if isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] != "yaml", path

    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        [
            str(ROOT / "src"),
            str(ROOT),
            env.get("PYTHONPATH", ""),
        ]
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; sys.modules['yaml'] = None; "
                "import playground.server, playground.contract_bridge; "
                "print('OK')"
            ),
        ],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert result.returncode == 0, result.stderr
    assert "OK" in result.stdout


def test_compile_contract_bundle_keeps_verification_honest(tmp_path):
    from tools.compile_contract_bundle import compile_bundle

    source = ROOT / "agentx" / "contract.v2.yaml"
    bundle = compile_bundle(source, capability_index_path=ROOT / "agentx" / "capability-index.json")
    assert bundle["provenance"] == "DETERMINISTIC_SANDBOX"
    assert bundle["contract"]["provenance"] == "DETERMINISTIC_SANDBOX"
    assert bundle["contract"]["verification"]["status"] == "NOT_RUN"
    assert bundle["contract"]["verification"]["evidence"] == []
    assert len(bundle["source_sha256"]) == 64
    assert str(ROOT) not in json.dumps(bundle)
    validate_bundle(bundle)
    with pytest.raises(ValueError):
        compile_bundle(source, provenance="LIVE")


def test_contract_spec_requires_matching_provenance(tmp_path):
    bundle_path = tmp_path / "bundle.json"
    _write_bundle(bundle_path, provenance="CONTROL_READ_ONLY")
    registry = {}
    with pytest.raises(ValueError):
        register_registry_file(
            registry,
            _write_registry(
                tmp_path,
                {
                    "type": "contract",
                    "id": "x",
                    "bundle_path": str(bundle_path),
                    "provenance": "CONTRACT_SNAPSHOT",
                },
            ),
        )
    with pytest.raises(ValueError):
        register_registry_file(
            registry,
            _write_registry(
                tmp_path,
                [{"type": "contract", "id": "x", "bundle_path": "missing.json"}],
            ),
        )


def _write_registry(tmp_path, entries):
    path = tmp_path / f"registry-{len(list(tmp_path.glob('registry-*')))}.json"
    if isinstance(entries, dict) and not {"products", "entries"} & entries.keys():
        entries = {"products": [entries]}
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


def test_contract_product_factory_returns_readonly_client(tmp_path):
    bundle_path = tmp_path / "bundle.json"
    _write_bundle(bundle_path, provenance="CONTRACT_SNAPSHOT")
    registry = {}
    register_registry_file(
        registry,
        _write_registry(
            tmp_path,
            {
                "type": "contract",
                "id": "snapshot",
                "bundle_path": str(bundle_path),
                "display_name": "Snapshot Product",
            },
        ),
    )
    client = registry["snapshot"]()
    assert isinstance(client, ContractBundleClient)
    assert client.provenance == "CONTRACT_SNAPSHOT"
    assert registry["snapshot"].display_name == "Snapshot Product"
    spec = discover(client)
    assert spec["mode"] == "CONTRACT_SNAPSHOT"
    assert spec["provenance"] == "CONTRACT_SNAPSHOT"
    assert spec["origin"] == "registry_contract_bundle"
    assert all(
        tool["name"] in {TOOL_DISCOVER, TOOL_SCENARIO_DETAIL} for tool in spec["tools"]
    )


class _FakeNativeClient(RemoteAgentXMcpClient):
    def __init__(self, provenance):
        self._contract = _contract(provenance)
        self.display_name = None

    def contract(self):
        return copy.deepcopy(self._contract)

    def list_tools(self, **kwargs):
        return [
            {"name": TOOL_DISCOVER, "inputSchema": {}},
            {"name": TOOL_SCENARIO_DETAIL, "inputSchema": {}},
            {"name": "query_catalog", "inputSchema": {}},
        ]

    def call_tool(self, name, arguments=None, **kwargs):
        return {"structuredContent": {"ok": True}, "content": []}


@pytest.mark.parametrize(
    "provenance, expected",
    [
        ("DEGRADED_UNKNOWN", "DEGRADED_UNKNOWN"),
        ("UNPRICED", "DEGRADED_UNKNOWN"),
        ("CONTRACT_SNAPSHOT", "CONTRACT_SNAPSHOT"),
        ("CONTROL_READ_ONLY", "CONTROL_READ_ONLY"),
        ("DETERMINISTIC_SANDBOX", "DETERMINISTIC_SANDBOX"),
        (None, "DEGRADED_UNKNOWN"),
    ],
)
def test_baseline_and_agentx_modes_never_fake_live(provenance, expected):
    client = _FakeNativeClient(provenance)
    for view in ("agentx", "baseline"):
        spec = discover(client, view)
        assert spec["mode"] == expected
        assert spec["mode"] != NATIVE


@pytest.mark.parametrize(
    "entry",
    [
        {"bundle_path": "../escape.json"},
        {"bundle_path": "C:/Windows/win.ini"},
        {"bundle_path": "/etc/passwd"},
    ],
)
def test_registry_rejects_escaping_paths(tmp_path, entry):
    registry_dir = tmp_path / "reg"
    registry_dir.mkdir()
    (tmp_path / "escape.json").write_text("{}", encoding="utf-8")
    registry = _write_registry(
        registry_dir, {"type": "contract", "id": "x", **entry}
    )
    with pytest.raises(ValueError):
        register_registry_file({}, registry)


def test_registry_rejects_absolute_path_outside_registry_dir(tmp_path):
    registry_dir = tmp_path / "reg"
    registry_dir.mkdir()
    outside = tmp_path / "outside.json"
    _write_bundle(outside, provenance="CONTRACT_SNAPSHOT")
    registry = _write_registry(
        registry_dir,
        {"type": "contract", "id": "x", "bundle_path": str(outside)},
    )
    with pytest.raises(ValueError):
        register_registry_file({}, registry)


def test_registry_rejects_link_ancestor(tmp_path):
    registry_dir = tmp_path / "reg"
    registry_dir.mkdir()
    real = tmp_path / "real"
    real.mkdir()
    _write_bundle(real / "bundle.json", provenance="CONTRACT_SNAPSHOT")
    link = registry_dir / "linked"
    if os.name == "nt":
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(real)],
            capture_output=True,
            check=False,
        )
        if result.returncode != 0:
            pytest.skip("Unable to create a directory junction")
    else:
        link.symlink_to(real, target_is_directory=True)
    registry = _write_registry(
        registry_dir,
        {
            "type": "contract",
            "id": "x",
            "bundle_path": "linked/bundle.json",
        },
    )
    with pytest.raises(ValueError):
        register_registry_file({}, registry)
    with pytest.raises(ValueError):
        load_bundle(link / "bundle.json")


def test_bounded_reads_reject_oversized_inputs(tmp_path):
    bundle_path = tmp_path / "huge-bundle.json"
    _write_bundle(bundle_path, provenance="CONTRACT_SNAPSHOT")
    with bundle_path.open("ab") as handle:
        handle.write(b" " * (MAX_BUNDLE_BYTES + 1))
    with pytest.raises(ValueError):
        load_bundle(bundle_path)

    registry_path = tmp_path / "huge-registry.json"
    registry_path.write_text(
        json.dumps({"products": []}) + " " * MAX_REGISTRY_BYTES, encoding="utf-8"
    )
    with pytest.raises(ValueError):
        register_registry_file({}, registry_path)


def test_bundle_rejects_contract_digest_tampering(tmp_path):
    zeroed = _bundle(provenance="CONTRACT_SNAPSHOT")
    zeroed["source"]["contract_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        validate_bundle(zeroed)

    tampered = _bundle(provenance="CONTRACT_SNAPSHOT")
    tampered["contract"]["value"]["outcome"] = "tampered outcome"
    with pytest.raises(ValueError):
        validate_bundle(tampered)


def test_origin_discriminator_distinguishes_registry_and_builtin(tmp_path):
    bundle_path = tmp_path / "bundle.json"
    _write_bundle(bundle_path, provenance="DETERMINISTIC_SANDBOX")
    registry_path = _write_registry(
        tmp_path,
        [
            {
                "type": "contract",
                "id": "compiled_sandbox",
                "bundle_path": "bundle.json",
                "provenance": "DETERMINISTIC_SANDBOX",
            },
            {
                "type": "live",
                "id": "registry_live",
                "url": "http://127.0.0.1:9",
            },
        ],
    )
    with running(
        serve(
            port=0,
            live_products=[
                {
                    "id": "cli_live",
                    "url": "http://127.0.0.1:9",
                }
            ],
            registry_file=str(registry_path),
        )
    ) as server:
        listed = {row["id"]: row for row in request(server, "/api/products")}
        assert listed["matryoshka"]["origin"] == "builtin_sandbox"
        assert listed["compiled_sandbox"]["origin"] == "registry_contract_bundle"
        assert listed["compiled_sandbox"]["mode"] == "DETERMINISTIC_SANDBOX"
        assert listed["registry_live"]["origin"] == "registry_live"
        assert listed["cli_live"]["origin"] == "builtin_live"

        builtin = request(server, "/api/products/matryoshka/discover")
        assert builtin["agentx"]["origin"] == "builtin_sandbox"
        assert builtin["baseline"]["origin"] == "builtin_sandbox"
        compiled = request(server, "/api/products/compiled_sandbox/discover")
        assert compiled["agentx"]["origin"] == "registry_contract_bundle"
        assert compiled["baseline"]["origin"] == "registry_contract_bundle"


def test_registry_file_registration_is_atomic(tmp_path):
    good = tmp_path / "good.json"
    _write_bundle(good, provenance="CONTRACT_SNAPSHOT")
    existing = object()
    registry = {"keep": existing}
    path = _write_registry(
        tmp_path,
        [
            {
                "type": "contract",
                "id": "first",
                "bundle_path": "good.json",
            },
            {
                "type": "contract",
                "id": "second",
                "bundle_path": "missing.json",
            },
        ],
    )
    with pytest.raises(ValueError):
        register_registry_file(registry, path)
    assert registry == {"keep": existing}


def test_compile_bundle_refuses_silent_degraded_rewrite(tmp_path):
    from tools.compile_contract_bundle import compile_bundle

    source_text = (ROOT / "agentx" / "contract.v2.yaml").read_text(encoding="utf-8")
    for provenance in (
        "DEGRADED_UNKNOWN",
        "PACKAGE_REHEARSAL",
        "RECORDED_REPLAY",
    ):
        source = tmp_path / f"{provenance}.yaml"
        source.write_text(
            source_text.replace(
                "provenance: DETERMINISTIC_SANDBOX",
                f"provenance: {provenance}",
            ),
            encoding="utf-8",
        )
        with pytest.raises(ValueError):
            compile_bundle(source)
        explicit = compile_bundle(source, provenance="CONTRACT_SNAPSHOT")
        assert explicit["provenance"] == "CONTRACT_SNAPSHOT"


def test_compile_bundle_yaml_error_does_not_leak_source(tmp_path):
    from tools.compile_contract_bundle import compile_bundle

    canary = "CANARY_YAML_SECRET_999"
    source = tmp_path / "broken.yaml"
    source.write_text(
        f"product: demo\nvalue: [unterminated {canary}\n", encoding="utf-8"
    )
    with pytest.raises(ValueError) as caught:
        compile_bundle(source)
    assert canary not in str(caught.value)


def test_compile_bundle_yaml_constructor_error_sanitized_cli(tmp_path):
    canary = "SECRETTEST123"
    source = tmp_path / "bad_scalar.yaml"
    source.write_text(f"field: !!int {canary}\n", encoding="utf-8")
    output = tmp_path / "bundle.json"
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools" / "compile_contract_bundle.py"),
            str(source),
            "--output",
            str(output),
        ],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert result.returncode != 0
    assert canary not in result.stderr
    assert canary not in result.stdout
    assert "invalid YAML document: scalar construction error" in result.stderr


def test_compile_bundle_publish_is_atomic(tmp_path, monkeypatch):
    import tools.compile_contract_bundle as compiler

    output = tmp_path / "bundle.json"
    output.write_text('{"previous": "valid"}\n', encoding="utf-8")

    def fail_replace(*args, **kwargs):
        raise OSError("replace failed")

    monkeypatch.setattr(compiler.os, "replace", fail_replace)
    with pytest.raises(OSError):
        compiler.main(
            [
                str(ROOT / "agentx" / "contract.v2.yaml"),
                "--capability-index",
                str(ROOT / "agentx" / "capability-index.json"),
                "--output",
                str(output),
            ]
        )
    assert output.read_text(encoding="utf-8") == '{"previous": "valid"}\n'
    assert not list(tmp_path.glob("*.tmp"))
    assert not list(tmp_path.glob(".*.tmp"))


@pytest.mark.parametrize("view", ["baseline", "agentx"])
def test_bundle_summary_in_both_views(view):
    contract = _contract()
    client = ContractBundleClient(_bundle(contract=contract))
    assert discover(client, view)["summary"] == contract["value"]["outcome"]
    contract["value"]["outcome"] = "\u0410"
    client = ContractBundleClient(_bundle(contract=contract), display_name="Health")
    assert discover(client, view)["summary"].startswith("Health contract snapshot with ")


def test_compile_require_english_rejects_decoded_cyrillic(tmp_path, capsys):
    from tools.compile_contract_bundle import main

    contract = _contract()
    contract["value"]["outcome"] = "\u0410"
    source = tmp_path / "contract.yaml"
    source.write_text(json.dumps(contract), encoding="utf-8")
    output = tmp_path / "bundle.json"
    args = [str(source), "-o", str(output)]
    assert main([*args, "--require-english"]) == 1
    assert "Cyrillic" in capsys.readouterr().err
    assert not output.exists()
    assert main(args) == 0


def test_bundle_summary_trims_on_word_boundary():
    contract = _contract()
    long_text = " ".join(f"word{i}" for i in range(60))
    contract["value"]["outcome"] = long_text
    summary = ContractBundleClient(_bundle(contract=contract)).summary
    assert len(summary) <= 160
    assert summary.endswith("...")
    stem = summary[:-3]
    assert long_text.startswith(stem)
    assert long_text[len(stem)] == " "


def test_bundle_summary_keeps_short_text_intact():
    contract = _contract()
    contract["value"]["outcome"] = "short summary"
    assert ContractBundleClient(_bundle(contract=contract)).summary == "short summary"
