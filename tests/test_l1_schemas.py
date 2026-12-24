"""Level 1 offline deterministic suite (L1-1..L1-10) and schema compatibility."""

from __future__ import annotations

import json
import re
from pathlib import Path

from jsonschema import Draft202012Validator

from sobol_agentx import (
    ErrorEnvelope,
    ErrorItem,
    MetricsCollector,
    PatchOp,
    Scenario,
    TelemetryEvent,
    Tokens,
    load_bundled_schema,
    validate_document,
)
from tests.scan_helpers import (
    check_hygiene,
    iter_tracked_files,
    relative_files,
    scan_public_safe,
)

REPO_ROOT = Path(__file__).resolve().parents[1]

SCHEMA_DIR = REPO_ROOT / "schemas"
SCHEMA_FILES = sorted(SCHEMA_DIR.glob("*.schema.json"))

POSITIVE: dict[str, dict] = {
    "agentx-contract.v2": {
        "contract_version": 2,
        "product": "example-svc",
        "provenance": "LIVE",
        "value": {
            "audience": "Operators",
            "outcome": "Inspect service health.",
            "why": "Keep runtime behavior honest.",
            "not_for": "Replacing human approval.",
        },
        "scenarios": [
            {
                "id": "check_health",
                "title": "Check health",
                "kind": "technical_operation",
                "status": "supported",
                "callable_tools": ["query_catalog"],
            }
        ],
        "capabilities": [
            {
                "name": "query_catalog",
                "intent": "Read catalog entries with explicit coverage.",
                "mutability": "read_only",
                "read_only": True,
                "kind": "query",
            }
        ],
        "constraints": {"policies": {"auth": "default_deny"}},
        "verification": {
            "method": "Schema and round-trip conformance check",
            "criteria": ["Matches canonical AgentX v2 schema"],
            "status": "NOT_RUN",
            "evidence": [],
        },
        "feedback": {
            "enabled": True,
            "tool_name": "agentx_report_feedback",
            "action": "agentx_report_feedback",
            "auto_report_on_run": False,
        },
    },
    "error-envelope": {
        "version": 1,
        "code": "E_VALIDATION_FAILED",
        "message": "Request contains invalid fields.",
        "retryable": False,
        "errors": [
            {
                "code": "E_FIELD_TYPE",
                "field_path": "/filter/limit",
                "message": "Expected integer.",
                "retryable": False,
                "suggested_patch": [{"op": "replace", "path": "/filter/limit", "value": 50}],
            }
        ],
        "truncated": False,
        "total": 1,
    },
    "capability-index": {
        "version": 1,
        "product": "example-svc",
        "surface": "cli",
        "capabilities": [
            {
                "name": "query_catalog",
                "intent": "Read catalog entries with explicit coverage.",
                "mutability": "read_only",
                "kind": "query",
                "input_schema_ref": "urn:agentx:schema:query-catalog:1",
            }
        ],
        "truncated": False,
        "total": 1,
    },
    "tool-metadata": {
        "metadata_version": 1,
        "name": "query_catalog",
        "intent": "Read catalog entries.",
        "mutability": "read_only",
        "idempotency": "idempotent",
        "risk_class": "low",
        "preconditions": [],
        "side_effects": ["none"],
        "requires_confirmation": False,
    },
    "lifecycle-result": {
        "version": 1,
        "phase": "validate",
        "status": "ok",
        "evaluation": "evaluated",
        "budget": {
            "max_steps": 8,
            "max_retries": 1,
            "wall_time_s": 30.0,
            "steps_used": 1,
            "retries_used": 0,
            "elapsed_s": 0.2,
            "exhausted": "none",
        },
    },
    "telemetry-event": {
        "event_version": 1,
        "run_id": "run_2026_0001",
        "run_status": "NOT_RUN",
        "quality_verdict": "NOT_EVALUATED",
        "grade": "MID",
        "reasoning_effort_requested": "medium",
        "effort_supported": False,
        "effort_actual": "not_supported",
        "tokens": {"input": 0, "output": 0, "cached": 0, "reasoning": 0},
        "task_cost_usd": 0,
        "iar": None,
        "false_success": None,
    },
    "elicitation-request": {
        "version": 1,
        "elicitation_id": "elicit_0001",
        "phase": "validate",
        "reason_code": "MISSING_MATERIAL_INPUT",
        "prompt": "Provide the missing material input.",
        "questions": [
            {"id": "target", "prompt": "Which target should be used?", "kind": "text", "required": True}
        ],
        "secrets_requested": False,
    },
}

