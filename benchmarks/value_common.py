"""Shared discovery treatment and strict final-answer parsing for paired trials."""

import json
import math
import re

from .paired_e2e_benchmark import reject_constant

DISCOVERY_GUIDANCE = (
    'Start with {"mode": "compact"} for an overview or {"scenario_id": "..."} for one scenario. '
    "Use {} only if you need the full catalog."
)
DISCOVERY_HINT = (
    f"\nOptional guidance via agentx_discover. {DISCOVERY_GUIDANCE} "
    "Examples are not incident evidence."
)


def incident_tools(probe, *names):
    """Project only the named read-only capabilities and discovery from one MCP listing."""
    tools = {t["name"]: t for t in probe.tools()}
    discovery = {
        **tools["agentx_discover"],
        "description": f"Discover product scenarios. {DISCOVERY_GUIDANCE}",
    }
    return [discovery, *(tools[name] for name in names)]


def finite_float(token):
    number = float(token)
    if not math.isfinite(number):
        raise ValueError("Non-finite number")
    return number


def unique_object(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Duplicate field")
    return result


def decode(text):
    return json.loads(
        text,
        parse_constant=reject_constant,
        parse_float=finite_float,
        object_pairs_hook=unique_object,
    )


def parse_answer(text):
    """Accept an object alone or in one whole-response JSON fence."""
    if not isinstance(text, str):
        return {}, "parse_error"
    fence = re.fullmatch(r"\s*```(?:json)?\r?\n(.*)\r?\n```\s*", text, re.DOTALL)
    try:
        obj = decode(fence[1] if fence else text)
    except (ValueError, RecursionError):
        return {}, "parse_error"
    if not isinstance(obj, dict):
        return {}, "parse_error"
    return obj, "fenced_json" if fence else "exact_json"
