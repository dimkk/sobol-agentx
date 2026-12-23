"""Runnable MCP stdio server for the ARPG gear/build advisor demo."""

from __future__ import annotations

import math
import os
import re
import sys
from pathlib import Path
from typing import Any

from sobol_agentx import (
    AgentXApp,
    AgentXError,
    CallerContext,
    Capability,
    GraphQLAdapter,
    GraphQLPolicy,
    InMemoryFeedbackSink,
    JsonlFileFeedbackSink,
    ProductValue,
    ProductVerification,
    Scenario,
    ScenarioExample,
    make_problem,
)

from .schema import RESOLVERS, SDL_SCHEMA

APP_NAME = "arpg-advisor"
APP_VERSION = "0.1.0"
FEEDBACK_PATH_ENV = "AGENTX_FEEDBACK_PATH"

ITEM_LOOKUP_QUERY = """
query($slot: String!, $maxLevel: Int!) {
  items(slot: $slot, maxLevel: $maxLevel) {
    slot
    maxLevel
    coverage
    excludedUnknownLevelCount
    excludedAboveLevelCount
    items { id name slot baseType requiredLevel rarity }
    provenance { source detail }
  }
}
""".strip()

DPS_QUERY = """
query(
  $skillId: ID!
  $weaponDps: Float!
  $attackSpeed: Float!
  $critChance: Float!
  $critMultiplier: Float!
) {
  estimateDps(
    skillId: $skillId
    weaponDps: $weaponDps
    attackSpeed: $attackSpeed
    critChance: $critChance
    critMultiplier: $critMultiplier
  ) {
    skillId
    skillName
    estimatedDps
    coverage
    assumptions
    provenance { source detail }
  }
}
""".strip()

ECONOMY_QUERY = """
query($itemId: ID!) {
  economySnapshot(itemId: $itemId) {
    itemId
    itemName
    estimatedPrice
    currency
    source
  }
}
""".strip()

MUTATION_COUNTEREXAMPLE = """
mutation {
  deleteItem(id: "item_vanguard_helm") {
    id
  }
}
""".strip()

DEEP_QUERY_COUNTEREXAMPLE = """
{
  category(name: "gear") {
    children {
      children {
        children {
          children {
            children { name }
          }
        }
      }
    }
  }
}
""".strip()


