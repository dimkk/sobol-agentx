"""DEF-AGX-07: zero-restart token rotation and canary redaction hardening."""

from __future__ import annotations

import base64
import json
import os
import threading
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

import playground.redact as playground_redact
import pytest
from playground import remote as remote_module
from playground.remote import BackendUnavailable, RemoteAgentXMcpClient, TokenFileError
from playground.server import serve

from sobol_agentx.redact import REDACTED, redact_text, redact_value

CANARY = "CANARY-AGX07-DO-NOT-LEAK-9F3A2B7C"


@contextmanager
def running(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


class _RotatingBackend:
    """Loopback backend that accepts exactly one current bearer token."""

    def __init__(self) -> None:
        outer = self
        self.holder = {
            "token": "",
            "status": 200,
            "body": {"scenarios": []},
            "headers": {},
        }

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # pragma: no cover - silence test server
                pass

            def _respond(self):
                if self.headers.get("Authorization") != "Bearer " + outer.holder["token"]:
                    status, body = 401, {"error": "unauthorized"}
                else:
                    status, body = outer.holder["status"], outer.holder["body"]
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for name, value in outer.holder["headers"].items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(raw)

            do_GET = _respond
            do_POST = _respond

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(
            target=self.server.serve_forever, args=(0.02,), daemon=True
        )
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


def _http(server, method, path, body=None, headers=None):
    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    request_headers = {"Content-Type": "application/json"}
    request_headers.update(headers or {})
    try:
        conn.request(
            method,
            path,
            None if body is None else json.dumps(body),
            request_headers,
        )
        response = conn.getresponse()
        raw = response.read()
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        return response.status, parsed, raw.decode("utf-8", "replace")
    finally:
        conn.close()


def _registry(tmp_path):
    path = tmp_path / "registry.json"
    path.write_text(
        json.dumps(
            [{"type": "live", "id": "ephemeral", "url": "http://127.0.0.1:9"}]
        ),
        encoding="utf-8",
    )
    return path


def _state_text(root):
    return "".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in root.rglob("*")
        if path.is_file()
    )


def test_remote_token_env_hot_reload_without_restart(monkeypatch) -> None:
    env = "AGX4_ROTATE_ENV_TOKEN"
    monkeypatch.delenv(env + "_FILE", raising=False)
    first = "token-alpha-0123456789"
    second = "token-beta-0123456789"
    backend = _RotatingBackend()
    try:
        backend.holder["token"] = first
        monkeypatch.setenv(env, first)
        client = RemoteAgentXMcpClient(backend.url, token_env=env)
        assert client._request("scenarios") == {"scenarios": []}
        assert client._token == first

        # Rotate both the backend and the environment; the same client keeps working.
        backend.holder["token"] = second
        monkeypatch.setenv(env, second)
        assert client._request("scenarios") == {"scenarios": []}
        assert client._token == second
        assert first in client._recent_tokens and second in client._recent_tokens

        # A backend reflection of any rotated token is rejected fail-closed.
        backend.holder["body"] = {"scenarios": [], "echo": first}
        with pytest.raises(BackendUnavailable) as excinfo:
            client._request("scenarios")
        assert first not in str(excinfo.value) and second not in str(excinfo.value)
        backend.holder["body"] = {"scenarios": []}

        # The old environment value is rejected by the backend after rotation.
        monkeypatch.setenv(env, first)
        with pytest.raises(BackendUnavailable) as excinfo:
            client._request("scenarios")
        assert first not in str(excinfo.value)

        for leaked in (first, second):
            with pytest.raises(BackendUnavailable):
                client.check_public({"detail": leaked})
        client.check_public({"detail": "public text only"})
    finally:
        backend.close()


