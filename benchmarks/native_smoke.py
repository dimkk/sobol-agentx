"""Exercise installed optional backends on synthetic inputs, with no network traffic."""

import json
from pathlib import Path

from playground.discovery import SANDBOX, factories
from playground.runner import run

from benchmarks._shadowpacer_protocol import build_app as protocol_app
from examples.adapters.backends import InstalledMatryoshka


def smoke():
    products = factories()
    products["shadowpacer"] = lambda: protocol_app(native=True)
    cases = {
        "matryoshka": ["inspect_evidence_story", "assign_role_story"],
        "shadowpacer": ["quota_window_story", "inspect_route_story", "cost_evidence_story"],
    }
    results = {}
    for key, stories in cases.items():
        app = (
            products[key](protocol_fixture=True, backend=InstalledMatryoshka())
            if key == "matryoshka"
            else products[key]()
        )
        for story in stories:
            report = run(app, story)
            if not report["passed"]:
                raise RuntimeError(f"Failed sandbox checks for {story}")
            data = report["result"]["data"]
            if data.get("backend") == "isolated fixture":
                raise RuntimeError("Install the optional package and set AGENTX_SANDBOX_CLI")
            results[story] = {"evidence": data, "checks": report["checks"]}
    return {"mode": SANDBOX, "results": results}


if __name__ == "__main__":
    path = Path(__file__).with_name("native-smoke.json")
    path.write_text(
        json.dumps(smoke(), indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
