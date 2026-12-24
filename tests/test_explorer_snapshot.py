import json
import os
import secrets
import stat
import threading
import types
from contextlib import contextmanager
from datetime import datetime
from http.client import HTTPConnection

import pytest

from playground.server import MAX_EXTERNAL_HEALTH_BYTES, serve

SNAPSHOT = "/api/snapshot"
LOGIN = "/api/session/login"


@contextmanager
def running(**kwargs):
    with serve(port=0, **kwargs) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(timeout=5)


def request(port, route=SNAPSHOT, *, method="GET", body=None, headers=None):
    headers = dict(headers or {})
    if body is not None:
        headers.setdefault("Content-Type", "application/json")
        body = json.dumps(body)
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, route, body, headers)
        response = conn.getresponse()
        raw = response.read()
        response_headers = {name: value for name, value in response.getheaders()}
        return response.status, response_headers, raw, json.loads(raw)
    finally:
        conn.close()


def strings_in(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from strings_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings_in(item)
    elif isinstance(value, str):
        yield value


def login(port, token):
    status, headers, _, body = request(
        port,
        LOGIN,
        method="POST",
        body={"token": token},
        headers={"Origin": f"http://127.0.0.1:{port}"},
    )
    assert status == 200
    assert body == {"authenticated": True, "token_required": True}
    cookie = headers["Set-Cookie"].split("; ", 1)[0]
    assert cookie.startswith(f"agentx_op_{port}=")
    assert token not in headers["Set-Cookie"]
    return cookie


def test_snapshot_is_read_only_and_matches_read_endpoints():
    with running() as server:
        port = server.server_port
        status, headers, raw, body = request(port)
        assert status == 200
        assert headers["Cache-Control"] == "no-store"
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert set(body) == {
            "schema_version",
            "read_only",
            "generated_at_utc",
            "health",
            "products_count",
            "products",
            "external_health",
        }
        assert body["schema_version"] == "explorer_snapshot_v1"
        assert body["read_only"] is True
        generated = datetime.fromisoformat(body["generated_at_utc"])
        assert generated.tzinfo is not None
        offset = generated.utcoffset()
        assert offset is not None and offset.total_seconds() == 0
        assert body["external_health"] is None

        _, _, _, health = request(port, "/api/health")
        for key in (
            "status",
            "pid",
            "started_at_utc",
            "release_sha",
            "state_dir_enabled",
            "products_by_origin",
            "degraded_products",
            "products_count",
            "token_required",
        ):
            assert body["health"][key] == health[key], key
        assert body["health"]["status"] == "ok"

        _, _, _, rows = request(port, "/api/products")
        assert body["products"] == rows
        assert body["products_count"] == len(rows) == len(server.registry)
        assert server.session_token.encode() not in raw
        assert b"Set-Cookie" not in raw


def test_snapshot_rejects_non_get_methods():
    with running() as server:
        port = server.server_port
        status, headers, _, body = request(
            port,
            SNAPSHOT,
            method="POST",
            headers={"Origin": f"http://127.0.0.1:{port}"},
        )
        assert status == 405
        assert headers["Cache-Control"] == "no-store"
        assert "error" in body
        assert "products" not in body
        assert "health" not in body


def test_snapshot_requires_credentials_when_token_configured():
    token = secrets.token_urlsafe(32)
    with running(api_token=token) as server:
        port = server.server_port
        status, headers, raw, body = request(port)
        assert status == 401
        assert headers["Cache-Control"] == "no-store"
        assert token not in raw.decode()
        assert token not in "".join(strings_in(body))
        assert not any(
            name in json.dumps(body).lower() for name in ("bearer", "x-agentx-token")
        )

        wrong = "wrong" + token
        assert request(port, headers={"X-AgentX-Token": wrong})[0] == 401
        assert request(port, headers={"Authorization": f"Bearer {wrong}"})[0] == 401

        status, _, raw, body = request(port, headers={"X-AgentX-Token": token})
        assert status == 200
        assert body["health"]["token_required"] is True
        assert token not in raw.decode()

        status, _, _, body = request(
            port, headers={"Authorization": f"Bearer {token}"}
        )
        assert status == 200
        assert body["read_only"] is True

        cookie = login(port, token)
        status, _, raw, body = request(port, headers={"Cookie": cookie})
        assert status == 200
        assert body["schema_version"] == "explorer_snapshot_v1"
        assert token not in raw.decode()


def test_external_health_file_is_sanitized(tmp_path):
    secret_value = secrets.token_urlsafe(24)
    path = tmp_path / "private_health.json"
    path.write_text(
        json.dumps(
            {
                "status": "ok",
                "service": "alpha",
                "latency_ms": 12.5,
                "checks": [{"name": "db", "ok": True}],
                "token": secret_value,
                "api_key": secret_value,
                "path": str(tmp_path / "private"),
                "details": {
                    "notes": f"loaded from {path}",
                    "password": secret_value,
                    "token_env": "EXAMPLE_ENV",
                    "count": 3,
                },
            }
        ),
        encoding="utf-8",
    )
    with running(external_health_file=str(path)) as server:
        status, _, raw, body = request(server.server_port)
        assert status == 200
        external = body["external_health"]
        assert external["status"] == "ok"
        assert external["service"] == "alpha"
        assert external["latency_ms"] == 12.5
        assert external["checks"] == [{"name": "db", "ok": True}]
        assert external["details"]["count"] == 3
        for forbidden in ("token", "api_key", "path", "password", "token_env"):
            assert forbidden not in external
            assert forbidden not in external.get("details", {})
        text = "\n".join(strings_in(body))
        assert secret_value not in raw.decode()
        assert str(path) not in text
        assert str(tmp_path) not in text
        assert "private_health" not in text
        assert "EXAMPLE_ENV" not in text


def test_external_health_file_fails_closed_on_bad_inputs(tmp_path):
    missing = tmp_path / "missing_health.json"
    broken = tmp_path / "broken_health.json"
    broken.write_text("{not json", encoding="utf-8")
    not_object = tmp_path / "list_health.json"
    not_object.write_text("[1, 2, 3]", encoding="utf-8")
    oversized = tmp_path / "large_health.json"
    oversized.write_bytes(b'{"data": "' + b"a" * MAX_EXTERNAL_HEALTH_BYTES + b'"}')
    assert oversized.stat().st_size > MAX_EXTERNAL_HEALTH_BYTES

    for path, reason in (
        (missing, "unavailable"),
        (broken, "invalid_json"),
        (not_object, "invalid_document"),
        (oversized, "too_large"),
    ):
        with running(external_health_file=str(path)) as server:
            status, _, raw, body = request(server.server_port)
            assert status == 200
            assert body["external_health"] == {"status": "unavailable", "reason": reason}
            assert body["read_only"] is True
            text = "\n".join(strings_in(body))
            assert str(path) not in text
            assert str(tmp_path) not in text
            assert path.name not in text
            assert path.name not in raw.decode()


def test_external_health_file_rejects_symlink(tmp_path):
    real = tmp_path / "real_health.json"
    real.write_text(json.dumps({"status": "ok"}), encoding="utf-8")
    link = tmp_path / "link_health.json"
    try:
        link.symlink_to(real)
    except OSError:
        pytest.skip("symlinks are unavailable on this host")
    with running(external_health_file=str(link)) as server:
        status, _, _, body = request(server.server_port)
        assert status == 200
        assert body["external_health"] == {
            "status": "unavailable",
            "reason": "not_regular_file",
        }
        assert str(link) not in "\n".join(strings_in(body))


def test_external_health_file_rejects_non_finite_numbers(tmp_path):
    path = tmp_path / "overflow_health.json"
    for literal in ("1e400", "-1e400"):
        path.write_text(
            f'{{"status": "ok", "latency": {literal}}}', encoding="utf-8"
        )
        with running(external_health_file=str(path)) as server:
            status, _, raw, body = request(server.server_port)
            assert status == 200
            assert body["external_health"] == {
                "status": "unavailable",
                "reason": "invalid_document",
            }
            assert body["health"]["status"] == "ok"
            assert body["products_count"] == len(body["products"])
            assert body["read_only"] is True
            text = "\n".join(strings_in(body))
            assert str(path) not in text
            assert str(tmp_path) not in text
            assert path.name not in raw.decode()


def test_external_health_file_rejects_reparse_point(tmp_path, monkeypatch):
    path = tmp_path / "reparse_health.json"
    path.write_text(json.dumps({"status": "ok"}), encoding="utf-8")
    real_lstat = os.lstat
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    target_name = os.path.normcase(os.path.abspath(str(path)))

    def fake_lstat(target, *args, **kwargs):
        info = real_lstat(target, *args, **kwargs)
        if os.path.normcase(os.path.abspath(os.fspath(target))) == target_name:
            return types.SimpleNamespace(
                st_mode=stat.S_IFREG | 0o600,
                st_file_attributes=reparse_flag,
            )
        return info

    monkeypatch.setattr(os, "lstat", fake_lstat)
    with running(external_health_file=str(path)) as server:
        status, _, raw, body = request(server.server_port)
        assert status == 200
        assert body["external_health"] == {
            "status": "unavailable",
            "reason": "not_regular_file",
        }
        assert body["health"]["status"] == "ok"
        assert body["read_only"] is True
        assert path.name not in raw.decode()
        assert str(path) not in "\n".join(strings_in(body))
