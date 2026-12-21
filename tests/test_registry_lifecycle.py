"""Loopback registry lifecycle tests on ephemeral ports."""

import hashlib
import json
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection

import pytest
from playground.server import serve

from tests.test_contract_registry_and_provenance import (
    _write_bundle,
    _write_registry,
    request,
    running,
)

RELOAD = "/api/products/reload-registry"
PRODUCT = "/api/products/retired/"


def entries(tmp_path):
    _write_bundle(tmp_path / "bundle.json")
    base = {"type": "contract", "bundle_path": "bundle.json"}
    return [
        dict(base, id="retired", feedback_path="history.jsonl"),
        dict(base, id="remaining"),
    ]


@pytest.mark.parametrize("explicit", [True, False])
def test_offboard_history(tmp_path, explicit):
    items = entries(tmp_path)
    path = _write_registry(tmp_path, items)
    state = tmp_path / "state"
    manifest = state / "manifest.json"
    token = secrets.token_urlsafe()
    with running(
        serve(port=0, registry={}, registry_file=path, state_dir=state, api_token=token)
    ) as server:
        for route in (RELOAD, PRODUCT + "offboard"):
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                conn.request("POST", route, "{}", {"Content-Type": "application/json"})
                assert conn.getresponse().status == 401
            finally:
                conn.close()
        request(server, PRODUCT + "discover")
        request(server, "/api/products/remaining/discover")
        cached = server.discovery["remaining"]
        feedback = {"summary": "retain this", "category": "other", "severity": "low"}
        assert request(server, PRODUCT + "feedback", feedback)["receipt_id"]
        history = tmp_path / "history.jsonl"
        before = history.read_bytes()
        digest = hashlib.sha256(before).hexdigest()
        with server.lock:
            server.degraded.add("retired")
        assert request(server, "/health")["degraded_products"] == 1
        original = manifest.read_bytes()
        path.write_text(json.dumps([items[1], items[1]]))
        request(server, RELOAD, {}, 400)
        assert original == manifest.read_bytes()
        assert request(server, "/health")["products_count"] == 2
        assert request(server, "/health")["degraded_products"] == 1
        assert "retired" in server.discovery
        if explicit:
            path.write_text(json.dumps(items))
            result = request(server, PRODUCT + "offboard", {})
        else:
            path.write_text(json.dumps(items[1:]))
            result = request(server, RELOAD, {})
        assert result == {"offboarded": ["retired"], "products_count": 1}
        assert server.discovery["remaining"] is cached
        assert "retired" not in server.discovery
        assert all("retired" not in store for _, store in server.sessions.values())
        listed = request(server, "/api/products")
        assert [row["id"] for row in listed] == ["remaining"]
        health = request(server, "/api/health")
        assert health["products_count"] == 1 and health["degraded_products"] == 0
        assert health["products_by_origin"] == {listed[0]["origin"]: 1}
        snapshot = json.loads(manifest.read_bytes())
        assert [row["id"] for row in snapshot["products"]] == ["remaining"]
        assert snapshot["registry_file"]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        log = (state / "logs/explorer.jsonl").read_text()
        assert token not in log and feedback["summary"] not in log
        assert any(
            row.get("product") == "retired" and row["event"] == "product_offboarded"
            for row in map(json.loads, log.splitlines())
        )
        request(server, PRODUCT + "discover", status=404)
        for action in ("run", "feedback", "offboard", "discover"):
            request(server, PRODUCT + action, feedback, 404)
        assert history.read_bytes() == before
        assert hashlib.sha256(history.read_bytes()).hexdigest() == digest
        path.write_text(json.dumps(items))
        request(server, RELOAD, {})
        assert request(server, PRODUCT + "discover")["agentx"]["feedback"]["enabled"]
    assert history.read_bytes() == before


def test_protected_and_unconfigured():
    with running(serve(port=0, registry={"fixed": object})) as server:
        request(server, RELOAD, {}, 409)
        request(server, "/api/products/fixed/offboard", {}, 403)
        request(server, "/api/products/%2e%2e/offboard", {}, 404)
        assert list(server.registry) == ["fixed"]


def test_concurrent_registry_changes(tmp_path):
    path = _write_registry(tmp_path, entries(tmp_path))
    barrier = threading.Barrier(4)

    def reader(route):
        barrier.wait(timeout=5)
        for _ in range(24):
            value = request(server, route)
            if route == "/health":
                assert value["products_count"] == sum(value["products_by_origin"].values())
            elif route == "/api/products":
                assert {row["id"] for row in value} in ({"remaining"}, {"remaining", "retired"})
            else:
                assert value["agentx"]["mode"] == "CONTRACT_SNAPSHOT"

    with (
        running(serve(port=0, registry={}, registry_file=path)) as server,
        ThreadPoolExecutor(3) as pool,
    ):
        futures = [
            pool.submit(reader, route)
            for route in ("/health", "/api/products", "/api/products/remaining/discover")
        ]
        barrier.wait(timeout=5)
        for _ in range(8):
            request(server, PRODUCT + "offboard", {})
            request(server, RELOAD, {})
        for future in futures:
            future.result()


def test_manifest_failure_keeps_registration(tmp_path, monkeypatch):
    path = _write_registry(tmp_path, entries(tmp_path))
    state = tmp_path / "state"
    with serve(port=0, registry={}, registry_file=path, state_dir=state) as server:
        before = (state / "manifest.json").read_bytes()
        original = server.registry

        def fail(*args):
            raise OSError("disk full")

        monkeypatch.setattr("playground.runtime_state.os.replace", fail)
        with pytest.raises(OSError):
            server.update_registry("retired")
        assert server.registry is original
        assert (state / "manifest.json").read_bytes() == before
        assert "product_offboarded" not in (state / "logs/explorer.jsonl").read_text()


def test_offboard_drains_discovery(tmp_path, monkeypatch):
    from playground import server as module

    path = _write_registry(tmp_path, entries(tmp_path))
    started = threading.Event()
    release = threading.Event()
    discover = module.discover

    def blocked(app, *args, **kwargs):
        if app.product_id == "retired":
            started.set()
            assert release.wait(5)
        return discover(app, *args, **kwargs)

    monkeypatch.setattr(module, "discover", blocked)
    with (
        running(serve(port=0, registry={}, registry_file=path)) as server,
        ThreadPoolExecutor(2) as pool,
    ):
        active = pool.submit(request, server, PRODUCT + "discover")
        try:
            assert started.wait(5)
            removal = pool.submit(request, server, PRODUCT + "offboard", {})
            request(server, "/api/products/remaining/discover")
            assert not removal.done()
        finally:
            release.set()
        active.result()
        removal.result()
        assert "retired" not in server.discovery
        request(server, PRODUCT + "discover", status=404)


def test_reload_rejects_feedback_overlapping_lifecycle_log(tmp_path):
    items = entries(tmp_path)
    path = _write_registry(tmp_path, items)
    with serve(port=0, registry={}, registry_file=path, state_dir=tmp_path / "state") as server:
        items[0]["feedback_path"] = "state/logs/explorer.jsonl"
        path.write_text(json.dumps(items))
        original = server.registry
        assert server.update_registry()[1] == 400
        assert server.registry is original
