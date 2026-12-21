"""Exercise Explorer over loopback without site packages or optional parsers."""

import json
import os
import subprocess
import sys
import threading
from http.client import HTTPConnection
from pathlib import Path


def test_stdlib_builtin_sandboxes():
    subprocess.run(
        [sys.executable, "-I", "-S", "-B", __file__],
        check=True,
        timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def check_sandboxes():
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "src")]
    sys.modules["graphql"] = sys.modules["yaml"] = None
    for key in list(os.environ):
        if key.startswith("AGENTX_EXPLORER_"):
            del os.environ[key]
    from benchmarks.s0_harness import benchmark
    from playground.server import serve

    def request(path, body=None):
        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        try:
            headers = {"Content-Type": "application/json", "X-AgentX-Token": server.session_token}
            conn.request(
                "GET" if body is None else "POST",
                path,
                None if body is None else json.dumps(body),
                headers,
            )
            response = conn.getresponse()
            data = json.loads(response.read())
            assert response.status == 200, (path, body, response.status, data)
            return data
        finally:
            conn.close()

    artifact = root / "benchmarks" / "s0-deterministic-results.json"
    assert benchmark() == json.loads(artifact.read_text(encoding="utf-8"))

    with serve(port=0) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            assert len(server.registry) == 8 and "demo_game_advisor" in server.registry
            for key in server.registry:
                base = f"/api/products/{key}/"
                spec = request(base + "discover")["agentx"]
                assert spec["mode"] == "DETERMINISTIC_SANDBOX"
                assert spec["scenarios"]
                count = 0
                for story in spec["scenarios"]:
                    for field in ("examples", "counterexamples"):
                        for index in range(len(story[field])):
                            body = {
                                "scenario": story["id"],
                                "example": index,
                                "counter": field == "counterexamples",
                            }
                            report = request(base + "run", body)
                            assert report["mode"] == spec["mode"]
                            assert report["passed"], (key, body, report["checks"])
                            count += 1
                assert count
                if key == "demo_game_advisor":
                    rejected = request(
                        base + "run",
                        {
                            "scenario": "item_lookup",
                            "arguments": {"document": "{ skills { name } }"},
                        },
                    )
                    assert rejected["result"]["code"] == "E_GRAPHQL_VALIDATION_FAILED"
                print(key, 200, spec["mode"], count)
            assert request("/health")["degraded_products"] == 0
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    check_sandboxes()
