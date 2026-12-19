"""Optional cross-package tests. No host runtime or model calls."""

import runpy
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from examples.adapters import matryoshka_immunity as adapter

pytest.importorskip("matryoshka")
guards = import_module("matryoshka.immunity.guards")
models = import_module("matryoshka.immunity.models")
rules = import_module("matryoshka.immunity.rules")
registry = import_module("matryoshka.immunity.registry").ImmunityRegistry()

# Load the offline branch in isolation, without changing the active adapter.
with patch("importlib.util.find_spec", return_value=None):
    snapshot = SimpleNamespace(**runpy.run_path(adapter.__file__))

PROVEN = dict(
    qualified=True,
    admitted=True,
    independent_reviews=True,
    signed_owner_authority=True,
    exact_revision=True,
    candidate_available=True,
    primary_artifact_present=True,
    authz_valid=True,
    stand_only=False,
)


@pytest.mark.parametrize("module", [adapter, snapshot], ids=["installed", "snapshot"])
def test_rules_and_entire_matrix(module):
    assert module.ROLES == models.ROLES
    assert module.MODES == models.MODES
    assert module.DEFAULT_PROTECTED == {mid[:3] for mid in models.DEFAULT_PROTECTED}
    assert module.L_MECHANISMS == {mid[:3] for mid in models.L_MECHANISMS}
    assert module.GUARDS == tuple(models.REQUIRED_LIVE_SEAT_GUARDS)
    assert module.PRE_ACTION_RECEIPT_SCHEMA == guards.PRE_ACTION_RECEIPT_SCHEMA
    assert module.GATED_SIDE_EFFECT_ACTIONS == guards.GATED_SIDE_EFFECT_ACTIONS
    assert tuple(module.RULES) == rules.RULE_IDS
    for key, verdict in rules.RULES:
        assert module.RULES[key][1:] == (verdict, rules.RULE_MECHANISMS[key][:3])
    catalog = module.catalog()
    assert tuple(m["id"] for m in catalog["mechanisms"]) == models.ALL_17_MECHANISMS
    cells = {
        (m["id"], role): value
        for m in catalog["mechanisms"]
        for role, value in m["applicability"].items()
    }
    assert len(cells) == 119
    assert cells == {
        (c["mechanism_id"], c["role"]): c["applicability"] for c in registry.matrix["cells"]
    }


def test_policy_provenance():
    catalog = adapter.catalog()
    assert catalog["policy_source"] == "matryoshka_ssot"
    assert catalog["matrix_sha256"] == registry.matrix_sha256()
    if adapter._policy:
        contract = adapter._policy.export_policy_contract()
        assert contract["roles"] == list(adapter.ROLES)
        assert contract["mechanisms"] == [m["id"] for m in catalog["mechanisms"]]
        assert contract["gated_side_effect_actions"] == sorted(adapter.GATED_SIDE_EFFECT_ACTIONS)
    assert snapshot.catalog()["ssot_mode"] == "FALLBACK_SNAPSHOT"
    receipt = snapshot.enforce_pre_action("approve", {}, PROVEN, require_ssot=True)
    assert receipt["reason_codes"] == ["IMMUNITY_SSOT_UNAVAILABLE"]


@pytest.mark.parametrize("action", sorted(guards.GATED_SIDE_EFFECT_ACTIONS))
@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"blind": True},
        {"candidate_available": None},
        {"primary_artifact_present": False},
        {"authz_valid": None},
        {"authz_valid": False},
        {"revoked": True},
        {"stopped": True},
        {"admitted": False},
        {"qualified": False},
        {"independent_reviews": False},
        {"exact_revision": False},
        {"signed_owner_authority": False},
        {"stand_only": True},
        {"independent_reviews": None},
        {"exact_revision": None},
        {"signed_owner_authority": None},
    ],
)
def test_admission_parity(action, changes):
    facts = PROVEN | changes
    expected = guards.evaluate_pre_action({}, action=action, require_admission=True, **facts)
    actual = adapter.enforce_pre_action(action, {}, facts, require_ssot=True)
    assert actual["decision"] == expected.decision
    assert actual["reason_codes"] == list(expected.reason_codes)
    offline = snapshot.enforce_pre_action(action, {}, facts)
    assert offline["decision"] == expected.decision
    # The newer facade adds a summary code to the specific missing evidence.
    assert offline["reason_codes"] == [
        c for c in expected.reason_codes if c != "ADMISSION_EVIDENCE_REQUIRED"
    ]


@pytest.mark.parametrize(
    "args,ctx",
    [
        ({"target": "held"}, {"holds": ["held"]}),
        ({"text": "combine TA/BA"}, {}),
        ({"text": "git t3-thread://local"}, {}),
        ({"name": "db_password", "value": "x"}, {}),
        ({"target": "abcdefghijklmnopqrstuvwxyz"}, {}),
        ({"action": "release"}, {}),
        ({"target": "ok"}, {"stopped": True}),
    ],
)
def test_payload_parity(args, ctx):
    expected = guards.evaluate_pre_action(args, action="save_profile", **ctx)
    for module in (adapter, snapshot):
        receipt = module.enforce_pre_action("save_profile", args, ctx)
        assert receipt["decision"] == expected.decision
        assert receipt["reason_codes"] == list(expected.reason_codes)
        assert receipt["target"] == expected.target