NEGATIVE: dict[str, dict] = {
    "agentx-contract.v2": {**POSITIVE["agentx-contract.v2"], "value": {"audience": ["list"]}},
    "error-envelope": {**POSITIVE["error-envelope"], "extra": True},
    "capability-index": {**POSITIVE["capability-index"], "capabilities": []},
    "tool-metadata": {**POSITIVE["tool-metadata"], "side_effects": ["remote_write"]},
    "lifecycle-result": {
        **POSITIVE["lifecycle-result"],
        "status": "not_run",
        "evaluation": "evaluated",
    },
    "telemetry-event": {
        **POSITIVE["telemetry-event"],
        "run_status": "NOT_RUN",
        "quality_verdict": "PASS",
        "iar": 100,
        "false_success": False,
    },
    "elicitation-request": {
        **POSITIVE["elicitation-request"],
        "questions": [
            {"id": "target", "prompt": "Target?", "kind": "select", "required": True}
        ],
    },
}

EXTRA_NEGATIVE: dict[str, list[dict]] = {
    "agentx-contract.v2": [
        {
            **POSITIVE["agentx-contract.v2"],
            "capabilities": [
                {
                    **POSITIVE["agentx-contract.v2"]["capabilities"][0],
                    "mutability": "mutating",
                    "read_only": True,
                }
            ],
        },
        {
            **POSITIVE["agentx-contract.v2"],
            "verification": {
                **POSITIVE["agentx-contract.v2"]["verification"],
                "status": "PASSED",
                "evidence": [],
            },
        },
    ],
    "error-envelope": [
        {
            **POSITIVE["error-envelope"],
            "errors": [
                {**POSITIVE["error-envelope"]["errors"][0], "message": "x" * 161}
            ],
        },
        {**POSITIVE["error-envelope"], "truncated": True, "total": 21},
        {**POSITIVE["error-envelope"], "total": 21, "truncated": False},
    ],
    "capability-index": [
        {**POSITIVE["capability-index"], "product": "Bad Product"},
        {**POSITIVE["capability-index"], "truncated": True, "total": 1},
    ],
    "tool-metadata": [
        {
            **POSITIVE["tool-metadata"],
            "mutability": "mutating",
            "side_effects": ["destructive"],
            "risk_class": "low",
        },
        {**POSITIVE["tool-metadata"], "unknown_field": 1},
    ],
    "lifecycle-result": [
        {
            **POSITIVE["lifecycle-result"],
            "status": "aborted_budget",
            "error": {
                "version": 1,
                "code": "E_BUDGET_STEPS",
                "message": "Budget exhausted.",
                "retryable": False,
                "errors": [],
                "truncated": False,
                "total": 0,
            },
        },
        {
            **POSITIVE["lifecycle-result"],
            "phase": "verify",
            "status": "ok",
            "verify_report": {
                "passed": True,
                "not_run": 1,
                "checks": [{"id": "schema_valid", "status": "pass"}],
            },
        },
    ],
    "telemetry-event": [
        {
            **POSITIVE["telemetry-event"],
            "effort_supported": True,
            "effort_actual": "not_supported",
        },
        {
            **POSITIVE["telemetry-event"],
            "run_status": "RUN",
            "quality_verdict": "NOT_EVALUATED",
            "iar": 0,
            "false_success": False,
        },
    ],
    "elicitation-request": [
        {**POSITIVE["elicitation-request"], "secrets_requested": True},
        {
            **POSITIVE["elicitation-request"],
            "questions": [
                {
                    "id": "target",
                    "prompt": "Target?",
                    "kind": "confirm",
                    "required": True,
                    "options": ["a", "b"],
                }
            ],
        },
    ],
}


def walk_schema_nodes(node: object):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk_schema_nodes(value)
    elif isinstance(node, list):
        for value in node:
            yield from walk_schema_nodes(value)


def test_l1_1_meta_schema_valid() -> None:
    """L1-1: all seven canonical schemas pass Draft202012Validator.check_schema."""
    assert len(SCHEMA_FILES) == 7
    for schema_path in SCHEMA_FILES:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        assert schema.get("$schema") == "https://json-schema.org/draft/2020-12/schema"
        Draft202012Validator.check_schema(schema)


def test_l1_2_objects_closed() -> None:
    """L1-2: every object node in the six schemas has additionalProperties: false."""
    for schema_path in SCHEMA_FILES:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        for node in walk_schema_nodes(schema):
            if node.get("type") == "object" and "properties" in node:
                assert node.get("additionalProperties") is False, schema_path.name


