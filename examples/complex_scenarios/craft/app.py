"""Pinned physical bow case. Reference fixture prices, never live listings."""

import base64
import binascii
import re
import xml.etree.ElementTree as ET
import zlib

from sobol_agentx import ProductValue, ProductVerification
from sobol_agentx import ScenarioStep as Step

from ..shared import TEXT, product, story, tool

PRODUCT_ID = "arpg_crafting"
ITEM = """Item Class: Bows
Rarity: Rare
Storm Song
Warmonger Bow
--------
Item Level: 82
--------
Adds 23 to 47 Physical Damage
+4 to Level of all Projectile Skills"""
TASK = "Помоги скрафтить этот предмет\n\n" + ITEM
LEAGUE = "HC Conquerors of Wraeclast"
BUDGET = 24
XML = b'<PathOfBuilding><Build level="90" className="Ranger" ascendClassName="Deadeye" mainSocketGroup="1"/><Skills><Skill mainActiveSkill="1"><Gem nameSpec="Tornado Shot" level="20"/></Skill></Skills><Notes>Physical bow</Notes></PathOfBuilding>'
CODE = base64.urlsafe_b64encode(zlib.compress(XML)).decode().rstrip("=")
TARGETS = ["LocalPhysicalDamagePercent", "IncreasedAttackSpeed"]
PRICES = {
    "Exalted Orb": 0.25,
    "Omen of Sinistral Exaltation": 1.5,
    "Perfect Exalted Orb": 4,
    "Orb of Annulment": 1,
}
ASKS = (22, 25)
TAGS = ["bow", "ranged", "two_hand_weapon", "twohand", "weapon", "default"]
# Only the two identified affixes in this clipboard are covered.
MODS = {
    "Adds 23 to 47 Physical Damage": ("prefixes", "LocalAddedPhysicalDamage8"),
    "+4 to Level of all Projectile Skills": ("suffixes", "GlobalProjectileSkillGemLevelWeapon5"),
}


def parse_item(text):
    """Match rare Warmonger Bow clipboard lines, item level and affix slots in the frozen sample."""
    parts = re.split(r"\n-{4,}\n", text.strip().replace("\r", ""))
    if (
        len(parts) != 3
        or parts[0].splitlines()[:2] != ["Item Class: Bows", "Rarity: Rare"]
        or not parts[0].endswith("\nWarmonger Bow")
    ):
        return {"issue": "BASE_UNRESOLVED"}
    if not re.fullmatch("Item Level: 82", parts[1]):
        return {"issue": "ITEM_LEVEL_OUTSIDE_SNAPSHOT"}
    result = {
        "base": "Warmonger Bow",
        "rarity": "Rare",
        "ilvl": int(parts[1].split()[-1]),
        "prefixes": [],
        "suffixes": [],
    }
    for line in parts[2].splitlines():
        if line not in MODS:
            return {"issue": "MOD_LINE_UNRESOLVED"}
        side, mod = MODS[line]
        if mod in result[side]:
            return {"issue": "DUPLICATE_FAMILY"}
        result[side].append(mod)
    for side in ("prefixes", "suffixes"):
        result["open_" + side] = 3 - len(result[side])
    return result


def decode_build_code(code):
    """Decode a compressed build export and identify supported physical bow targets."""
    try:
        if len(code) > 65536:
            raise ValueError
        data = base64.b64decode(code + "=" * (-len(code) % 4), altchars=b"-_", validate=True)
        stream = zlib.decompressobj()
        xml = stream.decompress(data, 262144)
        if not stream.eof or stream.unused_data or b"<!" in xml or b"\0" in xml:
            raise ValueError
        root = ET.fromstring(xml.decode("utf8"))
        build = root.find("Build")
        gem = root.find("Skills/Skill/Gem")
        if (
            root.tag != "PathOfBuilding"
            or build is None
            or gem is None
            or not build.get("className")
        ):
            raise ValueError
    except (ValueError, binascii.Error, zlib.error, ET.ParseError, LookupError):
        return {"issue": "INVALID_BUILD"}
    physical = root.findtext("Notes") == "Physical bow" and gem.get("nameSpec") == "Tornado Shot"
    return {
        "class": build.get("className"),
        "ascendancy": build.get("ascendClassName"),
        "skill": gem.get("nameSpec"),
        "targets": TARGETS.copy() if physical else [],
        "profile": "BOW_PHYSICAL" if physical else "UNKNOWN",
    }


def query_mod_pool_and_rules():
    """Inspect eligible targets and currency constraints for the supplied snapshot bow."""
    item = parse_item(ITEM)
    return {
        "patch": "1.0.0.4.3",
        "tags": TAGS.copy(),
        "limit_per_side": 3,
        "occupied_excluded": item["prefixes"] + item["suffixes"],
        "eligible_sample": [
            {"family": family, "slot": side, "eligibility": 1}
            for family, side in zip(TARGETS, ("prefix", "suffix"), strict=True)
        ],
        "weights": "WEIGHTS_UNKNOWN",
        "rule": "Binary eligibility only. Exalted Orb adds a mod to a rare with an open slot. Sinistral forces prefix, not family. Perfect minimum mod level 50 with best available family tier exception.",
    }


def query_market_comparables(league):
    """Read same-league physical Warmonger Bow asks and historical sales in divine orbs."""
    if league != LEAGUE:
        return {"issue": "LEAGUE_MISMATCH"}
    return {
        "league": league,
        "source": "physical bow fixture",
        "LISTING_ASK": list(ASKS),
        "REALIZED_SALE": [18],
        "live": False,
    }


def query_material_prices(league):
    """Look up currency and omen prices in divine orbs for the specified league."""
    return (
        {"league": league, "divine": PRICES.copy(), "live": False}
        if league == LEAGUE
        else {"issue": "LEAGUE_MISMATCH"}
    )