def test_remote_token_file_hot_reload_without_restart(tmp_path, monkeypatch) -> None:
    env = "AGX4_ROTATE_FILE_TOKEN"
    monkeypatch.delenv(env + "_FILE", raising=False)
    monkeypatch.setenv(env, "env-token-ignored-0123456789")
    first = "file-token-alpha-0123456789"
    second = "file-token-beta-0123456789"
    token_file = tmp_path / "bearer.txt"
    token_file.write_text(first + "\n", encoding="ascii")
    backend = _RotatingBackend()
    try:
        backend.holder["token"] = first
        client = RemoteAgentXMcpClient(
            backend.url, token_env=env, token_file=str(token_file)
        )
        assert client._request("scenarios") == {"scenarios": []}
        assert remote_module._read_token_file(str(token_file)) == first

        # Rewriting the file rotates the credential on the very next request.
        token_file.write_text(second + "\r\n", encoding="ascii")
        backend.holder["token"] = second
        assert client._request("scenarios") == {"scenarios": []}
        assert client._token == second
        assert remote_module._read_token_file(str(token_file)) == second

        # Explicit token_file fails closed even if the env var would match.
        monkeypatch.setenv(env, second)
        token_file.unlink()
        with pytest.raises(TokenFileError) as excinfo:
            client._request("scenarios")
        message = str(excinfo.value)
        assert "Token file is missing" in message
        assert "bearer.txt" not in message and str(tmp_path) not in message
        assert first not in message and second not in message

        # Oversized files are rejected before reading any content.
        token_file.write_text("x" * (remote_module._MAX_TOKEN_BYTES + 1), encoding="ascii")
        with pytest.raises(TokenFileError) as excinfo:
            client._request("scenarios")
        assert "maximum allowed size" in str(excinfo.value)
        assert "bearer.txt" not in str(excinfo.value)

        # Non-regular files fail closed with a sanitized message.
        directory_client = RemoteAgentXMcpClient(
            backend.url, token_env=env, token_file=str(tmp_path)
        )
        with pytest.raises(TokenFileError) as excinfo:
            directory_client._request("scenarios")
        assert "regular file" in str(excinfo.value)
        assert str(tmp_path) not in str(excinfo.value)

        # Symlinks/reparse points fail closed.
        token_file.write_text(CANARY + "\n", encoding="ascii")
        link = tmp_path / "bearer-link.txt"
        created = False
        try:
            link.symlink_to(token_file)
            created = True
        except OSError:
            pass
        if created:
            link_client = RemoteAgentXMcpClient(
                backend.url, token_env=env, token_file=str(link)
            )
            with pytest.raises(TokenFileError) as excinfo:
                link_client._request("scenarios")
            assert "symbolic link" in str(excinfo.value)
            assert "bearer-link.txt" not in str(excinfo.value)
            assert CANARY not in str(excinfo.value)
        else:
            with monkeypatch.context() as patch:
                patch.setattr(
                    remote_module.os.path,
                    "islink",
                    lambda p: os.path.abspath(str(p))
                    == os.path.abspath(str(token_file)),
                )
                with pytest.raises(TokenFileError) as excinfo:
                    client._request("scenarios")
                assert "symbolic link" in str(excinfo.value)
                assert "bearer.txt" not in str(excinfo.value)
                assert CANARY not in str(excinfo.value)
        assert remote_module._read_token_file(str(token_file)) == CANARY
    finally:
        backend.close()


def test_remote_static_token_backwards_compatible(monkeypatch) -> None:
    env = "AGX4_STATIC_TOKEN_ENV"
    monkeypatch.delenv(env + "_FILE", raising=False)
    monkeypatch.delenv(env, raising=False)
    static = "static-token-0123456789"
    backend = _RotatingBackend()
    try:
        backend.holder["token"] = static
        client = RemoteAgentXMcpClient(backend.url, token_env=env, token=static)
        assert client._request("scenarios") == {"scenarios": []}
        monkeypatch.setenv(env, "different-env-token-0123456789")
        assert client._request("scenarios") == {"scenarios": []}
        with pytest.raises(BackendUnavailable):
            client.check_public({"detail": static})
    finally:
        backend.close()


