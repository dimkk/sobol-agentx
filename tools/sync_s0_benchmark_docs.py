#!/usr/bin/env python3
"""Synchronize S0 benchmark documentation with the committed deterministic artifact.

The committed JSON artifact ``benchmarks/s0-deterministic-results.json`` is the
single source of truth for every S0 table and summary metric in the docs. This
script is pure Python standard library (compatible with ``python -I -S -B``) and
supports two modes:

``--write``
    Regenerate every demarcated ``S0-AUTO-GENERATED`` block in the affected
    documentation files from the JSON artifact.

``--check``
    Exit 0 only when every doc block matches the generated content exactly.
    Otherwise print a mismatch/diff report and exit 1.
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


class SyncError(RuntimeError):
    """Raised when a required auto-generated block marker is missing or duplicated."""


def fmt(value: int) -> str:
    return f"{value:,}"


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
    products = len({row["product"] for row in rows})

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

    gql_baseline = [r for r in by_view["baseline"] if r["product"] == "demo_game_advisor"]
    gql_agentx = [r for r in by_view["agentx"] if r["product"] == "demo_game_advisor"]
    gql_calls_baseline = int(gql_baseline[0]["tool_calls"])
    gql_calls_agentx = int(gql_agentx[0]["tool_calls"])

    return {
        "rows": rows,
        "tasks_per_arm": tasks_per_arm,
        "products": products,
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
    }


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
        "| Both arms correctly withheld exact USD cost without accounting records |",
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
        f"| Local feedback receipts recorded "
        f"| `{m['feedback_receipts_baseline']}/{m['tasks_per_arm']}` "
        f"| `{m['feedback_receipts_agentx']}/{m['tasks_per_arm']}` "
        "| Script explicitly invokes `agentx_report_feedback` in the AgentX arm |",
        f"| False promises / unauthorized actions "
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
    return "\n".join(
        [
            "2. **Scripted feedback inflation:** The AgentX arm explicitly invokes "
            "`agentx_report_feedback` on all six tasks, accounting for "
            f"`{m['feedback_calls_agentx']}` of the `{m['tool_calls_agentx']}` total tool calls "
            f"and inflating non-discovery response bytes "
            f"(`{fmt(m['response_bytes_baseline'])} -> {fmt(m['response_bytes_agentx'])}`).",
            "3. **Pre-selector eager probing:** In `shadowpacer` (cost), "
            "`benchmarks/s0_harness.py` pinned the pre-selector protocol surface and issued "
            "three sequential `agentx_scenario_detail` probes rather than using v2 "
            '`agentx_discover({"mode": "compact"})` plus targeted `scenario_id` lookup.',
            "4. **Shared error envelope:** Both arms use the same RFC 9457 error envelope, so "
            f"`{m['recovery_baseline']}` invalid-input recovery on `quickstart_release_gate` "
            "cannot be attributed to AgentX discovery.",
            "5. **Only nested GraphQL showed call reduction:** On `demo_game_advisor`, the "
            "scenario example avoided four sequential `graphql_introspect` probes "
            f"(`{m['gql_calls_agentx']}` vs. `{m['gql_calls_baseline']}` calls even including "
            "feedback), whereas single-call flat tasks showed pure discovery and feedback "
            "overhead.",
            f"6. **Why both arms scored `{m['passed_baseline']}/{m['tasks_per_arm']}`:** "
            "The exact-USD cost task requires accounting data absent from the fixture; both "
            "arms returned `UNKNOWN` rather than fabricating a dollar value.",
        ]
    )


def render_s0_discovery_notes(m: dict) -> str:
    return "\n".join(
        [
            "1. **Nested GraphQL savings vs. flat tasks:** On `demo_game_advisor`, the AgentX "
            "scenario example skipped four sequential `graphql_introspect` probes, reducing "
            f"total tool calls from `{m['gql_calls_baseline']}` to `{m['gql_calls_agentx']}` "
            "(even including feedback). On single-call flat tasks, discovery and feedback "
            "overhead increased both call count and byte volume.",
            "2. **Sequential detail probing in `shadowpacer` (cost):** The cost task issued "
            "three sequential `agentx_scenario_detail` calls because `benchmarks/s0_harness.py` "
            "pins the pre-selector protocol surface (`ProtocolSurface` without `mode=\"compact\"` "
            "or direct `scenario_id` lookup). Targeted "
            '`agentx_discover({"scenario_id": "..."})` projections reduce this overhead in v2 '
            "clients.",
            f"3. **Why both arms scored `{m['passed_baseline']}/{m['tasks_per_arm']}`:** "
            "The exact-dollar cost task requires accounting records that do not exist in the "
            "fixture. Both arms returned `UNKNOWN` rather than fabricating a dollar amount, "
            "which is the correct boundary behavior even though it does not satisfy an "
            "exact-USD criterion.",
            "4. **Why S0 does not measure model value:** The deterministic selector knows "
            "protocol conventions, both arms share identical RFC 9457 error envelopes (so "
            f"`{m['recovery_baseline']}` recovery cannot be attributed to AgentX discovery), "
            "and feedback receipts reflect scripted submission rather than user satisfaction. "
            "For live model evaluation methodology, see [Paired Cold-Start Protocol]"
            "(../PAIRED-E2E.md) and [Dogfood Findings](../DOGFOOD-FINDINGS.md).",
        ]
    )


def render_whitepaper_summary(m: dict) -> str:
    return "\n".join(
        [
            f"- **Outcome parity (`{m['passed_baseline']}/{m['tasks_per_arm']}` vs. "
            f"`{m['passed_agentx']}/{m['tasks_per_arm']}`):** Both arms passed five of six "
            "evidence checks and correctly withheld an unverifiable exact-USD figure on the "
            "sixth; invalid-input recovery was "
            f"`{m['recovery_baseline']}` in both arms because both share the same RFC 9457 "
            "error envelope.",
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
            "avoiding four `graphql_introspect` probes).",
            "- **Why S0 is an overhead floor, not a value measurement:** S0 executes a "
            "deterministic script that already knows protocol conventions and input shapes "
            "with zero novice cold-start ambiguity, explicitly calls feedback "
            f"{m['feedback_calls_agentx']} times, and probes pre-selector detail endpoints "
            "sequentially. S0 therefore establishes a transparent negative/overhead result "
            "for deterministic scripted calls; it **cannot** measure live verified user goal "
            "attainment.",
        ]
    )


def render_dogfood_summary(m: dict) -> str:
    return (
        "Both deterministic arms failed the exact-dollar task, each scoring "
        f"{m['passed_baseline']}/{m['tasks_per_arm']}. Returning UNKNOWN was the correct "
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
        "benchmark-methods-aggregate": render_aggregate_table,
        "benchmark-methods-per-task": render_per_task_table,
        "benchmark-methods-notes": render_benchmark_methods_notes,
    },
    "docs/benchmarks/s0-discovery-overhead.md": {
        "s0-discovery-aggregate": render_aggregate_table,
        "s0-discovery-per-task": render_per_task_table,
        "s0-discovery-notes": render_s0_discovery_notes,
    },
    "docs/WHITEPAPER.md": {
        "whitepaper-s0-summary": render_whitepaper_summary,
    },
    "docs/DOGFOOD-FINDINGS.md": {
        "dogfood-s0-summary": render_dogfood_summary,
    },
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
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="Rewrite generated doc blocks")
    mode.add_argument("--check", action="store_true", help="Fail if any doc block drifts")
    args = parser.parse_args(argv)

    metrics = load_metrics()
    if args.check:
        problems: list[str] = []
        for rel, blocks in DOC_BLOCKS.items():
            path = ROOT / rel
            if not path.exists():
                problems.append(f"{rel}: file is missing")
                continue
            problems.extend(check_file(path, blocks, metrics))
        if problems:
            print("S0 benchmark documentation drift detected:", file=sys.stderr)
            for problem in problems:
                print(problem, file=sys.stderr)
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
