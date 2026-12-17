"""GraphQL adapter tests: introspect/search/validate/execute, mutations, depth, allowlist."""

from __future__ import annotations

import pytest

from examples.demo_game_advisor.schema import RESOLVERS, SDL_SCHEMA
from sobol_agentx import AgentXError, GraphQLAdapter, GraphQLPolicy


def _adapter(policy: GraphQLPolicy | None = None) -> GraphQLAdapter:
    return GraphQLAdapter(SDL_SCHEMA, resolvers=RESOLVERS, policy=policy)


def test_introspect_root_and_type() -> None:
    adapter = _adapter()
    root = adapter.introspect()
    assert root["mutationsEnabled"] is False
    assert root["mutationFields"] == []
    query_names = {field["name"] for field in root["queryFields"]}
    assert {"items", "item", "skills", "estimateDps", "economySnapshot", "category"} <= query_names
    type_names = {item["name"] for item in root["types"]}
    assert {"Item", "ItemSearchResult", "DpsEstimate"} <= type_names
    item = adapter.introspect("Item")
    assert item["kind"] == "object"
    field_names = {field["name"] for field in item["fields"]}
    assert {"id", "name", "requiredLevel"} <= field_names
    with pytest.raises(AgentXError) as unknown:
        adapter.introspect("NoSuchType")
    assert unknown.value.status == 404 and unknown.value.code == "E_GRAPHQL_TYPE_NOT_FOUND"
    assert unknown.value.problem.recovery_hints


def test_search_schema() -> None:
    adapter = _adapter()
    result = adapter.search("dps")
    assert result["total"] >= 1
    assert any(match["field"] == "estimateDps" for match in result["matches"])
    assert result["truncated"] is False
    limited = adapter.search("item", limit=2)
    assert len(limited["matches"]) == 2
    assert limited["truncated"] is True
    with pytest.raises(AgentXError):
        adapter.search("   ")


def test_validate_accepts_valid_query() -> None:
    adapter = _adapter()
    info = adapter.validate(
        "query($slot: String!, $maxLevel: Int!) { items(slot: $slot, maxLevel: $maxLevel) { items { id } coverage } }",
        variables={"slot": "helmet", "maxLevel": 20},
    )
    assert info["valid"] is True
    assert info["operationKind"] == "query"
    assert info["depth"] == 3
    assert info["mutationsEnabled"] is False


def test_execute_returns_bounded_data() -> None:
    adapter = _adapter()
    result = adapter.execute(
        "query($slot: String!, $maxLevel: Int!) { items(slot: $slot, maxLevel: $maxLevel) { coverage excludedUnknownLevelCount excludedAboveLevelCount items { id requiredLevel } provenance { source detail } } }",
        variables={"slot": "ring", "maxLevel": 20},
    )
    payload = result["data"]["items"]
    assert payload["coverage"] == "covered"
    assert payload["excludedUnknownLevelCount"] == 1
    assert payload["items"] == []
    assert payload["provenance"][0]["source"] == "bundled-catalog"
    assert result["operationKind"] == "query"


def test_mutation_denied_before_execution() -> None:
    calls: list[str] = []

    def resolver(root, info, value):
        calls.append(str(value))
        return {"ok": True}

    sdl = "type Query { ping: String! } type Mutation { touch(value: String!): String! }"
    adapter = GraphQLAdapter(sdl, resolvers={"Mutation": {"touch": resolver}})
    with pytest.raises(AgentXError) as denied:
        adapter.execute("mutation { touch(value: \"x\") }")
    assert denied.value.status == 422
    assert denied.value.code == "E_GRAPHQL_MUTATION_FORBIDDEN"
    assert denied.value.problem.retryable is False
    assert denied.value.problem.recovery_hints
    assert calls == []
    with pytest.raises(AgentXError) as validate_denied:
        adapter.validate("mutation { touch(value: \"x\") }")
    assert validate_denied.value.code == "E_GRAPHQL_MUTATION_FORBIDDEN"


def test_mutation_allowlist_when_enabled() -> None:
    calls: list[str] = []

    def resolver(root, info, value):
        calls.append(str(value))
        return str(value)

    sdl = "type Query { ping: String! } type Mutation { touch(value: String!): String! drop: Boolean! }"
    adapter = GraphQLAdapter(
        sdl,
        resolvers={"Mutation": {"touch": resolver}},
        policy=GraphQLPolicy(allow_mutations=True, allowed_mutation_fields=frozenset({"touch"})),
    )
    result = adapter.execute("mutation { touch(value: \"ok\") }")
    assert result["data"]["touch"] == "ok"
    assert calls == ["ok"]
    with pytest.raises(AgentXError) as blocked:
        adapter.validate("mutation { drop }")
    assert blocked.value.code == "E_GRAPHQL_MUTATION_NOT_ALLOWED"


