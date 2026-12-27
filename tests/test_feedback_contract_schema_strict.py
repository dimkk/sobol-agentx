"""Strict feedback-contract schema tests: fail closed on non-canonical feedback metadata."""

from __future__ import annotations

from copy import deepcopy

from jsonschema import Draft202012Validator

from sobol_agentx import load_bundled_schema, validate_document
from tests.test_l1_schemas import POSITIVE

SCHEMA_NAME = "agentx-contract.v2"
CANONICAL_CATEGORIES = [
    "bug",
    "unclear_contract",
    "missing_capability",
    "inefficient_scenario",
    "wrong_boundary",
    "other",
    "runtime_drift",
    "stale_runtime",
    "acceptance_failure",
    "degraded_capability",
    "bypass_detected",
]


def _canonical_contract():
    contract = deepcopy(POSITIVE[SCHEMA_NAME])
    contract["feedback"] = {
        **contract["feedback"],
        "categories": list(CANONICAL_CATEGORIES),
    }
    return contract


def _assert_rejected(contract):
    schema = load_bundled_schema(SCHEMA_NAME)
    errors = list(Draft202012Validator(schema).iter_errors(contract))
    assert errors, "contract unexpectedly passed Draft202012Validator"
    assert validate_document(contract, SCHEMA_NAME).errors
    return errors


def test_rejects_non_canonical_feedback_tool_name_when_enabled():
    contract = _canonical_contract()
    contract["feedback"]["tool_name"] = "vendor_submit_feedback"
    contract["feedback"]["action"] = "vendor_submit_feedback"
    errors = _assert_rejected(contract)
    assert any("agentx_report_feedback" in error.message for error in errors)


def test_rejects_non_canonical_feedback_tool_name_without_action_when_enabled():
    contract = _canonical_contract()
    contract["feedback"]["tool_name"] = "vendor_submit_feedback"
    del contract["feedback"]["action"]
    errors = _assert_rejected(contract)
    assert any("agentx_report_feedback" in error.message for error in errors)


def test_rejects_non_canonical_feedback_action_only_when_enabled():
    contract = _canonical_contract()
    contract["feedback"]["action"] = "vendor_submit_feedback"
    errors = _assert_rejected(contract)
    assert any("agentx_report_feedback" in error.message for error in errors)


def test_accepts_disabled_feedback_with_legacy_names_and_empty_categories():
    contract = _canonical_contract()
    contract["feedback"] = {
        "enabled": False,
        "tool_name": "vendor_submit_feedback",
        "action": "vendor_submit_feedback",
        "auto_report_on_run": False,
        "categories": [],
    }
    Draft202012Validator(load_bundled_schema(SCHEMA_NAME)).validate(contract)
    assert not validate_document(contract, SCHEMA_NAME).errors

    contract["feedback"].pop("action")
    contract["feedback"]["tool_name"] = "legacy_submit_feedback"
    Draft202012Validator(load_bundled_schema(SCHEMA_NAME)).validate(contract)
    assert not validate_document(contract, SCHEMA_NAME).errors


def test_rejects_uppercase_or_non_standard_feedback_categories():
    contract = _canonical_contract()
    contract["feedback"]["categories"] = ["BUG", "WRONG_DATA", "MISSING_MECHANIC"]
    errors = _assert_rejected(contract)
    assert any("categories" in "/".join(map(str, error.absolute_path)) for error in errors)


def test_rejects_missing_or_non_bool_auto_report_on_run_when_enabled():
    missing = _canonical_contract()
    del missing["feedback"]["auto_report_on_run"]
    _assert_rejected(missing)

    wrong_type = _canonical_contract()
    wrong_type["feedback"]["auto_report_on_run"] = "false"
    errors = _assert_rejected(wrong_type)
    assert any("boolean" in error.message for error in errors)


def test_rejects_empty_categories_and_action_mismatch():
    empty = _canonical_contract()
    empty["feedback"]["categories"] = []
    _assert_rejected(empty)

    mismatch = _canonical_contract()
    mismatch["feedback"]["action"] = "vendor_submit_feedback"
    _assert_rejected(mismatch)


def test_accepts_canonical_enabled_feedback_contract():
    contract = _canonical_contract()
    assert contract["feedback"] == {
        "enabled": True,
        "tool_name": "agentx_report_feedback",
        "action": "agentx_report_feedback",
        "auto_report_on_run": False,
        "categories": CANONICAL_CATEGORIES,
    }
    Draft202012Validator(load_bundled_schema(SCHEMA_NAME)).validate(contract)
    assert not validate_document(contract, SCHEMA_NAME).errors