def test_l1_3_positive_fixtures() -> None:
    """L1-3: one positive fixture per schema is accepted."""
    for schema_path in SCHEMA_FILES:
        name = schema_path.name.removesuffix(".schema.json")
        schema = load_bundled_schema(name)
        validator = Draft202012Validator(schema)
        errors = sorted(validator.iter_errors(POSITIVE[name]), key=lambda err: list(err.path))
        assert not errors, f"{name}: {[error.message for error in errors]}"
        envelope = validate_document(POSITIVE[name], name)
        assert not envelope.errors, f"{name}: {[item.to_dict() for item in envelope.errors]}"


def test_l1_4_negative_fixtures_and_invariants() -> None:
    """L1-4: negative fixtures and fail-closed invariants are rejected."""
    for schema_path in SCHEMA_FILES:
        name = schema_path.name.removesuffix(".schema.json")
        validator = Draft202012Validator(load_bundled_schema(name))
        assert list(validator.iter_errors(NEGATIVE[name])), name
        for index, fixture in enumerate(EXTRA_NEGATIVE[name]):
            assert list(validator.iter_errors(fixture)), f"{name} extra negative #{index}"
    # Direct library-level fail-closed normalization checks.
    not_run = TelemetryEvent.not_run("run_2026_0001", scenario_id="S1")
    assert not_run.quality_verdict == "NOT_EVALUATED"
    assert not_run.iar is None and not_run.false_success is None
    assert not validate_document(not_run.to_dict(), "telemetry-event").errors
    try:
        TelemetryEvent(
            run_id="run_2026_0001",
            run_status="NOT_RUN",
            quality_verdict="PASS",
            iar=100,
            false_success=False,
        )
    except ValueError:
        pass
    else:  # pragma: no cover
        raise AssertionError("NOT_RUN -> PASS must be rejected")


def test_l1_5_docs_json_blocks() -> None:
    """L1-5: every ```json block in README and docs parses with json.loads."""
    documents = [REPO_ROOT / "README.md", *sorted((REPO_ROOT / "docs").glob("*.md"))]
    blocks = 0
    for path in documents:
        text = path.read_text(encoding="utf-8")
        for block in re.findall(r"```json\s*\n(.*?)```", text, flags=re.S):
            json.loads(block)
            blocks += 1
    assert blocks > 0


def test_l1_6_file_hygiene() -> None:
    """L1-6: all tracked files are UTF-8 without BOM, LF-only, no trailing whitespace."""
    issues = check_hygiene()
    assert not issues, issues[:20]
    assert len(iter_tracked_files()) >= 40