def test_depth_limit_and_alias_limit() -> None:
    adapter = _adapter(GraphQLPolicy(max_depth=5, max_aliases=10))
    deep = """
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
    """
    with pytest.raises(AgentXError) as deep_error:
        adapter.validate(deep)
    assert deep_error.value.code == "E_GRAPHQL_DEPTH_EXCEEDED"
    assert deep_error.value.problem.recovery_hints
    shallow = adapter.validate("{ category(name: \"gear\") { name children { name } } }")
    assert shallow["depth"] == 3

    aliases = " ".join(f"a{i}: item(id: \"item_iron_rod\") {{ id }}" for i in range(11))
    with pytest.raises(AgentXError) as alias_error:
        adapter.validate("{" + aliases + "}")
    assert alias_error.value.code == "E_GRAPHQL_TOO_MANY_ALIASES"


def test_operation_allowlist() -> None:
    adapter = _adapter(GraphQLPolicy(allowed_operations=frozenset({"item", "skills"})))
    assert adapter.validate("{ item(id: \"item_iron_rod\") { id } }")["valid"] is True
    with pytest.raises(AgentXError) as blocked:
        adapter.validate("{ category(name: \"gear\") { name } }")
    assert blocked.value.code == "E_GRAPHQL_OPERATION_NOT_ALLOWED"
    assert blocked.value.problem.recovery_hints


def test_syntax_validation_and_execution_errors() -> None:
    adapter = _adapter()
    with pytest.raises(AgentXError) as syntax:
        adapter.validate("{ items(slot: ")
    assert syntax.value.code == "E_GRAPHQL_SYNTAX"
    with pytest.raises(AgentXError) as validation:
        adapter.validate("{ nope }")
    assert validation.value.code == "E_GRAPHQL_VALIDATION_FAILED"
    assert validation.value.problem.errors
    assert validation.value.problem.errors[0]["field_path"].startswith("/")
    with pytest.raises(AgentXError) as execution:
        adapter.execute(
            "query($skillId: ID!, $weaponDps: Float!, $attackSpeed: Float!, $critChance: Float!, $critMultiplier: Float!) { estimateDps(skillId: $skillId, weaponDps: $weaponDps, attackSpeed: $attackSpeed, critChance: $critChance, critMultiplier: $critMultiplier) { estimatedDps } }",
            variables={
                "skillId": "skill_cleave",
                "weaponDps": 10.0,
                "attackSpeed": 1.0,
                "critChance": 150.0,
                "critMultiplier": 2.0,
            },
        )
    assert execution.value.code == "E_GRAPHQL_EXECUTION_FAILED"
    assert execution.value.problem.errors
    assert execution.value.problem.recovery_hints


def test_operation_name_and_subscription_rules() -> None:
    sdl = "type Query { ping: String! } type Subscription { ticks: Int! }"
    adapter = GraphQLAdapter(sdl)
    with pytest.raises(AgentXError) as multi:
        adapter.validate("query A { ping } query B { ping }")
    assert multi.value.code == "E_GRAPHQL_OPERATION_NAME_REQUIRED"
    assert adapter.validate("query A { ping } query B { ping }", operation_name="B")["valid"] is True
    with pytest.raises(AgentXError) as missing:
        adapter.validate("query A { ping }", operation_name="B")
    assert missing.value.code == "E_GRAPHQL_OPERATION_NOT_FOUND"
    with pytest.raises(AgentXError) as sub:
        adapter.validate("subscription { ticks }")
    assert sub.value.code == "E_GRAPHQL_SUBSCRIPTION_FORBIDDEN"


def test_result_size_limit() -> None:
    sdl = "type Query { big: String! }"
    adapter = GraphQLAdapter(
        sdl,
        resolvers={"Query": {"big": lambda root, info: "x" * 500}},
        policy=GraphQLPolicy(max_result_bytes=256),
    )
    with pytest.raises(AgentXError) as too_large:
        adapter.execute("{ big }")
    assert too_large.value.code == "E_GRAPHQL_RESULT_TOO_LARGE"
    assert too_large.value.problem.recovery_hints


def test_fragment_alias_not_double_counted() -> None:
    sdl = "type Query { ping: String! }"
    adapter = GraphQLAdapter(
        sdl,
        resolvers={"Query": {"ping": lambda root, info: "pong"}},
        policy=GraphQLPolicy(max_aliases=1),
    )
    doc = "fragment F on Query { p1: ping } query { ...F }"
    validated = adapter.validate(doc)
    assert validated["valid"] is True
    assert adapter.execute(doc)["data"] == {"p1": "pong"}

    two_aliases = "fragment F on Query { p1: ping p2: ping } query { ...F }"
    with pytest.raises(AgentXError) as too_many:
        adapter.validate(two_aliases)
    assert too_many.value.code == "E_GRAPHQL_TOO_MANY_ALIASES"
