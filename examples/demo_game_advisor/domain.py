"""Bundled, de-identified ARPG item catalog and build DPS calculator."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class Item:
    id: str
    name: str
    slot: str
    base_type: str
    required_level: int | None
    rarity: str
    implicit_mods: tuple[str, ...] = ()
    explicit_mods: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "slot": self.slot,
            "baseType": self.base_type,
            "requiredLevel": self.required_level,
            "rarity": self.rarity,
            "implicitMods": list(self.implicit_mods),
            "explicitMods": list(self.explicit_mods),
        }


@dataclass(frozen=True, slots=True)
class Skill:
    id: str
    name: str
    tags: tuple[str, ...]
    base_multiplier: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "tags": list(self.tags),
            "baseMultiplier": self.base_multiplier,
        }


CATALOG: tuple[Item, ...] = (
    Item(
        id="item_vanguard_helm",
        name="Vanguard Helm",
        slot="helmet",
        base_type="Plate Helm",
        required_level=12,
        rarity="rare",
        explicit_mods=("+40 maximum life", "+12% fire resistance"),
    ),
    Item(
        id="item_scout_hood",
        name="Scout Hood",
        slot="helmet",
        base_type="Leather Hood",
        required_level=4,
        rarity="magic",
        explicit_mods=("+8% movement speed",),
    ),
    Item(
        id="item_iron_helm",
        name="Iron Helm",
        slot="helmet",
        base_type="Iron Helmet",
        required_level=28,
        rarity="normal",
        explicit_mods=(),
    ),
    Item(
        id="item_war_hammer",
        name="War Hammer",
        slot="weapon",
        base_type="Two-Handed Mace",
        required_level=20,
        rarity="rare",
        explicit_mods=("+55% physical damage", "+15 strength"),
    ),
    Item(
        id="item_iron_rod",
        name="Iron Rod",
        slot="weapon",
        base_type="One-Handed Mace",
        required_level=8,
        rarity="normal",
        explicit_mods=("+10% attack speed",),
    ),
    Item(
        id="item_gale_gloves",
        name="Gale Gloves",
        slot="gloves",
        base_type="Chain Gloves",
        required_level=16,
        rarity="rare",
        explicit_mods=("+9% attack speed", "+18 dexterity"),
    ),
    Item(
        id="item_storm_boots",
        name="Storm Boots",
        slot="boots",
        base_type="Scale Boots",
        required_level=24,
        rarity="rare",
        explicit_mods=("+20% lightning resistance", "+10% movement speed"),
    ),
    Item(
        id="item_ember_ring",
        name="Ember Ring",
        slot="ring",
        base_type="Iron Ring",
        required_level=None,
        rarity="unique",
        implicit_mods=("+15% fire damage",),
        explicit_mods=("+25 maximum life",),
    ),
    Item(
        id="item_oath_amulet",
        name="Oath Amulet",
        slot="amulet",
        base_type="Lapis Amulet",
        required_level=30,
        rarity="unique",
        implicit_mods=("+1 to all skills",),
        explicit_mods=("+30 strength",),
    ),
)

SKILLS: tuple[Skill, ...] = (
    Skill(id="skill_cleave", name="Cleave", tags=("attack", "area", "melee"), base_multiplier=1.6),
    Skill(id="skill_fireball", name="Fireball", tags=("spell", "projectile", "fire"), base_multiplier=1.35),
    Skill(
        id="skill_lightning_arc",
        name="Lightning Arc",
        tags=("spell", "lightning", "chaining"),
        base_multiplier=1.25,
    ),
)

_SNAPSHOT_BASE_PRICES: dict[str, float] = {
    "helmet": 14.0,
    "weapon": 42.0,
    "gloves": 11.0,
    "boots": 13.0,
    "ring": 65.0,
    "amulet": 80.0,
}


def search_items(slot: str, max_level: int) -> dict[str, Any]:
    slot_norm = str(slot).strip().lower()
    slot_items = [item for item in CATALOG if item.slot == slot_norm]
    excluded_unknown = sum(1 for item in slot_items if item.required_level is None)
    known = [item for item in slot_items if item.required_level is not None]
    included = [item for item in known if item.required_level is not None and item.required_level <= max_level]
    excluded_above = len(known) - len(included)
    coverage = "covered" if slot_items else "unsupported"
    return {
        "slot": slot_norm,
        "maxLevel": int(max_level),
        "items": [item.to_dict() for item in sorted(included, key=lambda item: item.id)],
        "coverage": coverage,
        "excludedUnknownLevelCount": excluded_unknown,
        "excludedAboveLevelCount": excluded_above,
        "provenance": [
            {
                "source": "bundled-catalog",
                "detail": f"{len(CATALOG)} bundled items; slot={slot_norm}; maxLevel={int(max_level)}",
            }
        ],
    }


def get_item(item_id: str) -> dict[str, Any] | None:
    target = str(item_id)
    for item in CATALOG:
        if item.id == target:
            return item.to_dict()
    return None


def list_skills(tag: str | None = None) -> list[dict[str, Any]]:
    tag_norm = tag.strip().lower() if tag else None
    return [
        skill.to_dict()
        for skill in SKILLS
        if tag_norm is None or tag_norm in skill.tags
    ]


def category_tree(name: str) -> dict[str, Any]:
    root = str(name).strip() or "gear"
    return {
        "name": root,
        "children": [
            {
                "name": f"{root}/helmets",
                "children": [{"name": f"{root}/helmets/tier1", "children": []}],
            },
            {"name": f"{root}/weapons", "children": []},
        ],
    }


def economy_snapshot(item_id: str) -> dict[str, Any]:
    item = get_item(item_id)
    if item is None:
        raise ValueError("Unknown item_id for economy snapshot.")
    slot = str(item["slot"])
    base = _SNAPSHOT_BASE_PRICES.get(slot, 10.0)
    level = item["requiredLevel"]
    multiplier = 1.0 + (float(level) if isinstance(level, int) else 25.0) / 100.0
    price = round(base * multiplier, 2)
    return {
        "itemId": item["id"],
        "itemName": item["name"],
        "estimatedPrice": price,
        "currency": "demo-gold",
        "source": "bundled-demo-snapshot",
    }


def estimate_dps(
    skill_id: str,
    weapon_dps: float,
    attack_speed: float,
    crit_chance: float,
    crit_multiplier: float,
) -> dict[str, Any]:
    skill = next((item for item in SKILLS if item.id == skill_id), None)
    if skill is None:
        raise ValueError("Unknown skillId.")
    weapon_dps = float(weapon_dps)
    attack_speed = float(attack_speed)
    crit_chance = float(crit_chance)
    crit_multiplier = float(crit_multiplier)
    if weapon_dps <= 0:
        raise ValueError("weaponDps must be > 0.")
    if attack_speed <= 0:
        raise ValueError("attackSpeed must be > 0.")
    if crit_chance < 0 or crit_chance > 100:
        raise ValueError("critChance must be within [0, 100].")
    if crit_multiplier < 1:
        raise ValueError("critMultiplier must be >= 1.")
    base = weapon_dps * attack_speed * skill.base_multiplier
    crit_factor = 1.0 + (crit_chance / 100.0) * (crit_multiplier - 1.0)
    return {
        "skillId": skill.id,
        "skillName": skill.name,
        "estimatedDps": round(base * crit_factor, 2),
        "coverage": "covered",
        "assumptions": [
            "Enemy resistances, armour and area overlap are excluded.",
            "Critical hits are averaged with the supplied chance and multiplier.",
            "Skill base multiplier comes from the bundled de-identified catalog.",
        ],
        "provenance": [
            {"source": "bundled-catalog", "detail": f"skill={skill.id}"},
            {"source": "formula", "detail": "weaponDps*attackSpeed*baseMultiplier*critFactor"},
        ],
    }
