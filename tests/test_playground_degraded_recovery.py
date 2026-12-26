"""Auto-recovery of degraded native live products on the Explorer server."""

import json
import math
import secrets
import socket
import threading
import time
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from playground import server as server_module
from playground.discovery import SANDBOX
from playground.remote import NATIVE
from playground.server import (
    INITIAL_PROBE_TIMEOUT_SECONDS,
    LiveProductSpec,
    _normalized_probe_timeout,
    probe_degraded_native_products,
    serve,
)


@contextmanager
def running(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(timeout=5)


def request(server, path, body=None, status=200):
    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    headers = {"Content-Type": "application/json"}
    if body is not None:
        headers["X-AgentX-Token"] = server.session_token
    try:
        conn.request(
            "GET" if body is None else "POST",
            path,
            None if body is None else json.dumps(body),
            headers,
        )
        response = conn.getresponse()
        assert response.status == status
        return json.loads(response.read())
    finally:
        conn.close()


class Factory:
    def __init__(self, mode):
        self.backend_mode = mode

    def __call__(self):
        return object()


def native_factory():
    return Factory(NATIVE)


def sandbox_factory():
    return Factory(SANDBOX)


def fake_discover(control):
    calls = []

    def discover(app, view="agentx", *, native_spec=None):
        calls.append(view)
        if control.get("on_agentx") is not None and view == "agentx":
            control["on_agentx"]()
        if control.get("raise"):
            raise RuntimeError("backend offline")
        mode = control.get("mode", "LIVE_NATIVE_AGENTX")
        if view == "baseline":
            return {"view": "baseline", "mode": mode}
        return {"view": "agentx", "mode": mode, "tools": []}

    return discover, calls


def health(server):
    return request(server, "/api/health")["degraded_products"]


def test_degraded_native_recovers_through_probe(tmp_path, monkeypatch):
    control = {"mode": "DEGRADED_UNKNOWN"}
    discover, calls = fake_discover(control)
    monkeypatch.setattr("playground.server.discover", discover)
    state = tmp_path / "state"
    with running(
        serve(
            port=0,
            registry={"native_live": native_factory()},
            state_dir=state,
            degraded_probe_interval=None,
            initial_probe=False,
        )
    ) as server:
        # Healthy server: zero probe work.
        assert probe_degraded_native_products(server) == []
        assert calls == []

        payload = request(server, "/api/products/native_live/discover")
        assert payload["agentx"]["mode"] == "DEGRADED_UNKNOWN"
        assert health(server) == 1
        row = request(server, "/api/products")[0]
        assert row["registration_mode"] == NATIVE
        assert row["effective_mode"] == "DEGRADED_UNKNOWN"

        control["mode"] = "LIVE_NATIVE_AGENTX"
        calls.clear()
        assert probe_degraded_native_products(server) == ["native_live"]
        assert calls == ["agentx", "baseline"]
        assert health(server) == 0
        row = request(server, "/api/products")[0]
        assert row["effective_mode"] == "LIVE_NATIVE_AGENTX"
        assert row["last_discovery_mode"] == "LIVE_NATIVE_AGENTX"
        assert server.discovery["native_live"]["agentx"]["mode"] == "LIVE_NATIVE_AGENTX"
        assert "native_live" not in server.degraded
        assert "native_live" not in server._degraded_probe_at
    events = [
        json.loads(line)
        for line in (state / "logs/explorer.jsonl").read_text().splitlines()
    ]
    assert any(
        row["event"] == "discovery_recovered" and row.get("product") == "native_live"
        for row in events
    )


def test_probe_cooldown_and_failures(monkeypatch):
    clock = [100.0]
    control = {"mode": "DEGRADED_UNKNOWN", "raise": True}
    discover, calls = fake_discover(control)
    monkeypatch.setattr("playground.server.discover", discover)
    with running(
        serve(
            port=0,
            registry={"native_live": native_factory()},
            degraded_probe_interval=None,
            initial_probe=False,
        )
    ) as server:
        with server.lock:
            server.degraded.add("native_live")
        assert probe_degraded_native_products(
            server, cooldown_seconds=60.0, now_fn=lambda: clock[0]
        ) == []
        assert len(calls) == 1 and "native_live" in server.degraded
        assert server._degraded_probe_at["native_live"] == 100.0

        clock[0] = 159.0
        assert probe_degraded_native_products(
            server, cooldown_seconds=60.0, now_fn=lambda: clock[0]
        ) == []
        assert len(calls) == 1

        clock[0] = 160.0
        control["raise"] = False
        assert probe_degraded_native_products(
            server, cooldown_seconds=60.0, now_fn=lambda: clock[0]
        ) == []
        assert len(calls) == 3 and "native_live" in server.degraded
        assert server._degraded_probe_at["native_live"] == 160.0

        clock[0] = 220.0
        control["mode"] = "LIVE_NATIVE_AGENTX"
        assert probe_degraded_native_products(
            server, cooldown_seconds=60.0, now_fn=lambda: clock[0]
        ) == ["native_live"]
        assert health(server) == 0


def test_probe_skips_non_native_products(monkeypatch):
    control = {"mode": "LIVE_NATIVE_AGENTX"}
    discover, calls = fake_discover(control)
    monkeypatch.setattr("playground.server.discover", discover)
    with running(
        serve(
            port=0,
            registry={"sandbox_product": sandbox_factory()},
            degraded_probe_interval=None,
        )
    ) as server:
        with server.lock:
            server.degraded.add("sandbox_product")
        assert probe_degraded_native_products(server) == []
        assert calls == []
        assert "sandbox_product" in server.degraded
        assert health(server) == 1


def test_probe_skips_locked_product_without_blocking(monkeypatch):
    control = {"mode": "LIVE_NATIVE_AGENTX"}
    discover, calls = fake_discover(control)
    monkeypatch.setattr("playground.server.discover", discover)
    with running(
        serve(
            port=0,
            registry={"native_live": native_factory()},
            degraded_probe_interval=None,
            initial_probe=False,
        )
    ) as server:
        with server.lock:
            server.degraded.add("native_live")
        gate = server.product_locks["native_live"]
        with gate:
            assert probe_degraded_native_products(server) == []
        assert calls == []
        assert "native_live" not in server._degraded_probe_at
        assert "native_live" in server.degraded
        assert probe_degraded_native_products(server) == ["native_live"]
        assert calls == ["agentx", "baseline"]


def test_probe_does_not_reinsert_offboarded_product(monkeypatch):
    control = {"mode": "LIVE_NATIVE_AGENTX"}
    discover, _ = fake_discover(control)
    with running(
        serve(
            port=0,
            registry={"native_live": native_factory()},
            degraded_probe_interval=None,
            initial_probe=False,
        )
    ) as server:
        with server.lock:
            server.degraded.add("native_live")

        def offboard_mid_probe():
            with server.lock:
                server.discovery.pop("native_live", None)
                server.degraded.discard("native_live")
                server.product_locks.pop("native_live", None)
                server.registry.pop("native_live", None)

        control["on_agentx"] = offboard_mid_probe
        monkeypatch.setattr("playground.server.discover", discover)
        assert probe_degraded_native_products(server) == []
        assert "native_live" not in server.discovery
        assert "native_live" not in server.degraded
        assert "native_live" not in server.registry


def test_offboard_clears_probe_state(tmp_path, monkeypatch):
    control = {"mode": "DEGRADED_UNKNOWN"}
    discover, calls = fake_discover(control)
    monkeypatch.setattr("playground.server.discover", discover)
    registry = tmp_path / "registry.json"
    registry.write_text(
        json.dumps(
            [{"type": "live", "id": "live_reg", "url": "http://127.0.0.1:9"}]
        ),
        encoding="utf-8",
    )
    with running(
        serve(
            port=0,
            registry={},
            registry_file=str(registry),
            degraded_probe_interval=None,
        )
    ) as server:
        assert request(server, "/api/products/live_reg/discover")["agentx"]["mode"] == (
            "DEGRADED_UNKNOWN"
        )
        assert health(server) == 1
        clock = [10.0]
        assert probe_degraded_native_products(
            server, cooldown_seconds=60.0, now_fn=lambda: clock[0]
        ) == []
        assert "live_reg" in server._degraded_probe_at
        result = request(server, "/api/products/live_reg/offboard", {})
        assert result == {"offboarded": ["live_reg"], "products_count": 0}
        assert "live_reg" not in server.discovery
        assert "live_reg" not in server.degraded
        assert "live_reg" not in server._degraded_probe_at
        calls.clear()
        clock[0] = 1000.0
        assert probe_degraded_native_products(
            server, cooldown_seconds=60.0, now_fn=lambda: clock[0]
        ) == []
        assert calls == []
        assert health(server) == 0


def test_background_probe_recovers_and_stops_cleanly(monkeypatch):
    control = {"mode": "DEGRADED_UNKNOWN"}
    discover, _ = fake_discover(control)
    monkeypatch.setattr("playground.server.discover", discover)
    with running(
        serve(
            port=0,
            registry={"native_live": native_factory()},
            degraded_probe_interval=0.05,
        )
    ) as server:
        thread = server._degraded_probe_thread
        assert thread is not None and thread.daemon and thread.is_alive()
        assert request(server, "/api/products/native_live/discover")["agentx"]["mode"] == (
            "DEGRADED_UNKNOWN"
        )
        assert health(server) == 1
        control["mode"] = "LIVE_NATIVE_AGENTX"
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and health(server) != 0:
            time.sleep(0.02)
        assert health(server) == 0
        row = request(server, "/api/products")[0]
        assert row["effective_mode"] == "LIVE_NATIVE_AGENTX"
        assert thread.is_alive()
    assert server._degraded_probe_stop.is_set()
    assert not thread.is_alive()


def test_probe_interval_disabled_starts_no_thread():
    for interval in (
        None, 0, -1, True, False, float("nan"), float("inf"), float("-inf"),
        10**400, "5",
    ):
        with running(
            serve(
                port=0,
                registry={"native_live": native_factory()},
                degraded_probe_interval=interval,
            )
        ) as server:
            assert server._degraded_probe_thread is None


def test_background_probe_uses_jitter_tolerant_cooldown(monkeypatch):
    seen = []
    reached = threading.Event()

    def fake_probe(server, *, cooldown_seconds=60.0, now_fn=time.monotonic):
        seen.append(cooldown_seconds)
        reached.set()
        return []

    monkeypatch.setattr(
        "playground.server.probe_degraded_native_products", fake_probe
    )
    with running(
        serve(
            port=0,
            registry={"native_live": native_factory()},
            degraded_probe_interval=0.05,
        )
    ):
        assert reached.wait(timeout=5.0)
        assert seen and math.isclose(seen[0], 0.05 * 0.9)


def test_probe_cooldown_edge_values(monkeypatch):
    clock = [100.0]
    control = {"mode": "DEGRADED_UNKNOWN", "raise": True}
    discover, calls = fake_discover(control)
    monkeypatch.setattr("playground.server.discover", discover)
    with running(
        serve(
            port=0,
            registry={"native_live": native_factory()},
            degraded_probe_interval=None,
            initial_probe=False,
        )
    ) as server:
        with server.lock:
            server.degraded.add("native_live")

        def probe(cooldown):
            return probe_degraded_native_products(
                server, cooldown_seconds=cooldown, now_fn=lambda: clock[0]
            )

        # NaN normalizes to the 60 s default, never "always eligible".
        assert probe(float("nan")) == []
        assert len(calls) == 1
        clock[0] = 159.0
        assert probe(float("nan")) == []
        assert len(calls) == 1

        # Bools normalize to 60 s (not 1 s).
        clock[0] = 160.0
        assert probe(True) == []
        assert len(calls) == 2
        clock[0] = 219.0
        assert probe(True) == []
        assert len(calls) == 2
        clock[0] = 220.0
        assert probe(True) == []
        assert len(calls) == 3

        # Negative values clamp to zero and still run without error.
        clock[0] = 221.0
        assert probe(-5.0) == []
        assert len(calls) == 4

        # Non-numeric values fall back to 60 s instead of raising.
        clock[0] = 222.0
        assert probe("5") == []
        assert len(calls) == 4
        clock[0] = 282.0
        assert probe("5") == []
        assert len(calls) == 5

        # Huge ints, infinities, and False normalize to the 60 s default.
        for value in (10**400, float("inf"), float("-inf"), False):
            clock[0] += 60.0
            before = len(calls)
            assert probe(value) == []
            assert len(calls) == before + 1
            clock[0] += 59.0
            before = len(calls)
            assert probe(value) == []
            assert len(calls) == before


def test_double_server_close_is_idempotent(tmp_path):
    server = serve(
        port=0,
        registry={"native_live": native_factory()},
        state_dir=tmp_path / "state",
        degraded_probe_interval=0.05,
    )
    thread = server._degraded_probe_thread
    assert thread is not None and thread.daemon and thread.is_alive()
    server.server_close()
    server.server_close()
    assert server._degraded_probe_stop.is_set()
    assert not thread.is_alive()
    assert server.socket.fileno() == -1


def test_serve_state_init_failure_closes_socket_without_thread(tmp_path, monkeypatch):
    with socket.socket() as probe_sock:
        probe_sock.bind(("127.0.0.1", 0))
        port = probe_sock.getsockname()[1]

    def failing_state(*args, **kwargs):
        raise RuntimeError("state init failed")

    close_calls = []
    original_close = server_module._SandboxHTTPServer.server_close

    def spying_close(server):
        close_calls.append(server)
        original_close(server)

    monkeypatch.setattr("playground.server.ExplorerState", failing_state)
    monkeypatch.setattr(
        server_module._SandboxHTTPServer, "server_close", spying_close
    )
    monkeypatch.setattr(server_module._SandboxHTTPServer, "allow_reuse_address", False)
    with pytest.raises(RuntimeError, match="state init failed"):
        serve(
            port=port,
            registry={"native_live": native_factory()},
            state_dir=tmp_path / "state",
            degraded_probe_interval=0.05,
        )
    assert len(close_calls) == 1
    assert close_calls[0].socket.fileno() == -1
    assert not any(
        thread.name == "agentx-degraded-probe" and thread.is_alive()
        for thread in threading.enumerate()
    )
    with socket.socket() as rebound:
        rebound.bind(("127.0.0.1", port))


def test_registry_reload_replace_race_clears_inflight_probe(tmp_path, monkeypatch):
    registry = tmp_path / "registry.json"

    def write_registry(url):
        registry.write_text(
            json.dumps([{"type": "live", "id": "live_reg", "url": url}]),
            encoding="utf-8",
        )

    write_registry("http://127.0.0.1:9")
    control = {"mode": "LIVE_NATIVE_AGENTX"}
    discover, _ = fake_discover(control)
    monkeypatch.setattr("playground.server.discover", discover)
    with serve(
        port=0,
        registry={},
        registry_file=str(registry),
        degraded_probe_interval=None,
    ) as server:
        old_factory = server.registry["live_reg"]
        old_gate = server.product_locks["live_reg"]
        with server.lock:
            server.degraded.add("live_reg")
        reload_outcome = {}
        reload_thread = threading.Thread(
            target=lambda: reload_outcome.update(result=server.update_registry()),
            daemon=True,
        )

        def reload_mid_probe():
            write_registry("http://127.0.0.1:10")
            reload_thread.start()
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and not server.admin_lock.locked():
                time.sleep(0.005)
            assert server.admin_lock.locked()
            # Reload is in flight yet blocked on the probe's product gate.
            assert server.registry["live_reg"] is old_factory
            assert server.product_locks["live_reg"] is old_gate

        control["on_agentx"] = reload_mid_probe
        try:
            assert probe_degraded_native_products(server) == ["live_reg"]
        finally:
            reload_thread.join(timeout=5.0)
        assert not reload_thread.is_alive()
        assert reload_outcome["result"][1] == 200
        assert server.registry["live_reg"] is not old_factory
        assert server.registry["live_reg"].registration.url == "http://127.0.0.1:10"
        assert server.product_locks["live_reg"] is not old_gate
        assert "live_reg" not in server.discovery
        assert "live_reg" not in server.degraded
        assert "live_reg" not in server._degraded_probe_at


def test_health_degraded_products_on_cold_start_unreachable(tmp_path, monkeypatch):
    with serve(port=0, initial_probe=False) as unused:
        dead_url = f"http://127.0.0.1:{unused.server_port}"
    monkeypatch.setenv("COLD_START_TEST_TOKEN", secrets.token_hex(16))
    state = tmp_path / "state"
    with running(
        serve(
            port=0,
            registry={},
            live_products=[
                LiveProductSpec(
                    id="dead_live",
                    url=dead_url,
                    token_env="COLD_START_TEST_TOKEN",
                )
            ],
            state_dir=state,
            degraded_probe_interval=None,
        )
    ) as server:
        # Before any /discover call, /health and /api/health report honest degradation.
        assert request(server, "/health")["degraded_products"] == 1
        assert request(server, "/api/health")["degraded_products"] == 1
        assert "dead_live" in server.degraded
        assert "dead_live" not in server._degraded_probe_at
        row = request(server, "/api/products")[0]
        assert row["registration_mode"] == NATIVE
        assert row["effective_mode"] == "DEGRADED_UNKNOWN"
        assert row["last_discovery_mode"] is None
    events = [
        json.loads(line)
        for line in (state / "logs/explorer.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert any(
        row["event"] == "discovery_error" and row.get("product") == "dead_live"
        for row in events
    )


def test_health_degraded_products_on_cold_start_degraded_contract(tmp_path, monkeypatch):
    control = {"mode": "DEGRADED_UNKNOWN"}
    discover, calls = fake_discover(control)
    monkeypatch.setattr("playground.server.discover", discover)
    state = tmp_path / "state"
    with running(
        serve(
            port=0,
            registry={"native_live": native_factory()},
            state_dir=state,
            degraded_probe_interval=None,
        )
    ) as server:
        assert calls == ["agentx", "baseline"]
        assert health(server) == 1
        row = request(server, "/api/products")[0]
        assert row["effective_mode"] == "DEGRADED_UNKNOWN"
        assert row["last_discovery_mode"] == "DEGRADED_UNKNOWN"
    events = [
        json.loads(line)
        for line in (state / "logs/explorer.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert any(
        row["event"] == "discovery_degraded" and row.get("product") == "native_live"
        for row in events
    )


def test_health_degraded_products_on_cold_start_all_healthy(monkeypatch):
    control = {"mode": "LIVE_NATIVE_AGENTX"}
    discover, calls = fake_discover(control)
    monkeypatch.setattr("playground.server.discover", discover)
    with running(
        serve(
            port=0,
            registry={
                "native_a": native_factory(),
                "native_b": native_factory(),
                "sandbox_c": sandbox_factory(),
            },
            degraded_probe_interval=None,
        )
    ) as server:
        # Both native products probed; sandbox skipped.
        assert calls == ["agentx", "baseline", "agentx", "baseline"]
        assert health(server) == 0
        rows = {row["id"]: row for row in request(server, "/api/products")}
        assert rows["native_a"]["effective_mode"] == "LIVE_NATIVE_AGENTX"
        assert rows["native_a"]["last_discovery_mode"] == "LIVE_NATIVE_AGENTX"
        assert rows["native_b"]["effective_mode"] == "LIVE_NATIVE_AGENTX"
        assert rows["sandbox_c"]["last_discovery_mode"] is None


def test_health_degraded_products_on_cold_start_recovers_via_probe(monkeypatch):
    control = {"mode": "DEGRADED_UNKNOWN", "raise": True}
    discover, calls = fake_discover(control)
    monkeypatch.setattr("playground.server.discover", discover)
    with running(
        serve(
            port=0,
            registry={"native_live": native_factory()},
            degraded_probe_interval=None,
        )
    ) as server:
        assert health(server) == 1
        assert "native_live" in server.degraded
        assert "native_live" not in server._degraded_probe_at

        control["raise"] = False
        control["mode"] = "LIVE_NATIVE_AGENTX"
        calls.clear()
        assert probe_degraded_native_products(server) == ["native_live"]
        assert calls == ["agentx", "baseline"]
        assert health(server) == 0
        row = request(server, "/api/products")[0]
        assert row["effective_mode"] == "LIVE_NATIVE_AGENTX"
        assert row["last_discovery_mode"] == "LIVE_NATIVE_AGENTX"
        assert "native_live" not in server.degraded


def test_cold_start_probe_timeout_bounds_hung_upstream(monkeypatch):
    release = threading.Event()

    class SlowHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            release.wait(timeout=3.0)

        do_GET = do_POST

    monkeypatch.setenv("COLD_START_SLOW_TOKEN", secrets.token_hex(16))
    with running(ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)) as slow:
        slow_url = f"http://127.0.0.1:{slow.server_port}"
        started = time.monotonic()
        try:
            with running(
                serve(
                    port=0,
                    registry={},
                    live_products=[
                        LiveProductSpec(
                            id="slow_live",
                            url=slow_url,
                            token_env="COLD_START_SLOW_TOKEN",
                        )
                    ],
                    degraded_probe_interval=None,
                    initial_probe_timeout=0.15,
                )
            ) as server:
                elapsed = time.monotonic() - started
                assert elapsed < 1.5
                assert health(server) == 1
                assert "slow_live" in server.degraded
        finally:
            release.set()


def test_cold_start_probe_handles_malformed_discovery_and_invalid_timeout(monkeypatch):
    for bad in (None, True, False, 0, -1, float("nan"), float("inf"), float("-inf"), 10**400, "5"):
        assert _normalized_probe_timeout(bad) == INITIAL_PROBE_TIMEOUT_SECONDS
    assert _normalized_probe_timeout(0.25) == 0.25

    monkeypatch.setattr("playground.server.discover", lambda app, *args, **kwargs: "not-a-dict")
    with running(
        serve(
            port=0,
            registry={"native_live": native_factory()},
            degraded_probe_interval=None,
        )
    ) as server:
        assert health(server) == 1
        assert "native_live" in server.degraded


def test_cold_probe_shared_wall_clock_deadline(tmp_path, monkeypatch):
    # Case 1: Real hung HTTP upstreams share a single cold-start wall-clock budget.
    release = threading.Event()
    hit_paths = []
    hit_lock = threading.Lock()

    class SlowHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            with hit_lock:
                hit_paths.append(self.path)
            release.wait(timeout=3.0)

        do_GET = do_POST

    timeout = 0.35
    monkeypatch.setenv("COLD_START_DEADLINE_TOKEN", secrets.token_hex(16))
    with running(ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)) as slow:
        slow_url = f"http://127.0.0.1:{slow.server_port}"
        started = time.monotonic()
        try:
            with running(
                serve(
                    port=0,
                    registry={},
                    live_products=[
                        LiveProductSpec(
                            id="slow_a",
                            url=slow_url,
                            token_env="COLD_START_DEADLINE_TOKEN",
                            route_prefix="/a/v1/agentx/",
                        ),
                        LiveProductSpec(
                            id="slow_b",
                            url=slow_url,
                            token_env="COLD_START_DEADLINE_TOKEN",
                            route_prefix="/b/v1/agentx/",
                        ),
                    ],
                    state_dir=tmp_path / "http_state",
                    degraded_probe_interval=None,
                    initial_probe_timeout=timeout,
                )
            ) as server:
                elapsed = time.monotonic() - started
                assert elapsed < 2 * timeout
                assert hit_paths and hit_paths[0].startswith("/a/v1/agentx/")
                assert request(server, "/health")["degraded_products"] == 2
                assert "slow_a" in server.degraded
                assert "slow_b" in server.degraded
                assert "slow_a" not in server.discovery
                assert "slow_b" not in server.discovery
        finally:
            release.set()

    # Case 2: Once remaining budget <= 0, subsequent products are not probed at all
    # and are deterministically marked degraded with discovery_error.
    probed = []

    class NamedFactory:
        backend_mode = NATIVE

        def __init__(self, name):
            self.name = name

        def __call__(self):
            return self.name

    def slow_discover(app, view="agentx", *, native_spec=None):
        probed.append((app, view))
        time.sleep(0.25)
        raise TimeoutError("upstream hung")

    monkeypatch.setattr("playground.server.discover", slow_discover)
    state = tmp_path / "det_state"
    with running(
        serve(
            port=0,
            registry={
                "first_live": NamedFactory("first_live"),
                "second_live": NamedFactory("second_live"),
            },
            state_dir=state,
            degraded_probe_interval=None,
            initial_probe_timeout=0.15,
        )
    ) as server:
        assert probed == [("first_live", "agentx")]
        assert request(server, "/health")["degraded_products"] == 2
        assert "first_live" in server.degraded
        assert "second_live" in server.degraded
        assert "first_live" not in server.discovery
        assert "second_live" not in server.discovery
    events = [
        json.loads(line)
        for line in (state / "logs/explorer.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    error_products = {row.get("product") for row in events if row["event"] == "discovery_error"}
    assert {"first_live", "second_live"} <= error_products


@pytest.mark.parametrize(
    "payload",
    [
        "bad",
        None,
        {},
        {"mode": 123},
        {"mode": None},
        {"mode": "DEGRADED_TIMEOUT"},
        {"mode": "DEGRADED_UNKNOWN"},
        {"agentx": "bad"},
    ],
)
def test_probe_handles_malformed_agentx_and_non_string_mode(monkeypatch, payload):
    def bad_discover(app, view="agentx", *, native_spec=None):
        if view == "baseline":
            return {"view": "baseline", "mode": "DEGRADED_UNKNOWN"}
        return payload

    monkeypatch.setattr("playground.server.discover", bad_discover)
    with running(
        serve(
            port=0,
            registry={"native_live": native_factory()},
            degraded_probe_interval=None,
        )
    ) as server:
        assert health(server) == 1
        assert "native_live" in server.degraded
        if not isinstance(payload, dict):
            assert "native_live" not in server.discovery
        row = request(server, "/api/products")[0]
        assert row["effective_mode"] == "DEGRADED_UNKNOWN"

        assert probe_degraded_native_products(server, cooldown_seconds=0.0) == []
        assert health(server) == 1
        assert "native_live" in server.degraded
        if not isinstance(payload, dict):
            assert "native_live" not in server.discovery
        row = request(server, "/api/products")[0]
        assert row["effective_mode"] == "DEGRADED_UNKNOWN"

    # Recovery still succeeds once a valid live response returns.
    control = {"mode": "LIVE_NATIVE_AGENTX"}
    discover, calls = fake_discover(control)
    monkeypatch.setattr("playground.server.discover", discover)
    with running(
        serve(
            port=0,
            registry={"native_live": native_factory()},
            degraded_probe_interval=None,
            initial_probe=False,
        )
    ) as server:
        with server.lock:
            server.degraded.add("native_live")
        assert probe_degraded_native_products(server, cooldown_seconds=0.0) == ["native_live"]
        assert calls == ["agentx", "baseline"]
        assert health(server) == 0


@pytest.mark.parametrize("exc_factory", [lambda: RuntimeError("probe boom"), KeyboardInterrupt])
def test_serve_initial_probe_base_exception_closes_socket(tmp_path, monkeypatch, exc_factory):
    with socket.socket() as probe_sock:
        probe_sock.bind(("127.0.0.1", 0))
        port = probe_sock.getsockname()[1]

    def failing_probe(*args, **kwargs):
        raise exc_factory()

    close_calls = []
    original_close = server_module._SandboxHTTPServer.server_close

    def spying_close(server):
        close_calls.append(server)
        original_close(server)

    monkeypatch.setattr("playground.server.initial_probe_native_products", failing_probe)
    monkeypatch.setattr(
        server_module._SandboxHTTPServer, "server_close", spying_close
    )
    monkeypatch.setattr(server_module._SandboxHTTPServer, "allow_reuse_address", False)
    with pytest.raises((RuntimeError, KeyboardInterrupt)):
        serve(
            port=port,
            registry={"native_live": native_factory()},
            state_dir=tmp_path / "state",
            degraded_probe_interval=0.05,
        )
    assert len(close_calls) == 1
    assert close_calls[0].socket.fileno() == -1
    assert not any(
        thread.name == "agentx-degraded-probe" and thread.is_alive()
        for thread in threading.enumerate()
    )
    with socket.socket() as rebound:
        rebound.bind(("127.0.0.1", port))


def test_ondemand_discover_uses_degraded_helper(tmp_path, monkeypatch):
    current = {"agentx": {"view": "agentx", "mode": "LIVE_NATIVE_AGENTX", "tools": []}}

    def stub_discover(app, view="agentx", *, native_spec=None):
        if view == "baseline":
            return {"view": "baseline", "mode": "LIVE_NATIVE_AGENTX"}
        return current["agentx"]

    monkeypatch.setattr("playground.server.discover", stub_discover)
    state = tmp_path / "state"
    with running(
        serve(
            port=0,
            registry={"native_live": native_factory()},
            state_dir=state,
            degraded_probe_interval=None,
            initial_probe=False,
        )
    ) as server:
        degraded_cases = [
            ("DEGRADED_UNKNOWN", {"view": "agentx", "mode": "DEGRADED_UNKNOWN", "tools": []}),
            ("DEGRADED_TIMEOUT", {"view": "agentx", "mode": "DEGRADED_TIMEOUT", "tools": []}),
            ("DEGRADED_PARTIAL", {"view": "agentx", "mode": "DEGRADED_PARTIAL", "tools": []}),
            ("non_dict", "bad"),
            ("non_string_mode", {"view": "agentx", "mode": 123, "tools": []}),
        ]
        for label, agentx_payload in degraded_cases:
            # Start from healthy state so each case proves /discover marks it degraded.
            current["agentx"] = {"view": "agentx", "mode": "LIVE_NATIVE_AGENTX", "tools": []}
            with server.lock:
                server._degraded_probe_at["native_live"] = 1.0
            assert request(server, "/api/products/native_live/discover")["agentx"]["mode"] == (
                "LIVE_NATIVE_AGENTX"
            )
            assert "native_live" not in server.degraded
            assert "native_live" not in server._degraded_probe_at
            assert request(server, "/health")["degraded_products"] == 0

            current["agentx"] = agentx_payload
            resp = request(server, "/api/products/native_live/discover", status=200)
            assert resp["agentx"] == agentx_payload
            assert "native_live" in server.degraded, label
            assert request(server, "/health")["degraded_products"] >= 1, label
            row = request(server, "/api/products")[0]
            assert row["effective_mode"] == "DEGRADED_UNKNOWN", label
            if isinstance(agentx_payload, dict):
                assert row["last_discovery_mode"] == agentx_payload["mode"], label
            else:
                assert "native_live" not in server.discovery, label
                assert row["last_discovery_mode"] is None, label

        # Healthy LIVE_NATIVE_AGENTX response clears degraded state and /health counter.
        with server.lock:
            server._degraded_probe_at["native_live"] = 2.0
        current["agentx"] = {"view": "agentx", "mode": "LIVE_NATIVE_AGENTX", "tools": []}
        resp = request(server, "/api/products/native_live/discover", status=200)
        assert resp["agentx"]["mode"] == "LIVE_NATIVE_AGENTX"
        assert "native_live" not in server.degraded
        assert "native_live" not in server._degraded_probe_at
        assert request(server, "/health")["degraded_products"] == 0
        row = request(server, "/api/products")[0]
        assert row["effective_mode"] == "LIVE_NATIVE_AGENTX"
        assert row["last_discovery_mode"] == "LIVE_NATIVE_AGENTX"

        # Sibling products() check aligns with _is_degraded_discovery even without degraded set.
        for discovery_entry, expected_last in [
            ({"agentx": "bad"}, None),
            ({"agentx": {"mode": 123}}, 123),
            ({"agentx": {"mode": "DEGRADED_TIMEOUT"}}, "DEGRADED_TIMEOUT"),
            ({"agentx": {"mode": "DEGRADED_UNKNOWN"}}, "DEGRADED_UNKNOWN"),
        ]:
            row = server_module.products(
                server.registry, discovery={"native_live": discovery_entry}, degraded=set()
            )[0]
            assert row["mode"] == row["effective_mode"] == "DEGRADED_UNKNOWN"
            assert row["last_discovery_mode"] == expected_last

        # Undiscovered product remains at registration mode when not degraded.
        row = server_module.products(server.registry, discovery={}, degraded=set())[0]
        assert row["mode"] == row["effective_mode"] == NATIVE
        assert row["last_discovery_mode"] is None

    events = [
        json.loads(line)
        for line in (state / "logs/explorer.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    degraded_events = [
        row
        for row in events
        if row["event"] == "discovery_degraded" and row.get("product") == "native_live"
    ]
    assert len(degraded_events) == 5