def test_l1_7_repository_structure_and_links() -> None:
    """L1-7: required files exist and relative markdown links resolve."""
    required = {
        "LICENSE",
        ".gitignore",
        "README.md",
        "pyproject.toml",
        "docs/DESIGN.md",
        "docs/INTEGRATION-PATHS.md",
        "docs/MINIMAL-BENCHMARK.md",
        "docs/OPTIONAL-PACKAGE-SPEC.md",
        "docs/STANDARDS.md",
        "schemas/agentx-contract.v2.schema.json",
        "schemas/capability-index.schema.json",
        "schemas/elicitation-request.schema.json",
        "schemas/error-envelope.schema.json",
        "schemas/lifecycle-result.schema.json",
        "schemas/telemetry-event.schema.json",
        "schemas/tool-metadata.schema.json",
        "src/sobol_agentx/__init__.py",
        "src/sobol_agentx/py.typed",
        "src/sobol_agentx/app.py",
        "src/sobol_agentx/canon.py",
        "src/sobol_agentx/redact.py",
        "src/sobol_agentx/errors.py",
        "src/sobol_agentx/schema.py",
        "src/sobol_agentx/scenarios.py",
        "src/sobol_agentx/capabilities.py",
        "src/sobol_agentx/lifecycle.py",
        "src/sobol_agentx/graphql.py",
        "src/sobol_agentx/feedback.py",
        "src/sobol_agentx/metrics.py",
        "src/sobol_agentx/mcp/__init__.py",
        "src/sobol_agentx/mcp/protocol.py",
        "src/sobol_agentx/mcp/server.py",
        "src/sobol_agentx/mcp/client.py",
        "examples/demo_game_advisor/__init__.py",
        "examples/demo_game_advisor/domain.py",
        "examples/demo_game_advisor/schema.py",
        "examples/demo_game_advisor/server.py",
        "examples/demo_editorial_assistant/__init__.py",
        "examples/demo_editorial_assistant/domain.py",
        "examples/demo_editorial_assistant/server.py",
    }
    present = set(relative_files())
    missing = required - present
    assert not missing, missing
    link_checked = 0
    link_missing: list[tuple[str, str]] = []
    for path in iter_tracked_files():
        if path.suffix != ".md":
            continue
        rel = path.relative_to(REPO_ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        for target in re.findall(r"\[[^\]]*\]\(([^)]+)\)", text):
            if target.startswith(("http://", "https://", "#", "mailto:")):
                continue
            target_path = (path.parent / target.split("#")[0]).resolve()
            link_checked += 1
            if not target_path.exists():
                link_missing.append((rel, target))
    assert not link_missing, link_missing
    assert link_checked > 0


def test_l1_8_public_sanitization() -> None:
    """L1-8: zero public-safety denylist matches across all tracked files."""
    hits = scan_public_safe()
    assert not hits, hits[:20]


def test_l1_9_no_secrets_or_personal_paths() -> None:
    """L1-9: zero secrets/credentials and zero personal paths in tracked files."""
    hits = [
        hit
        for hit in scan_public_safe()
        if hit[0] in {"secret", "personal_path", "internal_url"}
    ]
    assert not hits, hits[:20]


def test_l1_10_zero_cost_and_no_network() -> None:
    """L1-10: offline suite total cost is $0 and src has no network imports."""
    import ast

    network_modules = {
        "socket",
        "http",
        "urllib",
        "requests",
        "httpx",
        "aiohttp",
        "ftplib",
        "smtplib",
        "telnetlib",
        "xmlrpc",
        "websockets",
    }
    found: list[tuple[str, str]] = []
    for path in (REPO_ROOT / "src" / "sobol_agentx").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in network_modules:
                        found.append((path.name, alias.name))
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module.split(".")[0] in network_modules:
                    found.append((path.name, node.module))
    assert not found, found
    assert MetricsCollector().total_cost_usd == 0.0


def test_schema_roundtrip_library_documents() -> None:
    """AC-2: library documents serialize 1:1 under the six canonical schemas."""
    from sobol_agentx.capabilities import Capability, CapabilityRegistry
    from sobol_agentx.lifecycle import BudgetGuard, PlanHandle
    from sobol_agentx.lifecycle import LifecycleResult as LR

    envelope = ErrorEnvelope.from_items(
        "E_VALIDATION_FAILED",
        "Request contains invalid fields.",
        [
            ErrorItem(
                code="E_FIELD_TYPE",
                field_path="/filter/limit",
                message="Expected integer.",
                retryable=False,
                suggested_patch=[PatchOp(op="replace", path="/filter/limit", value=50)],
            )
        ],
    )
    assert not validate_document(envelope.to_dict(), "error-envelope").errors
    assert ErrorEnvelope.from_dict(json.loads(json.dumps(envelope.to_dict()))).to_dict() == envelope.to_dict()

    registry = CapabilityRegistry()
    registry.register(
        Capability(
            name="query_catalog",
            intent="Read catalog entries with explicit coverage.",
            handler=lambda **kwargs: {},
            kind="query",
            input_schema_ref="urn:agentx:schema:query-catalog:1",
        )
    )
    index = registry.build_capability_index(product="example-svc", surface="cli")
    assert not validate_document(index, "capability-index").errors
    metadata = registry.tool_metadata("query_catalog")
    assert not validate_document(metadata, "tool-metadata").errors

    guard = BudgetGuard(max_steps=8, max_retries=1, wall_time_s=30.0)
    guard.consume_step()
    handle = PlanHandle(
        plan_id="plan_example_0001",
        document_sha256="a" * 64,
        expected_revision=1,
        idempotency_key="idem_example_0001",
    )
    result = LR.build(phase="plan", status="ok", budget=guard, plan_handle=handle)
    assert not validate_document(result.to_dict(), "lifecycle-result").errors

    event = TelemetryEvent.not_run("run_2026_0001", grade="MID", scenario_id="S1")
    assert event.tokens == Tokens()
    assert not validate_document(event.to_dict(), "telemetry-event").errors
    assert not validate_document(POSITIVE["elicitation-request"], "elicitation-request").errors


def test_scenario_model_constructs() -> None:
    scenario = Scenario(id="demo_scenario", title="Demo", human_value="Value.")
    assert scenario.to_summary("supported", None)["status"] == "supported"


def test_required_test_files_exist() -> None:
    required_tests = {
        "tests/test_l1_schemas.py",
        "tests/test_packaging.py",
        "tests/test_core_contracts.py",
        "tests/test_graphql_adapter.py",
        "tests/test_e2e_game_advisor.py",
        "tests/test_e2e_editorial_assistant.py",
        "tests/test_coupling_and_hygiene.py",
    }
    assert not (required_tests - set(relative_files()))