def evaluate_craft_plan(league, budget_divine, target):
    """Compare one prefix attempt, removal and buying a comparable for this bow and target family."""
    market = query_market_comparables(league)
    if "issue" in market:
        return market
    pool = query_mod_pool_and_rules()
    if not any(
        row["family"] == target and row["slot"] == "prefix" and row["eligibility"]
        for row in pool["eligible_sample"]
    ):
        return {"issue": "UNSUPPORTED_PREFIX", "supported": TARGETS[0]}
    item = parse_item(ITEM)
    if item["open_prefixes"] < 1 or item["rarity"] != "Rare":
        return {"issue": "NO_OPEN_PREFIX"}
    prices = query_material_prices(league)["divine"]
    attempt = prices["Exalted Orb"] + prices["Omen of Sinistral Exaltation"]
    buy = min(market["LISTING_ASK"])
    installed = item["prefixes"] + item["suffixes"]
    keys = set(m[1] for m in MODS.values())
    return {
        "target": target,
        "currency": "divine",
        "single_attempt": attempt,
        "buy_ask": buy,
        "affordable_buy": buy <= budget_divine,
        "affordable_attempt": attempt <= budget_divine,
        "annul_key_loss_probability": len(keys.intersection(installed)) / len(installed),
        "add_key_loss_probability": 0,
        "hit_probability": None,
        "expected_cost_to_hit": None,
        "weights": pool["weights"],
        "miss": "Consumes a prefix. Stop and reassess. Never repeat on a full item.",
        "attempt_then_buy_expected_cost": f"{attempt} + (1 - p) * {buy}",
        "break_even_hit_rate": attempt / buy,
        "worst_spend_with_fallback": attempt + buy,
    }


def verify_craft_outcome(league, budget_divine, target, plan):
    """Validate a proposed buy or single prefix attempt against slots, key mods and budget. No execution."""
    result = evaluate_craft_plan(league, budget_divine, target)
    if "issue" in result:
        return {"verified": False, **result}
    if plan not in ("attempt", "buy"):
        return {"verified": False, "issue": "UNSUPPORTED_PLAN"}
    return {
        "plan": plan,
        "verified": result["affordable_" + plan],
        "target": target,
        "spend": result["buy_ask" if plan == "buy" else "single_attempt"],
        "executed": False,
    }


def build_app():
    app = product(
        PRODUCT_ID,
        "Rare bow modifier and price analysis.",
        value=ProductValue(
            audience="Players comparing an upgrade with buying another bow.",
            outcome="Choose a bounded craft or purchase within budget while preserving key modifiers.",
            why="Checking slot limits and material prices first reduces the risk of losing a useful item.",
            not_for="No automatic character import, trades or item changes.",
        ),
        verification=ProductVerification(
            method="Validate the proposed plan against the build, slots, league prices and spending limit.",
            criteria=(
                "The player can compare both costs and identify when to stop.",
                "The plan preserves key modifiers and respects the budget.",
                "Unknown weights yield no invented hit rate.",
            ),
        ),
        policies={"execution": "Advice only. The player decides whether to spend currency."},
    )
    tool(app, parse_item, text=TEXT)
    tool(app, decode_build_code, code=TEXT)
    tool(app, query_mod_pool_and_rules)
    tool(app, query_market_comparables, league=TEXT)
    tool(app, query_material_prices, league=TEXT)
    fields = dict(league=TEXT, budget_divine={"type": "number", "minimum": 0}, target=TEXT)
    tool(app, evaluate_craft_plan, **fields)
    tool(app, verify_craft_outcome, **fields, plan={"type": "string", "enum": ["buy", "attempt"]})
    story(
        app,
        "ARPG item crafting",
        "Decide how to improve a rare bow without losing its key mods or overspending.",
        [
            Step(
                "parse_item",
                ["text"],
                ["base", "ilvl", "open_prefixes", "open_suffixes"],
                recovery="Request complete clipboard on unresolved lines.",
            ),
            Step(
                "Ask before recommending",
                clarify=["for_self or for_sale?", "league", "budget in divine"],
                branches={
                    "for_self": "Request build code and decode_build_code",
                    "for_sale": "Compare asks and realized sales against raw base. Ask for missing valuations.",
                },
            ),
            Step(
                "decode_build_code for personal use",
                ["code"],
                ["profile", "targets"],
                recovery="Request valid export. Character or ladder auto-import (import_character_profile) is unsupported.",
            ),
            Step(
                "query_market_comparables and query_material_prices",
                ["league"],
                ["LISTING_ASK", "REALIZED_SALE", "divine"],
                checks=["Separate asking prices from completed sales"],
                recovery="Confirm league on mismatch.",
            ),
            Step(
                "query_mod_pool_and_rules",
                outputs=["eligible_sample", "weights"],
                checks=["Preserve key mods", "Check both slot limits"],
            ),
            Step(
                "evaluate_craft_plan",
                list(fields),
                ["single_attempt", "annul_key_loss_probability", "hit_probability", "buy_ask"],
                branches={
                    "WEIGHTS_UNKNOWN": "Keep hit chance and expected cost unknown. Compare bounded spend."
                },
            ),
            Step(
                "verify_craft_outcome",
                [*fields, "plan"],
                ["verified"],
                checks=[
                    "Report build, slots, currency costs, risks, stop rule and verified alternative within budget"
                ],
                recovery="Revise or stop. Never execute a trade.",
            ),
        ],
        [
            "Match the player's goal and build",
            "Compare cost and risk with buying",
            "Verify a bounded plan",
        ],
        "parse_item",
        {"text": ITEM},
        {"ilvl": 82},
    )
    return app
