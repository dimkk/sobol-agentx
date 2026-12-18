"""Offline bridge checks plus explicitly enabled native integration cases."""

import json
import os
import secrets
import socket
import subprocess
import threading
import time
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from benchmarks._shadowpacer_protocol import PROFILE
from playground.discovery import SANDBOX, Probe, discover, factories
from playground.runner import run

from examples.adapters import backends
from examples.adapters.backends import InstalledMatryoshka, LoopbackShadowPacer, backend_factory
from examples.adapters.matryoshka_immunity import RULES

EXAM = "run_quick_self_exam"
ROUTE = "explain_route"


def test_package_never_implicit(monkeypatch):
    def missing(name):
        calls.append(name)
        raise ImportError("private detail")

    calls = []
    monkeypatch.setattr(backends, "import_module", missing)
    default = factories()["matryoshka"]()
    assert discover(default)["mode"] == SANDBOX
    assert run(default, EXAM)["passed"] and not calls
    make = backend_factory("matryoshka", InstalledMatryoshka())
    report = run(make(), EXAM)
    assert not report["passed"] and report["mode"] == "PACKAGE_REHEARSAL"
    assert report["result"]["ok"] is False
    assert report["result"]["code"] == "BACKEND_UNAVAILABLE"
    assert "private detail" not in str(report)
    assert calls == ["matryoshka.immunity"]


@pytest.mark.parametrize(
    "url",
    [
        "https://example.invalid:443",
        "http://192.0.2.1:8080",
        "http://localhost.example:1",
        "http://localhost@external:1",
        "http://[::1]:1/other",
        "http://127.0.0.1:0",
        "http://127.0.0.1:65536",
        "http://localhost:1#x",
        "http://localhost:1?next=x",
        "http://local\nhost:1",
        "http://127.1:1",
        "file:///localhost:1",
        "http://[::1%25zone]:1",
    ],
)
def test_control_rejects_non_loopback_and_ambiguous_origins(url):
    with pytest.raises(ValueError):
        LoopbackShadowPacer(url, token="fixture")


def test_pacer_telemetry_read_only():
    calls = []
    snapshot = {"read_only": True, "windows": [{"remaining": 0.5}]}
    body = json.dumps(snapshot).encode()
    status = 200

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            calls.append(
                (self.path, self.headers.get("Authorization"), self.headers.get("Content-Length"))
            )
            self.send_response(status)
            if status == 307:
                self.send_header("Location", "/other")
            self.end_headers()
            self.wfile.write(body)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        token = secrets.token_hex()
        backend = LoopbackShadowPacer(origin, token=token)
        anonymous = LoopbackShadowPacer(origin)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            assert anonymous.read("harness_status", {}) == backends.unavailable()
            assert backend.read("pacer_telemetry", {}) == backends.unavailable()
            assert anonymous.pacer_telemetry() == backend.pacer_telemetry() == snapshot
            path = "/v1/control/pacer/telemetry"
            assert calls == [(path, None, None), (path, "Bearer " + token, None)]
            for invalid in (
                b"[]",
                b"null",
                b"{",
                b'{"error":"denied"}',
                b'{"n":1,"n":2}',
                b'{"n":NaN}',
                b'{"n":1e999}',
                b"{}" + b" " * 262143,
            ):
                body = invalid
                assert backend.pacer_telemetry() == backends.unavailable()
            status, body = 307, b"{}"
            calls.clear()
            assert backend.pacer_telemetry() == backends.unavailable()
            assert calls == [(path, "Bearer " + token, None)]
        finally:
            server.shutdown()
            thread.join()


def test_read_projection_no_redirect_no_fallback():
    calls = []
    token = secrets.token_hex()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            calls.append(
                (
                    self.path,
                    self.headers["Authorization"],
                    json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
                )
            )
            if len(calls) == 1:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(
                    json.dumps(
                        dict(model_calls=0, zero_substitution=True, selected_connection_id=token)
                    ).encode()
                )
            else:
                self.send_response(307)
                self.send_header("Location", "/other")
                self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        backend = LoopbackShadowPacer(f"http://localhost:{server.server_port}", token=token)
        app = backend_factory("shadowpacer", backend)()
        probe = Probe(app)
        assert discover(app)["mode"] == "CONTROL_READ_ONLY" and not calls
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            assert probe.call(ROUTE, {"model": "demo"})["data"] == dict(
                backend="control", model_calls=0, zero_substitution=True, selected=True
            )
            for failure in (
                probe.call("quota_forecast", {}),
                probe.call("ledger_doctor", {}),
                probe.call(ROUTE, {"grade": "LOW", "throttled": True}),
            ):
                assert failure["ok"] is False and failure["code"] == "BACKEND_UNAVAILABLE"
            assert token not in str(probe.trace)
            assert calls == [
                ("/v1/control/" + name, "Bearer " + token, args)
                for name, args in [("explain-route", {"model": "demo"}), ("forecast", {})]
            ]
        finally:
            server.shutdown()
            thread.join()
    assert backend.read("quota_forecast", {}) == backends.unavailable()


if os.environ.get("AGENTX_TEST_PACKAGE") == "1":

    def test_installed_package_parity():
        app = backend_factory("matryoshka", InstalledMatryoshka())()
        names = {"add_immune_rule", "add_immune_response", "assign_task_and_receive_report", EXAM}
        seen = set()
        for story in discover(app)["scenarios"]:
            if story["id"] in names:
                for i, example in enumerate(story["examples"]):
                    if example["input"]["tool"] != story["id"]:
                        continue
                    report = run(app, story["id"], example=i)
                    assert report["passed"] and report["result"]["data"]["native"]
                    seen.add(story["id"])
        assert seen == names
        for rule, (event, verdict, _) in RULES.items():
            args = dict(matryoshka="advisor", rule=rule, event=event, response="return_for_rework")
            native = Probe(app).call("add_immune_response", args)["data"]["native"]
            assert native == dict(rule=rule, matched=True, verdict="would-" + verdict)


if os.environ.get("AGENTX_TEST_CONTROL_CLI"):

    def test_isolated_control_api(tmp_path):
        profile = deepcopy(PROFILE)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            address = "127.0.0.1:" + str(sock.getsockname()[1])
        profile["server"].update(listen=address, control_auth_ref="env://CONTROL")
        path = tmp_path / "profile.json"
        path.write_text(json.dumps(profile), encoding="utf-8")
        env = {k: os.environ[k] for k in ("SystemRoot", "TEMP", "TMP") if k in os.environ}
        env.update(FIXTURE=secrets.token_hex(), CONTROL=secrets.token_hex())
        bridge = LoopbackShadowPacer("http://" + address, token=env["CONTROL"])
        with subprocess.Popen(
            [os.environ["AGENTX_TEST_CONTROL_CLI"], "serve", "--config", str(path)],
            cwd=tmp_path,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as process:
            try:
                for _ in range(50):
                    assert process.poll() is None
                    if bridge.read("quota_forecast", {}).get("backend") == "control":
                        break
                    time.sleep(0.1)
                else:
                    pytest.fail("Isolated control service unavailable")
                probe = Probe(backend_factory("shadowpacer", bridge)())
                assert run(probe.app, "inspect_quota_and_collector_health")["passed"]
                assert probe.call(ROUTE, {"model": "demo"})["data"]["selected"] is True
                assert probe.call("harness_status", {})["data"]["read_only"] is True
            finally:
                process.terminate()
                process.wait(timeout=5)
