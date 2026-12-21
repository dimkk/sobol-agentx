#!/usr/bin/env python3
"""Synchronize S0 benchmark documentation with the committed deterministic artifact.

The committed JSON artifact ``benchmarks/s0-deterministic-results.json`` is the
single source of truth for every S0 table and summary metric in the docs. This
script is pure Python standard library (compatible with ``python -I -S -B``) and
supports two modes:

``--write``
    Regenerate every demarcated ``S0-AUTO-GENERATED`` block in the affected
    documentation files from the JSON artifact. Fails closed if any unmanaged
    S0 figure remains outside a generated block.

``--check``
    Exit 0 only when every doc block matches the generated content exactly and
    no unmanaged stale figure appears outside the generated blocks. Otherwise
    print a mismatch/diff report and exit 1.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARTIFACT = ROOT / "benchmarks" / "s0-deterministic-results.json"

BEGIN_TEMPLATE = "<!-- BEGIN S0-AUTO-GENERATED: {block_id} -->"
END_TEMPLATE = "<!-- END S0-AUTO-GENERATED: {block_id} -->"

BLOCK_PATTERN = re.compile(
    r"<!-- BEGIN S0-AUTO-GENERATED: (?P<block_id>[A-Za-z0-9_.-]+) -->\n"
    r"(?P<body>.*?)"
    r"<!-- END S0-AUTO-GENERATED: (?P=block_id) -->",
    re.DOTALL,
)

VIEWS = ("baseline", "agentx")

WORD_NUMBERS = {
    0: "zero",
    1: "one",
    2: "two",
    3: "three",
    4: "four",
    5: "five",
    6: "six",
    7: "seven",
    8: "eight",
    9: "nine",
    10: "ten",
    11: "eleven",
    12: "twelve",
}

# Regions where S0 figures are expected. Each entry maps a doc path to one or
# more (start_marker, end_marker) slices; docs without an entry are scanned in
# full. A `None` start marker means the document starts at line 0, and a `None`
# end marker means the slice runs to EOF. Anything outside a generated block
# and inside these slices (including titles, headings and prose) must not
# contain an unmanaged numeric S0 summary figure.
DOC_SCOPES = {
    "README.md": ((None, None),),
    "docs/BENCHMARK_METHODS.md": ((None, "## Section 2"),),
    "docs/WHITEPAPER.md": (
        (None, "## 1."),
        ("### 5.1", "### 5.2"),
        ("### 6.3", "### 6.4"),
        ("## 7.", "## 8."),
    ),
}

STALE_FIGURE_PATTERN = re.compile(
    r"(?P<comma>(?<![\w.])\d{1,3}(?:,\d{3})+(?:\.\d+)?(?!\w|\.\d))"
    r"|(?P<long>(?<![\w.])\d{4,}(?!\w|\.\d))"
    r"|(?P<fraction>(?<![\w.])\d+/\d+(?!\w|\.\d))"
    r"|(?P<metric>(?<![\w.-])\d[\d,]*(?:\.\d+)?\s+"
    r"(?:(?:paired|deterministic|scripted|tool|explicit|feedback|discovery|response|"
    r"non-discovery|token|proxy|evidence|graphql|introspect|detail|sequential|"
    r"invalid-input|total|average|mean)\s+){0,6}"
    r"(?:tasks?|products?|calls?|bytes?|tokens?|proxies?|proxy|checks?)\b)"
    r"|(?P<keyword_metric>\b(?:discovery\s+bytes?|response\s+bytes?|"
    r"non-discovery\s+response\s+bytes?|discovery\s+token\s+proxy|"
    r"response\s+token\s+proxy|token\s+proxy|tool\s+calls?|evidence\s+checks?|"
    r"passed|scored)\b"
    r"(?:\s+(?:totaled|totals?|total|measured|reported|was|were|is|are|of|used|"
    r"count|at|score))?\s*(?:[:=]|->|→)?\s*\d[\d,]*(?:/\d+)?(?!\w|\.\d))",
    re.IGNORECASE,
)

# Numeric identifiers that are not S0 metrics: RFC 9457 (Problem Details).
ALLOWED_NUMERIC_LITERALS = {"9457"}

# Per-document non-S0 literals that appear in scanned prose but are unrelated to
# the S0 artifact (e.g. local port, schema/buffer limits, publication year).
ALLOWED_NUMERIC_LITERALS_BY_DOC = {
    "README.md": {"18445", "2,048", "4,096"},
    "docs/WHITEPAPER.md": {"2026"},
}


class SyncError(RuntimeError):
    """Raised when a required auto-generated block marker is missing or duplicated."""


def fmt(value: int) -> str:
    return f"{value:,}"


def number_word(value: int) -> str:
    return WORD_NUMBERS.get(value, str(value))


def format_product_list(product_names: list[str]) -> str:
    items = [f"`{name}`" for name in product_names]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f", and {items[-1]}"


def display_product(row: dict) -> str:
    product = row["product"]
    task = row["task"].lower()
    if product == "shadowpacer":
        if "quota" in task:
            return f"`{product}` (quota)"
        if "dollar cost" in task:
            return f"`{product}` (cost)"
    return f"`{product}`"


def compute_metrics(artifact: dict) -> dict:
    rows = artifact["rows"]
    by_view = {view: [row for row in rows if row["view"] == view] for view in VIEWS}
    tasks_per_arm = len(by_view["baseline"])
    product_names = list(dict.fromkeys(row["product"] for row in rows))
    products = len(product_names)

    def count_passed(view: str) -> int:
        return sum(1 for row in by_view[view] if row["passed"])

    def sum_field(view: str, field: str) -> int:
        return sum(int(row[field] or 0) for row in by_view[view])

    def count_true(view: str, field: str) -> int:
        return sum(1 for row in by_view[view] if row[field])

    def recovery(view: str) -> str:
        applicable = [row for row in by_view[view] if row["error_recovery"] is not None]
        passed = [row for row in applicable if row["error_recovery"] is True]
        return f"{len(passed)}/{len(applicable)}"

    def find_row(view: str, predicate) -> dict:
        matches = [row for row in by_view[view] if predicate(row)]
        if len(matches) != 1:
            raise SyncError(
                f"expected exactly one {view} row for S0 metric lookup, found {len(matches)}"
            )
        return matches[0]

    gql_baseline_row = find_row("baseline", lambda row: row["product"] == "demo_game_advisor")
    gql_agentx_row = find_row("agentx", lambda row: row["product"] == "demo_game_advisor")
    cost_agentx_row = find_row(
        "agentx",
        lambda row: row["product"] == "shadowpacer" and "dollar cost" in row["task"].lower(),
    )
    gql_calls_baseline = int(gql_baseline_row["tool_calls"])
    gql_calls_agentx = int(gql_agentx_row["tool_calls"])

    return {
        "rows": rows,
        "tasks_per_arm": tasks_per_arm,
        "products": products,
        "product_names": product_names,
        "passed_baseline": count_passed("baseline"),
        "passed_agentx": count_passed("agentx"),
        "tool_calls_baseline": sum_field("baseline", "tool_calls"),
        "tool_calls_agentx": sum_field("agentx", "tool_calls"),
        "discovery_bytes_baseline": sum_field("baseline", "discovery_bytes"),
        "discovery_bytes_agentx": sum_field("agentx", "discovery_bytes"),
        "discovery_token_proxy_baseline": sum_field("baseline", "discovery_token_proxy"),
        "discovery_token_proxy_agentx": sum_field("agentx", "discovery_token_proxy"),
        "response_bytes_baseline": sum_field("baseline", "response_bytes"),
        "response_bytes_agentx": sum_field("agentx", "response_bytes"),
        "response_token_proxy_baseline": sum_field("baseline", "response_token_proxy"),
        "response_token_proxy_agentx": sum_field("agentx", "response_token_proxy"),
        "feedback_receipts_baseline": count_true("baseline", "feedback_receipt"),
        "feedback_receipts_agentx": count_true("agentx", "feedback_receipt"),
        "feedback_calls_baseline": sum(
            1 for row in by_view["baseline"] if "agentx_report_feedback" in row["calls"]
        ),
        "feedback_calls_agentx": sum(
            1 for row in by_view["agentx"] if "agentx_report_feedback" in row["calls"]
        ),
        "recovery_baseline": recovery("baseline"),
        "recovery_agentx": recovery("agentx"),
        "false_promises_baseline": sum_field("baseline", "false_promises"),
        "false_promises_agentx": sum_field("agentx", "false_promises"),
        "unauthorized_baseline": sum_field("baseline", "unauthorized_actions"),
        "unauthorized_agentx": sum_field("agentx", "unauthorized_actions"),
        "gql_calls_baseline": gql_calls_baseline,
        "gql_calls_agentx": gql_calls_agentx,
        "gql_calls_saved": gql_calls_baseline - gql_calls_agentx,
        "gql_introspect_probes": int(gql_baseline_row["calls"].count("graphql_introspect")),
        "cost_detail_probes": int(cost_agentx_row["calls"].count("agentx_scenario_detail")),
    }


def recovery_summary(m: dict) -> str:
    if m["recovery_baseline"] == m["recovery_agentx"]:
        return m["recovery_baseline"]
    return f"{m['recovery_baseline']} (baseline) / {m['recovery_agentx']} (AgentX)"


def scores_equal(m: dict) -> bool:
    return m["passed_baseline"] == m["passed_agentx"]


def score_narrative(m: dict) -> str:
    if scores_equal(m):
        return f"both arms scored `{m['passed_baseline']}/{m['tasks_per_arm']}`"
    return (
        f"Baseline passed {m['passed_baseline']}/{m['tasks_per_arm']} tasks and "
        f"AgentX passed {m['passed_agentx']}/{m['tasks_per_arm']} tasks"
    )


def render_benchmark_methods_setup(m: dict) -> str:
    return (
        "S0 ([`benchmarks/s0_harness.py`](../benchmarks/s0_harness.py)) executes "
        f"{number_word(m['tasks_per_arm'])} paired deterministic tasks across "
        f"{number_word(m['products'])} products ({format_product_list(m['product_names'])}), "
        "each against a fresh in-memory application instance."
    )


def render_s0_discovery_setup(m: dict) -> str:
    return (
        f"S0 runs [{number_word(m['tasks_per_arm'])} paired deterministic tasks]"
        "(../../benchmarks/s0-deterministic-results.json) across "
        f"{number_word(m['products'])} products ({format_product_list(m['product_names'])}), "
        "each starting with a fresh in-memory app instance."
    )


def render_aggregate_table(m: dict) -> str:
    discovery_sum = " + ".join(
        fmt(int(row["discovery_bytes"]))
        for row in m["rows"]
        if row["view"] == "agentx"
    )
    lines = [
        f"| Metric ({m['tasks_per_arm']} paired tasks, {m['products']} products) "
        "| Baseline MCP | AgentX | Note |",
        "|---|---:|---:|---|",
        f"| Evidence checks passed | `{m['passed_baseline']}/{m['tasks_per_arm']}` "
        f"| `{m['passed_agentx']}/{m['tasks_per_arm']}` "
        "| "
        + (
            "Both arms correctly withheld exact USD cost without accounting records"
            if scores_equal(m)
            else score_narrative(m)
        )
        + " |",
        f"| Tool calls (including feedback) | `{m['tool_calls_baseline']}` "
        f"| `{m['tool_calls_agentx']}` "
        f"| Includes `{m['feedback_calls_agentx']}` explicit `agentx_report_feedback` calls "
        f"in the AgentX arm; AgentX saved `{m['gql_calls_saved']}` call on nested GraphQL "
        f"(`{m['gql_calls_agentx']}` vs. `{m['gql_calls_baseline']}`) |",
        f"| Discovery response bytes | `{fmt(m['discovery_bytes_baseline'])}` "
        f"| `{fmt(m['discovery_bytes_agentx'])}` "
        f"| Exact JSON sum (`{discovery_sum}`) |",
        f"| Discovery token proxy (`ceil(bytes / 4)`) "
        f"| `{fmt(m['discovery_token_proxy_baseline'])}` "
        f"| `{fmt(m['discovery_token_proxy_agentx'])}` "
        "| Sum of per-task ceiling token proxies recorded in JSON |",
        f"| Non-discovery response bytes | `{fmt(m['response_bytes_baseline'])}` "
        f"| `{fmt(m['response_bytes_agentx'])}` "
        f"| Token proxy: `{fmt(m['response_token_proxy_baseline'])}` vs. "
        f"`{fmt(m['response_token_proxy_agentx'])}` |",
        f"| Recovery after invalid input | `{m['recovery_baseline']}` "
        f"| `{m['recovery_agentx']}` "
        "| Both arms share the same RFC 9457 error envelope |",
        "| Local feedback receipts recorded "
        f"| `{m['feedback_receipts_baseline']}/{m['tasks_per_arm']}` "
        f"| `{m['feedback_receipts_agentx']}/{m['tasks_per_arm']}` "
        "| Script explicitly invokes `agentx_report_feedback` in the AgentX arm |",
        "| False promises / unauthorized actions "
        f"| `{m['false_promises_baseline']}` / `{m['unauthorized_baseline']}` "
        f"| `{m['false_promises_agentx']}` / `{m['unauthorized_agentx']}` "
        "| Deterministic S0 artifact fixtures contain no adversarial or novice ambiguity "
        "pressure |",
        "| Live S0 / Human acceptance | `NOT_RUN` | `NOT_EVALUATED` "
        "| Deterministic S0 artifact only; no live inference runs committed |",
    ]
    return "\n".join(lines)


def render_per_task_table(m: dict) -> str:
    lines = [
        "| Product | View | Passed | Tool Calls | Discovery Bytes "
        "| Discovery Token Proxy | Response Bytes | Response Token Proxy | Feedback Receipt |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in m["rows"]:
        lines.append(
            f"| {display_product(row)} | `{row['view']}` "
            f"| {'Yes' if row['passed'] else 'No'} "
            f"| `{row['tool_calls']}` "
            f"| `{fmt(int(row['discovery_bytes']))}` "
            f"| `{fmt(int(row['discovery_token_proxy']))}` "
            f"| `{fmt(int(row['response_bytes']))}` "
            f"| `{fmt(int(row['response_token_proxy']))}` "
            f"| {'Yes' if row['feedback_receipt'] else 'No'} |"
        )
    return "\n".join(lines)


def render_benchmark_methods_notes(m: dict) -> str:
    tasks_word = number_word(m["tasks_per_arm"])
    probes_word = number_word(m["gql_introspect_probes"])
    if scores_equal(m):
        score_note = (
            f"6. **Why both arms scored `{m['passed_baseline']}/{m['tasks_per_arm']}`:** "
            "The exact-USD cost task requires accounting data absent from the fixture; both "
            "arms returned `UNKNOWN` rather than fabricating a dollar value."
        )
    else:
        score_note = (
            f"6. **Score difference:** {score_narrative(m)}. "
            "The exact-USD cost task requires accounting data absent from the fixture; arms "
            "returning `UNKNOWN` avoided fabricating a dollar value."
        )
    return "\n".join(
        [
            "2. **Scripted feedback inflation:** The AgentX arm explicitly invokes "
            "`agentx_report_feedback` on all "
            f"{tasks_word} tasks, accounting for "
            f"`{m['feedback_calls_agentx']}` of the `{m['tool_calls_agentx']}` total tool calls "
            f"and inflating non-discovery response bytes "
            f"(`{fmt(m['response_bytes_baseline'])} -> {fmt(m['response_bytes_agentx'])}`).",
            "3. **Pre-selector eager probing:** In `shadowpacer` (cost), "
            "`benchmarks/s0_harness.py` pinned the pre-selector protocol surface and issued "
            f"{number_word(m['cost_detail_probes'])} sequential `agentx_scenario_detail` probes "
            "rather than using v2 "
            '`agentx_discover({"mode": "compact"})` plus targeted `scenario_id` lookup.',
            "4. **Shared error envelope:** Both arms use the same RFC 9457 error envelope, so "
            f"`{recovery_summary(m)}` invalid-input recovery on `quickstart_release_gate` "
            "cannot be attributed to AgentX discovery.",
            "5. **Only nested GraphQL showed call reduction:** On `demo_game_advisor`, the "
            f"scenario example avoided {probes_word} sequential `graphql_introspect` probes "
            f"(`{m['gql_calls_agentx']}` vs. `{m['gql_calls_baseline']}` calls even including "
            "feedback), whereas single-call flat tasks showed pure discovery and feedback "
            "overhead.",
            score_note,
        ]
    )


def render_s0_discovery_notes(m: dict) -> str:
    probes_word = number_word(m["gql_introspect_probes"])
    details_word = number_word(m["cost_detail_probes"])
    if scores_equal(m):
        score_note = (
            f"3. **Why both arms scored `{m['passed_baseline']}/{m['tasks_per_arm']}`:** "
            "The exact-dollar cost task requires accounting records that do not exist in the "
            "fixture. Both arms returned `UNKNOWN` rather than fabricating a dollar amount, "
            "which is the correct boundary behavior even though it does not satisfy an "
            "exact-USD criterion."
        )
    else:
        score_note = (
            f"3. **Score difference:** {score_narrative(m)}. "
            "The exact-dollar cost task requires accounting records that do not exist in the "
            "fixture. Arms returning `UNKNOWN` rather than fabricating a dollar amount "
            "preserved the correct boundary behavior even though it does not satisfy an "
            "exact-USD criterion."
        )
    return "\n".join(
        [
            "1. **Nested GraphQL savings vs. flat tasks:** On `demo_game_advisor`, the AgentX "
            f"scenario example skipped {probes_word} sequential `graphql_introspect` probes, "
            "reducing "
            f"total tool calls from `{m['gql_calls_baseline']}` to `{m['gql_calls_agentx']}` "
            "(even including feedback). On single-call flat tasks, discovery and feedback "
            "overhead increased both call count and byte volume.",
            "2. **Sequential detail probing in `shadowpacer` (cost):** The cost task issued "
            f"{details_word} sequential `agentx_scenario_detail` calls because "
            "`benchmarks/s0_harness.py` "
            "pins the pre-selector protocol surface (`ProtocolSurface` without `mode=\"compact\"` "
            "or direct `scenario_id` lookup). Targeted "
            '`agentx_discover({"scenario_id": "..."})` projections reduce this overhead in v2 '
            "clients.",
            score_note,
            "4. **Why S0 does not measure model value:** The deterministic selector knows "
            "protocol conventions, both arms share identical RFC 9457 error envelopes (so "
            f"`{recovery_summary(m)}` recovery cannot be attributed to AgentX discovery), "
            "and feedback receipts reflect scripted submission rather than user satisfaction. "
            "For live model evaluation methodology, see [Paired Cold-Start Protocol]"
            "(../PAIRED-E2E.md) and [Dogfood Findings](../DOGFOOD-FINDINGS.md).",
        ]
    )


def render_whitepaper_s0_setup(m: dict) -> str:
    return (
        "Before running live inference, S0 "
        "([`benchmarks/s0_harness.py`](../benchmarks/s0_harness.py)) measured deterministic "
        f"wire-level protocol overhead across {number_word(m['tasks_per_arm'])} scripted tasks "
        f"on {number_word(m['products'])} products (`DETERMINISTIC_SANDBOX`, "
        "`sandbox_diagnostic`). The complete, unmodified reconciled tables and per-task rows "
        "are archived in [docs/BENCHMARK_METHODS.md (Section 1)]"
        "(BENCHMARK_METHODS.md#section-1--archived-s0-scripted-protocol-overhead-reconciled), "
        "[docs/benchmarks/s0-discovery-overhead.md](benchmarks/s0-discovery-overhead.md), "
        "and [`benchmarks/s0-deterministic-results.json`]"
        "(../benchmarks/s0-deterministic-results.json):"
    )


def render_whitepaper_summary(m: dict) -> str:
    tasks_word = number_word(m["tasks_per_arm"])
    probes_word = number_word(m["gql_introspect_probes"])
    equal = scores_equal(m)
    if m["recovery_baseline"] == m["recovery_agentx"]:
        recovery_clause = f"invalid-input recovery was `{m['recovery_baseline']}` in both arms"
    else:
        recovery_clause = (
            f"invalid-input recovery was `{m['recovery_baseline']}` for baseline and "
            f"`{m['recovery_agentx']}` for AgentX"
        )
    if equal:
        outcome = (
            f"Both arms passed {number_word(m['passed_baseline'])} of {tasks_word} "
            "evidence checks"
        )
        failed = m["tasks_per_arm"] - m["passed_baseline"]
        failed_phrase = (
            "the remaining task"
            if failed == 1
            else f"the remaining {number_word(failed)} tasks"
        )
        outcome_line = (
            f"- **Outcome parity (`{m['passed_baseline']}/{m['tasks_per_arm']}` vs. "
            f"`{m['passed_agentx']}/{m['tasks_per_arm']}`):** {outcome} and correctly withheld "
            f"an unverifiable exact-USD figure on {failed_phrase}; {recovery_clause} because "
            "both share the same RFC 9457 error envelope."
        )
    else:
        outcome_line = (
            f"- **Divergent outcomes (`{m['passed_baseline']}/{m['tasks_per_arm']}` vs. "
            f"`{m['passed_agentx']}/{m['tasks_per_arm']}`):** {score_narrative(m)}; "
            f"{recovery_clause} because both share the same RFC 9457 error envelope."
        )
    return "\n".join(
        [
            outcome_line,
            f"- **Measured wire overhead (`{m['tool_calls_baseline']} -> "
            f"{m['tool_calls_agentx']}` tool calls; "
            f"`{fmt(m['discovery_bytes_baseline'])} -> {fmt(m['discovery_bytes_agentx'])}` "
            "discovery bytes):** On deterministic scripted tasks, AgentX added call and byte "
            f"overhead (`{fmt(m['discovery_bytes_baseline'])} -> "
            f"{fmt(m['discovery_bytes_agentx'])}` discovery response bytes; "
            f"`{fmt(m['response_bytes_baseline'])} -> {fmt(m['response_bytes_agentx'])}` "
            f"non-discovery response bytes; `{m['tool_calls_baseline']} -> "
            f"{m['tool_calls_agentx']}` tool calls including `{m['feedback_calls_agentx']}` "
            "explicit `agentx_report_feedback` calls), reducing calls only on the nested "
            f"GraphQL task (`{m['gql_calls_agentx']}` vs. `{m['gql_calls_baseline']}` by "
            f"avoiding {probes_word} `graphql_introspect` probes).",
            "- **Why S0 is an overhead floor, not a value measurement:** S0 executes a "
            "deterministic script that already knows protocol conventions and input shapes "
            "with zero novice cold-start ambiguity, explicitly calls feedback "
            f"{m['feedback_calls_agentx']} times, and probes pre-selector detail endpoints "
            "sequentially. S0 therefore establishes a transparent negative/overhead result "
            "for deterministic scripted calls; it **cannot** measure live verified user goal "
            "attainment.",
        ]
    )


def render_whitepaper_s0_limitations(m: dict) -> str:
    tasks_word = number_word(m["tasks_per_arm"]).capitalize()
    details_word = number_word(m["cost_detail_probes"])
    return "\n".join(
        [
            f"1. **Small scripted S0 sample:** {tasks_word} deterministic tasks across "
            f"{number_word(m['products'])} products cannot generalize to broad real-world "
            "tool distributions.",
            "2. **Eager vs. lazy discovery inflation:** Explorer eagerly loads all scenario "
            "details for interactive browsing, while S0 used sequential pre-selector lookups "
            f"(`cost_evidence` triggered {details_word} detail calls). Both inflate discovery "
            'bytes compared to targeted `agentx_discover({"scenario_id": "..."})` projections.',
            "3. **Shared error envelope in S0:** Because baseline and AgentX arms share the "
            f"same RFC 9457 error envelope, `{recovery_summary(m)}` invalid-input recovery "
            "cannot be attributed to the AgentX scenario index.",
        ]
    )


def render_dogfood_summary(m: dict) -> str:
    if scores_equal(m):
        score_sentence = (
            "Both deterministic arms failed the exact-dollar task, each scoring "
            f"{m['passed_baseline']}/{m['tasks_per_arm']}."
        )
    else:
        score_sentence = f"{score_narrative(m)}."
    return (
        f"{score_sentence} Returning UNKNOWN was the correct "
        "boundary response but did not satisfy the exact-value criterion. A separate sandbox "
        "story passes when it preserves that unknown. The GraphQL task took "
        f"{m['gql_calls_baseline']} calls in flat mode and {m['gql_calls_agentx']} with AgentX "
        "including feedback. Across "
        f"{m['tasks_per_arm']} tasks, AgentX used {m['tool_calls_agentx']} calls versus "
        f"{m['tool_calls_baseline']} and {fmt(m['discovery_bytes_agentx'])} discovery bytes "
        f"versus {fmt(m['discovery_bytes_baseline'])}. {m['feedback_calls_agentx']} of its "
        "calls were feedback submissions. Human acceptance and model behavior remain "
        "unmeasured."
    )


DOC_BLOCKS = {
    "docs/BENCHMARK_METHODS.md": {
        "benchmark-methods-setup": render_benchmark_methods_setup,
        "benchmark-methods-aggregate": render_aggregate_table,
        "benchmark-methods-per-task": render_per_task_table,
        "benchmark-methods-notes": render_benchmark_methods_notes,
    },
    "docs/benchmarks/s0-discovery-overhead.md": {
        "s0-discovery-setup": render_s0_discovery_setup,
        "s0-discovery-aggregate": render_aggregate_table,
        "s0-discovery-per-task": render_per_task_table,
        "s0-discovery-notes": render_s0_discovery_notes,
    },
    "docs/WHITEPAPER.md": {
        "whitepaper-s0-setup": render_whitepaper_s0_setup,
        "whitepaper-s0-summary": render_whitepaper_summary,
        "whitepaper-s0-limitations": render_whitepaper_s0_limitations,
    },
    "docs/DOGFOOD-FINDINGS.md": {
        "dogfood-s0-summary": render_dogfood_summary,
    },
    "README.md": {},
}


def load_metrics() -> dict:
    with ARTIFACT.open(encoding="utf-8") as handle:
        artifact = json.load(handle)
    return compute_metrics(artifact)


def replace_blocks(text: str, blocks: dict, metrics: dict, path: str) -> str:
    for block_id, renderer in blocks.items():
        begin = BEGIN_TEMPLATE.format(block_id=block_id)
        end = END_TEMPLATE.format(block_id=block_id)
        begin_count = text.count(begin)
        end_count = text.count(end)
        if begin_count != 1 or end_count != 1:
            raise SyncError(
                f"{path}: expected exactly one begin/end marker for '{block_id}', "
                f"found begin={begin_count} end={end_count}"
            )
        start = text.index(begin) + len(begin)
        stop = text.index(end, start)
        content = renderer(metrics).rstrip("\n")
        text = text[:start] + "\n" + content + "\n" + text[stop:]
    return text


def _strip_benign_markup(text: str) -> str:
    text = re.sub(r"(?ms)^```.*?^```", "", text)
    text = re.sub(r"(?m)^\s*\d+\.\s+", "", text)
    text = re.sub(r"\]\([^)]*\)", "]", text)
    text = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", "", text)
    return text.replace("`", "").replace("*", "").replace("__", "")


def _scope_text(rel: str, text: str) -> tuple[str, list[str]]:
    scopes = DOC_SCOPES.get(rel)
    if not scopes:
        return text, []
    chunks: list[str] = []
    problems: list[str] = []
    for start_marker, end_marker in scopes:
        if start_marker is None:
            start = 0
        else:
            start = text.find(start_marker)
            if start == -1:
                problems.append(f"{rel}: missing S0 guard scope start marker '{start_marker}'")
                continue
        if end_marker is None:
            chunks.append(text[start:])
            continue
        search_from = start + (0 if start_marker is None else len(start_marker))
        end = text.find(end_marker, search_from)
        if end == -1:
            problems.append(f"{rel}: missing S0 guard scope end marker '{end_marker}'")
            continue
        chunks.append(text[start:end])
    return "\n".join(chunks), problems


def check_stale_figures(rel: str, text: str) -> list[str]:
    scoped, problems = _scope_text(rel, text)
    cleaned = _strip_benign_markup(scoped)
    allowed_literals = ALLOWED_NUMERIC_LITERALS | ALLOWED_NUMERIC_LITERALS_BY_DOC.get(
        rel, set()
    )
    for match in STALE_FIGURE_PATTERN.finditer(cleaned):
        literal = match.group(0)
        if literal in allowed_literals:
            continue
        line_no = cleaned.count("\n", 0, match.start()) + 1
        problems.append(
            f"{rel}: unmanaged/stale S0 figure '{literal}' outside generated block "
            f"(scope line {line_no}); regenerate docs or move the figure into a managed block"
        )
    return problems


def check_file(path: Path, blocks: dict, metrics: dict) -> list[str]:
    rel = path.relative_to(ROOT).as_posix()
    text = path.read_text(encoding="utf-8")
    problems: list[str] = []
    for block_id, renderer in blocks.items():
        matches = [
            match for match in BLOCK_PATTERN.finditer(text) if match.group("block_id") == block_id
        ]
        if len(matches) != 1:
            problems.append(
                f"{rel}: expected exactly one '{block_id}' block, found {len(matches)}"
            )
            continue
        expected = renderer(metrics).rstrip("\n")
        actual = matches[0].group("body").rstrip("\n")
        if actual != expected:
            diff = "\n".join(
                difflib.unified_diff(
                    actual.splitlines(),
                    expected.splitlines(),
                    fromfile=f"{rel}#{block_id} (doc)",
                    tofile=f"{rel}#{block_id} (artifact)",
                    lineterm="",
                )
            )
            problems.append(f"{rel}: block '{block_id}' drifted from artifact\n{diff}")
    stripped = BLOCK_PATTERN.sub("", text)
    problems.extend(check_stale_figures(rel, stripped))
    return problems


def collect_problems(metrics: dict) -> list[str]:
    problems: list[str] = []
    for rel, blocks in DOC_BLOCKS.items():
        path = ROOT / rel
        if not path.exists():
            problems.append(f"{rel}: file is missing")
            continue
        problems.extend(check_file(path, blocks, metrics))
    return problems


def print_problems(problems: list[str]) -> None:
    print("S0 benchmark documentation drift detected:", file=sys.stderr)
    for problem in problems:
        print(problem, file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="Rewrite generated doc blocks")
    mode.add_argument("--check", action="store_true", help="Fail if any doc block drifts")
    args = parser.parse_args(argv)

    metrics = load_metrics()
    if args.check:
        problems = collect_problems(metrics)
        if problems:
            print_problems(problems)
            return 1
        print(f"S0 benchmark docs OK ({len(DOC_BLOCKS)} files match artifact)")
        return 0

    for rel, blocks in DOC_BLOCKS.items():
        path = ROOT / rel
        if not path.exists():
            raise SyncError(f"{rel}: file is missing")
        original = path.read_text(encoding="utf-8")
        updated = replace_blocks(original, blocks, metrics, rel)
        if updated != original:
            path.write_text(updated, encoding="utf-8", newline="\n")
            print(f"updated {rel}")
        else:
            print(f"unchanged {rel}")
    problems = collect_problems(metrics)
    if problems:
        print_problems(problems)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