def test_operator_token_env_rotation_rejects_old_token(tmp_path, monkeypatch) -> None:
    old = "explorer-token-alpha-0123456789"
    new = "explorer-token-beta-0123456789"
    monkeypatch.delenv("AGENTX_EXPLORER_TOKEN_FILE", raising=False)
    monkeypatch.setenv("AGENTX_EXPLORER_TOKEN", old)
    registry = _registry(tmp_path)
    state = tmp_path / "state"
    with running(
        serve(port=0, registry={}, registry_file=registry, state_dir=state)
    ) as server:
        status, body, raw = _http(
            server,
            "POST",
            "/api/products/reload-registry",
            {},
            {"X-AgentX-Token": old},
        )
        assert status == 200 and body["products_count"] == 1
        assert old not in raw

        monkeypatch.setenv("AGENTX_EXPLORER_TOKEN", new)
        assert server.current_token() == new
        status, _, raw = _http(
            server,
            "POST",
            "/api/products/reload-registry",
            {},
            {"X-AgentX-Token": old},
        )
        assert status == 401 and old not in raw and new not in raw
        status, body, raw = _http(
            server,
            "POST",
            "/api/products/reload-registry",
            {},
            {"Authorization": f"Bearer {new}"},
        )
        assert status == 200 and body["products_count"] == 1
        assert new not in raw

        status, _, raw = _http(
            server,
            "POST",
            "/api/products/ephemeral/offboard",
            {},
            {"X-AgentX-Token": old},
        )
        assert status == 401 and old not in raw
        status, body, raw = _http(
            server,
            "POST",
            "/api/products/ephemeral/offboard",
            {},
            {"X-AgentX-Token": new},
        )
        assert status == 200 and body["offboarded"] == ["ephemeral"]
        assert old not in raw and new not in raw

    persisted = _state_text(state)
    assert old not in persisted and new not in persisted


@pytest.mark.parametrize("mode", ["env_file", "explicit_file"])
def test_operator_token_file_rotation_rejects_old_token(
    tmp_path, monkeypatch, mode
) -> None:
    old = "explorer-file-token-alpha-0123456789"
    new = "explorer-file-token-beta-0123456789"
    token_file = tmp_path / "explorer-token.txt"
    token_file.write_text(old + "\n", encoding="ascii")
    monkeypatch.delenv("AGENTX_EXPLORER_TOKEN", raising=False)
    if mode == "env_file":
        monkeypatch.setenv("AGENTX_EXPLORER_TOKEN_FILE", str(token_file))
        serve_kwargs = {}
    else:
        monkeypatch.delenv("AGENTX_EXPLORER_TOKEN_FILE", raising=False)
        serve_kwargs = {"token_file": str(token_file)}
    registry = _registry(tmp_path)
    with running(serve(port=0, registry={}, registry_file=registry, **serve_kwargs)) as server:
        status, body, raw = _http(
            server,
            "POST",
            "/api/products/reload-registry",
            {},
            {"X-AgentX-Token": old},
        )
        assert status == 200 and body["products_count"] == 1 and old not in raw

        token_file.write_text(new + "\r\n", encoding="ascii")
        status, _, raw = _http(
            server,
            "POST",
            "/api/products/reload-registry",
            {},
            {"X-AgentX-Token": old},
        )
        assert status == 401 and old not in raw and new not in raw
        status, body, raw = _http(
            server,
            "POST",
            "/api/products/reload-registry",
            {},
            {"X-AgentX-Token": new},
        )
        assert status == 200 and body["products_count"] == 1
        assert old not in raw and new not in raw

        # Invalid token files fail closed with zero path or secret leakage.
        token_file.write_text("y" * (remote_module._MAX_TOKEN_BYTES + 1), encoding="ascii")
        status, _, raw = _http(
            server,
            "POST",
            "/api/products/reload-registry",
            {},
            {"X-AgentX-Token": new},
        )
        assert status == 401
        assert str(token_file) not in raw and new not in raw and old not in raw

        token_file.unlink()
        status, _, raw = _http(
            server,
            "POST",
            "/api/products/reload-registry",
            {},
            {"X-AgentX-Token": old},
        )
        assert status == 401
        assert str(token_file) not in raw and new not in raw and old not in raw


def test_operator_rejects_invalid_token_file_at_startup(tmp_path) -> None:
    missing = tmp_path / "missing-token.txt"
    with pytest.raises(ValueError) as excinfo:
        serve(port=0, registry={}, token_file=str(missing))
    message = str(excinfo.value)
    assert "missing-token.txt" not in message and str(tmp_path) not in message