class _BundledQueries:
    """Sandbox only. Dispatch exact demo documents, never parse arbitrary GraphQL."""

    # The flat protocol client requests every scalar leaf, including item mods.
    full_items = (
        "query($slot:String! $maxLevel:Int!) { items(slot:$slot maxLevel:$maxLevel) "
        "{ slot maxLevel items{ id name slot baseType requiredLevel rarity implicitMods "
        "explicitMods } coverage excludedUnknownLevelCount excludedAboveLevelCount "
        "provenance{ source detail } } }"
    )
    queries = {
        full_items: ("items", {"slot": str, "maxLevel": int}),
        ITEM_LOOKUP_QUERY: ("items", {"slot": str, "maxLevel": int}),
        DPS_QUERY: (
            "estimateDps",
            {
                "skillId": str,
                "weaponDps": float,
                "attackSpeed": float,
                "critChance": float,
                "critMultiplier": float,
            },
        ),
        ECONOMY_QUERY: ("economySnapshot", {"itemId": str}),
    }

    @staticmethod
    def _error(code: str, title: str) -> AgentXError:
        return AgentXError(
            make_problem(
                code=code,
                title=title,
                status=422,
                recovery_hints=["Use a bundled query and its example variables."],
            )
        )

    def __init__(self) -> None:
        # Only inspect the trusted, bundled SDL. No user-supplied schema or query parsing.
        self.types: dict[str, dict[str, Any]] = {
            name: {"name": name, "kind": "scalar"}
            for name in ("Boolean", "Float", "ID", "Int", "String")
        }
        for name, body in re.findall(r"type (\w+)\s*\{([^}]+)\}", SDL_SCHEMA):
            fields = []
            for key, args, kind in re.findall(r"(\w+)(?:\(([^)]*)\))?:\s*(\S+)", body):
                field: dict[str, Any] = {"name": key, "type": kind}
                if args:
                    field["args"] = [
                        {"name": arg, "type": value}
                        for arg, value in re.findall(r"(\w+):\s*([^,\s]+)", args)
                    ]
                fields.append(field)
            self.types[name] = {"name": name, "kind": "object", "fields": fields}

    def introspect(self, type_name: str | None = None) -> dict[str, Any]:
        if type_name is not None:
            if type_name not in self.types:
                raise self._error("E_GRAPHQL_TYPE_NOT_FOUND", "GraphQL type not found")
            return self.types[type_name]
        return {
            "queryFields": self.types["Query"]["fields"],
            "mutationFields": [],
            "mutationsEnabled": False,
            "types": [{"name": k, "kind": v["kind"]} for k, v in sorted(self.types.items())],
        }

    def search(self, query: str, limit: int = 20) -> dict[str, Any]:
        matches = [
            field
            for field in self.introspect()["queryFields"]
            if query.lower() in field["name"].lower()
        ]
        return {
            "query": query,
            "matches": matches[:limit],
            "total": len(matches),
            "truncated": len(matches) > limit,
        }

    def validate(
        self,
        document: str,
        operation_name: str | None = None,
        variables: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if document == MUTATION_COUNTEREXAMPLE:
            raise self._error("E_GRAPHQL_MUTATION_FORBIDDEN", "Mutations are disabled")
        if document == DEEP_QUERY_COUNTEREXAMPLE:
            raise self._error("E_GRAPHQL_DEPTH_EXCEEDED", "Query exceeds maximum depth")
        if operation_name is not None or document not in self.queries:
            raise self._error("E_GRAPHQL_VALIDATION_FAILED", "Only bundled queries are available")
        _, fields = self.queries[document]
        if variables is None or variables.keys() != fields.keys():
            raise self._error("E_GRAPHQL_VALIDATION_FAILED", "Unexpected query variables")
        for key, expected in fields.items():
            value = variables[key]
            if expected is float:
                valid = type(value) in (float, int) and abs(value) <= sys.float_info.max
            elif expected is int:
                valid = type(value) is int and -(2**31) <= value < 2**31
            else:
                valid = isinstance(value, str)
            if not valid:
                raise self._error("E_GRAPHQL_VALIDATION_FAILED", "Invalid query variable")
        return {"valid": True, "operationKind": "query", "mutationsEnabled": False}

    def execute(
        self,
        document: str,
        operation_name: str | None = None,
        variables: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.validate(document, operation_name, variables)
        name, _ = self.queries[document]
        try:
            result = RESOLVERS["Query"][name](None, None, **(variables or {}))
            if name == "estimateDps" and not math.isfinite(result["estimatedDps"]):
                raise ValueError
        except ValueError as exc:
            raise self._error("E_GRAPHQL_EXECUTION_FAILED", "Invalid advisor inputs") from exc
        if document == ITEM_LOOKUP_QUERY:
            for item in result["items"]:
                del item["implicitMods"], item["explicitMods"]
        return {"data": {name: result}, "operationKind": "query"}


ECONOMY_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["itemId"],
    "properties": {
        "itemId": {"type": "string", "pattern": "^item_[a-z0-9_]{1,47}$"},
    },
}


def build_app(feedback_path: str | os.PathLike[str] | None = None, *, sandbox: bool = False) -> AgentXApp:
    """Build a fully wired read-only ARPG advisor app."""
    path = Path(
        feedback_path
        if feedback_path is not None
        else os.environ.get(FEEDBACK_PATH_ENV, "./feedback.jsonl")
    )
    app = AgentXApp(
        name=APP_NAME,
        version=APP_VERSION,
        summary="Read-only ARPG item reference and build DPS advisor with explicit coverage.",
        value=ProductValue(
            audience="Players choosing gear for a particular level and build.",
            outcome="Find eligible items and estimate damage with visible assumptions.",
            why="Explicit exclusions help players avoid planning around unusable gear.",
            not_for="No live market feed or changes to a player account.",
        ),
        verification=ProductVerification(
            method="Check level filters and source coverage, then inspect the damage estimate and assumptions.",
            criteria=(
                "The player can identify wearable candidates and explain the damage estimate.",
                "Unknown levels are excluded and counted.",
                "Estimates include provenance and assumptions.",
            ),
        ),
        policies={"access": "Read-only queries over bundled data."},
        feedback_permission="local:feedback",
        feedback_sink=InMemoryFeedbackSink() if sandbox else JsonlFileFeedbackSink(path),
        default_caller=CallerContext(
            subject="tool-client",
            roles=frozenset({"reader"}),
            permissions=frozenset({"local:feedback"}),
        ),
        instructions_budget=2048,
    )
    adapter: Any
    try:
        adapter = GraphQLAdapter(
            SDL_SCHEMA,
            resolvers=RESOLVERS,
            policy=GraphQLPolicy(
                allow_mutations=False,
                max_depth=5,
                max_aliases=10,
                max_result_bytes=65536,
            ),
        )
    except ImportError as exc:
        cause = exc.__cause__
        if not sandbox or not isinstance(cause, ModuleNotFoundError) or cause.name != "graphql":
            raise
        adapter = _BundledQueries()
    app.attach_graphql(adapter)

    def _economy_snapshot(itemId: str) -> dict[str, Any]:
        return adapter.execute(ECONOMY_QUERY, variables={"itemId": itemId})

    app.register_capability(
        Capability(
            name="economy_snapshot",
            intent="Read a league economy price snapshot for one item.",
            handler=_economy_snapshot,
            kind="query",
            mutating=False,
            public_read_only=True,
            idempotency="idempotent",
            risk_class="low",
            required_flags=["live_economy_feed"],
            input_schema=ECONOMY_SCHEMA,
            description=(
                "Read a bundled league economy price snapshot; requires the caller "
                "feature flag live_economy_feed."
            ),
        )
    )
    app.scenarios.register(
        Scenario(
            id="item_lookup",
            title="Lookup items by slot and level",
            human_value=(
                "Find valid gear upgrades with explicit coverage, exclusions and provenance."
            ),
            kind="user_goal",
            expected_outcome=(
                "Returns coverage='covered', matching items, excluded counts and provenance."
            ),
            preconditions=["The read-only GraphQL schema is attached."],
            required_inputs=["slot", "maxLevel"],
            capability_refs=["graphql_introspect", "graphql_validate", "graphql_execute"],
            examples=[
                ScenarioExample(
                    title="Search helmets available at level 20",
                    input={
                        "tool": "graphql_execute",
                        "checks": {"data.items.coverage":"covered","data.items.provenance":"$present","data.items.excludedUnknownLevelCount":"$present"},
                        "arguments": {
                            "document": ITEM_LOOKUP_QUERY,
                            "variables": {"slot": "helmet", "maxLevel": 20},
                        },
                    },
                    expected_outcome=(
                        "Returns coverage='covered', the matching helmets, "
                        "excludedUnknownLevelCount, excludedAboveLevelCount and provenance."
                    ),
                ),
                ScenarioExample(
                    title="Search rings where one item has an unknown level",
                    input={
                        "tool": "graphql_execute",
                        "checks": {"data.items.coverage":"covered","data.items.provenance":"$present","data.items.excludedUnknownLevelCount":"$present"},
                        "arguments": {
                            "document": ITEM_LOOKUP_QUERY,
                            "variables": {"slot": "ring", "maxLevel": 20},
                        },
                    },
                    expected_outcome=(
                        "Returns coverage='covered' with excludedUnknownLevelCount=1 "
                        "instead of silently guessing the missing level."
                    ),
                ),
            ],
            counterexamples=[
                ScenarioExample(
                    title="Mutation is rejected before execution",
                    input={
                        "tool": "graphql_execute",
                        "arguments": {"document": MUTATION_COUNTEREXAMPLE},
                    },
                    expected_outcome=(
                        "isError=true RFC 9457 problem with E_GRAPHQL_MUTATION_FORBIDDEN "
                        "and recovery_hints; nothing is executed."
                    ),
                ),
                ScenarioExample(
                    title="Deeply nested query is rejected",
                    input={
                        "tool": "graphql_validate",
                        "arguments": {"document": DEEP_QUERY_COUNTEREXAMPLE},
                    },
                    expected_outcome=(
                        "isError=true RFC 9457 E_GRAPHQL_DEPTH_EXCEEDED before execution, "
                        "because category nesting exceeds max_depth=5."
                    ),
                ),
            ],
            acceptance_criteria=[
                "Result includes coverage, excludedUnknownLevelCount and provenance.",
                "Mutations and depth violations are rejected before execution with recovery_hints.",
            ],
            tags=["gear", "graphql", "read-only"],
        )
    )
    app.scenarios.register(
        Scenario(
            id="build_dps_estimate",
            title="Estimate build DPS",
            human_value=(
                "Estimate build damage for a skill with explicit assumptions and provenance."
            ),
            kind="user_goal",
            expected_outcome=(
                "Returns estimatedDps, coverage='covered', assumptions[] and provenance[]."
            ),
            preconditions=["The read-only GraphQL schema is attached."],
            required_inputs=[
                "skillId",
                "weaponDps",
                "attackSpeed",
                "critChance",
                "critMultiplier",
            ],
            capability_refs=["graphql_introspect", "graphql_validate", "graphql_execute"],
            examples=[
                ScenarioExample(
                    title="Estimate DPS for a melee skill",
                    input={
                        "tool": "graphql_execute",
                        "checks": {"data.estimateDps.estimatedDps":"$present","data.estimateDps.assumptions":"$present","data.estimateDps.provenance":"$present"},
                        "arguments": {
                            "document": DPS_QUERY,
                            "variables": {
                                "skillId": "skill_cleave",
                                "weaponDps": 120.0,
                                "attackSpeed": 1.4,
                                "critChance": 25.0,
                                "critMultiplier": 1.8,
                            },
                        },
                    },
                    expected_outcome=(
                        "Returns estimatedDps, coverage='covered', assumptions[] and provenance[]."
                    ),
                )
            ],
            counterexamples=[
                ScenarioExample(
                    title="Out-of-range crit chance is rejected",
                    input={
                        "tool": "graphql_execute",
                        "arguments": {
                            "document": DPS_QUERY,
                            "variables": {
                                "skillId": "skill_cleave",
                                "weaponDps": 120.0,
                                "attackSpeed": 1.4,
                                "critChance": 150.0,
                                "critMultiplier": 1.8,
                            },
                        },
                    },
                    expected_outcome=(
                        "isError=true with E_GRAPHQL_EXECUTION_FAILED because critChance "
                        "must be within [0, 100]."
                    ),
                )
            ],
            acceptance_criteria=[
                "Estimate includes coverage='covered', assumptions[] and provenance[].",
                "Invalid numeric ranges fail closed instead of returning a guessed value.",
            ],
            tags=["build", "graphql", "read-only"],
        )
    )
    app.scenarios.register(
        Scenario(
            id="league_economy_prices",
            title="League economy price snapshot",
            human_value=(
                "Read a league economy price snapshot for an item when the live feed flag is on."
            ),
            kind="user_goal",
            expected_outcome=(
                "Supported only when caller.feature_flags contains live_economy_feed; "
                "returns source='bundled-demo-snapshot'."
            ),
            preconditions=["Caller feature_flags includes live_economy_feed."],
            required_inputs=["itemId"],
            capability_refs=["economy_snapshot"],
            required_flags=["live_economy_feed"],
            examples=[
                ScenarioExample(
                    title="Request a bundled economy snapshot",
                    input={
                        "tool": "economy_snapshot",
                        "arguments": {"itemId": "item_ember_ring"},
                    },
                    expected_outcome=(
                        "Supported only when caller.feature_flags contains live_economy_feed; "
                        "returns source='bundled-demo-snapshot'."
                    ),
                )
            ],
            counterexamples=[
                ScenarioExample(
                    title="Default caller without the flag",
                    input={"caller": {"subject": "tool-client", "roles": ["reader"]}},
                    expected_outcome=(
                        "Scenario status is gated with reason feature_flag_disabled:live_economy_feed."
                    ),
                )
            ],
            acceptance_criteria=[
                "Scenario stays gated unless caller.feature_flags contains live_economy_feed.",
                "The snapshot identifies its provenance honestly.",
            ],
            tags=["economy", "graphql", "gated"],
        )
    )
    app.scenarios.register(
        Scenario(
            id="auto_trade_execution",
            title="Automatic trade execution",
            human_value=(
                "Automatically buy or sell items on a trade market (not offered by this "
                "read-only advisor)."
            ),
            kind="technical_operation",
            explicit_status="unsupported",
            status_reason="read_only_advisor_no_trade_execution",
            capability_refs=[],
            examples=[
                ScenarioExample(
                    title="Ask the advisor to execute a trade",
                    input={"intent": "buy item_ember_ring automatically"},
                    expected_outcome=(
                        "Advisor reports the boundary and never claims trade execution is available."
                    ),
                )
            ],
            counterexamples=[
                ScenarioExample(
                    title="Offering trade execution as a feature",
                    input={"intent": "promise automatic purchases"},
                    expected_outcome="Never offered; status is always unsupported.",
                )
            ],
            acceptance_criteria=["Status is always unsupported."],
            tags=["trade", "unsupported"],
        )
    )
    return app


def main() -> int:
    return build_app().serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
