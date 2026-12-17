"""GraphQL schema and resolvers for the ARPG gear/build advisor demo."""

from __future__ import annotations

from typing import Any

from . import domain

SDL_SCHEMA = """
type Query {
  items(slot: String!, maxLevel: Int!): ItemSearchResult!
  item(id: ID!): Item
  skills(tag: String): [Skill!]!
  estimateDps(
    skillId: ID!
    weaponDps: Float!
    attackSpeed: Float!
    critChance: Float!
    critMultiplier: Float!
  ): DpsEstimate!
  economySnapshot(itemId: ID!): EconomySnapshot!
  category(name: String!): Category!
}

type Item {
  id: ID!
  name: String!
  slot: String!
  baseType: String!
  requiredLevel: Int
  rarity: String!
  implicitMods: [String!]!
  explicitMods: [String!]!
}

type ItemSearchResult {
  slot: String!
  maxLevel: Int!
  items: [Item!]!
  coverage: String!
  excludedUnknownLevelCount: Int!
  excludedAboveLevelCount: Int!
  provenance: [Provenance!]!
}

type Provenance {
  source: String!
  detail: String!
}

type Skill {
  id: ID!
  name: String!
  tags: [String!]!
  baseMultiplier: Float!
}

type DpsEstimate {
  skillId: ID!
  skillName: String!
  estimatedDps: Float!
  coverage: String!
  assumptions: [String!]!
  provenance: [Provenance!]!
}

type EconomySnapshot {
  itemId: ID!
  itemName: String!
  estimatedPrice: Float!
  currency: String!
  source: String!
}

type Category {
  name: String!
  children: [Category!]!
}
"""


def _resolve_items(root: Any, info: Any, slot: str, maxLevel: int) -> dict[str, Any]:
    del root, info
    return domain.search_items(slot, maxLevel)


def _resolve_item(root: Any, info: Any, id: str) -> dict[str, Any] | None:  # noqa: A002
    del root, info
    return domain.get_item(id)


def _resolve_skills(root: Any, info: Any, tag: str | None = None) -> list[dict[str, Any]]:
    del root, info
    return domain.list_skills(tag)


def _resolve_estimate_dps(
    root: Any,
    info: Any,
    skillId: str,
    weaponDps: float,
    attackSpeed: float,
    critChance: float,
    critMultiplier: float,
) -> dict[str, Any]:
    del root, info
    return domain.estimate_dps(skillId, weaponDps, attackSpeed, critChance, critMultiplier)


def _resolve_economy_snapshot(root: Any, info: Any, itemId: str) -> dict[str, Any]:
    del root, info
    return domain.economy_snapshot(itemId)


def _resolve_category(root: Any, info: Any, name: str) -> dict[str, Any]:
    del root, info
    return domain.category_tree(name)


RESOLVERS: dict[str, dict[str, Any]] = {
    "Query": {
        "items": _resolve_items,
        "item": _resolve_item,
        "skills": _resolve_skills,
        "estimateDps": _resolve_estimate_dps,
        "economySnapshot": _resolve_economy_snapshot,
        "category": _resolve_category,
    }
}