def test_canary_redaction_headers_errors_and_redact_module(tmp_path, monkeypatch) -> None:
    # redact.py: vendor prefixes and headers never retain the canary.
    samples = [
        CANARY,
        f"Authorization: Bearer {CANARY}",
        f"Authorization: {CANARY}",
        f"Proxy-Authorization: Basic {CANARY}",
        f"X-API-Key: {CANARY}",
        f"X-AgentX-Token: {CANARY}",
        "sk" + "-" + CANARY.lower(),
        "AKIA" + "CANARY0123456789",
        "ASIA" + "CANARY0123456789",
        "xoxb" + "-" + CANARY.lower(),
        "gh" + "p_" + CANARY.replace("-", ""),
        "github" + "_pat_" + CANARY.replace("-", ""),
        json.dumps(
            {
                "headers": {
                    "Authorization": f"Bearer {CANARY}",
                    "X-API-Key": CANARY,
                    "X-AgentX-Token": CANARY,
                }
            }
        ),
        base64.b64encode(f"Authorization: Bearer {CANARY}".encode()).decode(),
        quote(f"Authorization: Bearer {CANARY}", safe=""),
    ]
    for sample in samples:
        redacted = redact_text(sample)
        assert CANARY.lower() not in redacted.lower(), sample
    assert REDACTED in redact_text(samples[1])

    custom = "opaque-custom-token-7Q9X2M"
    assert custom not in redact_text(f"value {custom}", extra_secrets=[custom])
    assert custom not in redact_text(quote(custom, safe=""), extra_secrets=[custom])
    value = redact_value(
        {"headers": {"X-AgentX-Token": CANARY}, "nested": [CANARY, f"Bearer {CANARY}"]},
        extra_secrets=[CANARY],
    )
    assert CANARY.lower() not in json.dumps(value).lower()
    headers = playground_redact.redact_headers(
        {
            "Authorization": f"Bearer {CANARY}",
            "X-Api-Key": CANARY,
            "X-AgentX-Token": CANARY,
            "Accept": "application/json",
        }
    )
    assert headers["Accept"] == "application/json"
    assert CANARY.lower() not in json.dumps(headers).lower()
    assert headers["Authorization"] == headers["X-Api-Key"] == REDACTED

    # Explorer HTTP errors, discovery responses and state files never echo canary
    # headers or credentials.
    operator = "explorer-token-alpha-0123456789"
    monkeypatch.delenv("AGENTX_EXPLORER_TOKEN_FILE", raising=False)
    monkeypatch.setenv("AGENTX_EXPLORER_TOKEN", operator)
    state = tmp_path / "state"
    with running(serve(port=0, state_dir=state)) as server:
        for header in (
            {"Authorization": f"Bearer {CANARY}"},
            {"X-API-Key": CANARY},
            {"X-AgentX-Token": CANARY},
        ):
            status, _, raw = _http(
                server, "POST", "/api/products/quickstart_release_gate/reset", {}, header
            )
            assert status == 401
            assert CANARY.lower() not in raw.lower()
            assert operator not in raw
        for path in ("/health", "/api/products", "/api/products/quickstart_release_gate/discover"):
            status, _, raw = _http(
                server, "GET", path, None, {"X-AgentX-Token": CANARY, "X-API-Key": CANARY}
            )
            assert status == 200
            assert CANARY.lower() not in raw.lower()
            assert operator not in raw
    assert CANARY.lower() not in _state_text(state).lower()

    # Remote transport errors and returned envelopes never echo the canary token.
    backend = _RotatingBackend()
    try:
        monkeypatch.delenv("AGX4_CANARY_FILE", raising=False)
        env = "AGX4_CANARY_TOKEN"
        monkeypatch.setenv(env, CANARY)
        backend.holder["token"] = CANARY
        client = RemoteAgentXMcpClient(backend.url, token_env=env)
        backend.holder["status"] = 500
        backend.holder["body"] = {"error": CANARY}
        backend.holder["headers"] = {"X-Echo": CANARY}
        with pytest.raises(BackendUnavailable) as excinfo:
            client._request("scenarios")
        assert CANARY.lower() not in str(excinfo.value).lower()
        result = client.call_tool("observe", {})
        assert CANARY.lower() not in json.dumps(result).lower()
        backend.holder["status"] = 200
        backend.holder["body"] = {"scenarios": [], "detail": f"Authorization: Bearer {CANARY}"}
        with pytest.raises(BackendUnavailable) as excinfo:
            client._request("scenarios")
        assert CANARY.lower() not in str(excinfo.value).lower()
        with pytest.raises(BackendUnavailable):
            client.check_public({"detail": CANARY})
    finally:
        backend.close()
