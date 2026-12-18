"""Replay each example on a fresh instance. Discard wall time and ephemeral identifiers."""

import json
import re

from .discovery import ROOT, discover, factories, size
from .runner import run
from .server import products, results


def snapshot(result):
    ids = {}

    def replace(match):
        value = match[0]
        if value not in ids:
            ids[value] = match[1] + str(len(ids) + 1).zfill(len(value) - len(match[1]))
        return ids[value]

    record = json.loads(
        re.sub(r"\b(plan_|idem_|rcpt_|corr_)[a-f0-9]{16,32}\b", replace, json.dumps(result))
    )
    record["mode"] = "RECORDED_REPLAY"
    if "lifecycle" in record["result"]:
        record["result"]["lifecycle"]["budget"]["elapsed_s"] = None
    for step in record["trace"]:
        step["duration_ms"] = None
        budget = (
            step["response"].get("lifecycle", {}).get("budget")
            if isinstance(step["response"], dict)
            else None
        )
        if budget:
            budget["elapsed_s"] = None
        step["response_bytes"] = size(step["response"])
        step["token_proxy"] = (step["response_bytes"] + step["request_bytes"] + 3) // 4
    return record


def export(folder=ROOT / "docs/site", registry=None):
    registry = registry or factories()
    bundle = {"products": products(registry), "specs": {}, "runs": {}, "s0": results()}
    for product in bundle["products"]:
        product["mode"] = "RECORDED_REPLAY"
        key = product["id"]
        make = registry[key]
        specs = bundle["specs"][key] = {}
        for view in ("agentx", "baseline"):
            spec = specs[view] = discover(make(), view)
            spec["mode"] = "RECORDED_REPLAY"
            for story in spec["scenarios"]:
                for group in ("examples", "counterexamples"):
                    for i, _ in enumerate(story.get(group, [])):
                        slug = f"{key}/{view}/{story['id']}/{group}/{i}"
                        bundle["runs"][slug] = snapshot(
                            run(make(), story["id"], view, i, group == "counterexamples")
                        )
    folder.mkdir(parents=True, exist_ok=True)
    html = (ROOT / "playground/static/index.html").read_text(encoding="utf-8")
    (folder / "index.html").write_text(
        html.replace('data-replay="no"', 'data-replay="yes"'), encoding="utf-8", newline="\n"
    )
    (folder / "bundle.json").write_text(
        json.dumps(bundle, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
        newline="\n",
    )


if __name__ == "__main__":
    export()
