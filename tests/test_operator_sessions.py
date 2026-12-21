import json
import secrets
import threading
from http.client import HTTPConnection

import pytest
from playground.server import serve

SESSION = "/api/session"
LOGIN = SESSION + "/login"
LOGOUT = SESSION + "/logout"
RESET = "/api/products/quickstart_release_gate/reset"


@pytest.fixture
def operator(tmp_path):
    token = secrets.token_urlsafe(32)
    path = tmp_path / "operator"
    path.write_text(token, encoding="ascii")
    with serve(port=0, token_file=path) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield server.server_port, token, path
        finally:
            server.shutdown()
            thread.join(timeout=5)


def request(port, route, body=None, *, status=200, cookie=None, **headers):
    if route != SESSION:
        headers.setdefault("Origin", f"http://127.0.0.1:{port}")
        if headers["Origin"] is None:
            del headers["Origin"]
    if cookie:
        headers["Cookie"] = cookie
    if body is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(body)
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("GET" if route == SESSION else "POST", route, body, headers)
        response = conn.getresponse()
        raw = response.read()
        assert response.status == status
        assert response.getheader("Cache-Control") == "no-store"
        return json.loads(raw), response.getheader("Set-Cookie")
    finally:
        conn.close()


def login(port, token):
    result, header = request(port, LOGIN, {"token": token})
    assert result == {"authenticated": True, "token_required": True}
    cookie, flags = header.split("; ", 1)
    assert flags == "HttpOnly; SameSite=Strict; Path=/api/"
    assert cookie.startswith(f"agentx_op_{port}=")
    assert token not in header
    assert len(cookie.split("=", 1)[1]) == 43
    return cookie


def test_login_logout_and_replay(operator):
    port, token, _ = operator
    signed_out = {"authenticated": False, "token_required": True}
    assert request(port, SESSION) == (signed_out, None)
    cookie = login(port, token)
    assert request(port, SESSION, cookie=cookie)[0] == dict(signed_out, authenticated=True)
    assert request(port, RESET, {}, cookie=cookie)[0]["reset"]
    assert request(port, LOGOUT, cookie=cookie) == (
        signed_out,
        f"agentx_op_{port}=; HttpOnly; SameSite=Strict; Path=/api/; Max-Age=0",
    )
    assert request(port, SESSION, cookie=cookie)[0] == signed_out
    request(port, RESET, {}, cookie=cookie, status=401)
    assert request(port, LOGOUT)[0] == signed_out


def test_credentials_and_origin(operator):
    port, token, _ = operator
    for data in (None, {}, {"token": 1}, {"token": "wrong"}, {"token": "bad\u2603"}):
        result, header = request(port, LOGIN, data, status=401)
        assert header is None
        assert result == {"error": "Valid session token required"}
    for headers in ({"Authorization": "Bearer " + token}, {"X-AgentX-Token": token}):
        assert request(port, LOGIN, **headers)[0]["authenticated"]
        assert request(port, RESET, {}, Origin=None, **headers)[0]["reset"]
    cookie = login(port, token)
    for route in (LOGIN, LOGOUT):
        for headers in ({"Origin": "https://example.org"}, {"Host": "example.org"}):
            assert (
                request(port, route, {"token": token}, cookie=cookie, status=403, **headers)[1]
                is None
            )
    assert request(port, SESSION, cookie=cookie)[0]["authenticated"]


def test_rotation_evicts_on_both_routes(operator):
    port, old, path = operator
    first, second = login(port, old), login(port, old)
    assert first != second
    new = secrets.token_urlsafe(32)
    path.write_text(new, encoding="ascii")
    request(port, RESET, {}, cookie=first, status=401)
    assert not request(port, SESSION, cookie=second)[0]["authenticated"]
    request(port, LOGIN, {"token": old}, status=401)
    request(port, RESET, {}, cookie=login(port, new))
    path.write_text(old, encoding="ascii")
    for cookie in (first, second):
        request(port, RESET, {}, cookie=cookie, status=401)


def test_oldest_session_evicted(operator):
    port, token, _ = operator
    cookies = [login(port, token) for _ in range(65)]
    request(port, RESET, {}, cookie=cookies[0], status=401)
    for cookie in (cookies[1], cookies[-1]):
        request(port, RESET, {}, cookie=cookie)


@pytest.mark.parametrize("origin", [None, "", "null", "https://example.org", "http://localhost:1"])
def test_origin_required(operator, origin):
    port, token, _ = operator
    cookie = login(port, token)
    for route in (LOGIN, LOGOUT, RESET):
        headers = {"Origin": origin}
        if route != RESET:
            headers["X-AgentX-Token"] = token
        assert request(port, route, {}, cookie=cookie, status=403, **headers) == (
            {"error": "Local origin required"},
            None,
        )
    if origin is not None:
        request(port, RESET, {}, status=403, Origin=origin, **{"X-AgentX-Token": token})
    assert request(port, SESSION, cookie=cookie)[0]["authenticated"]


def test_malformed_cookie(operator):
    port, token, _ = operator
    malformed = login(port, token) + "; bad@key=x"
    assert not request(port, SESSION, cookie=malformed)[0]["authenticated"]
    request(port, RESET, {}, cookie=malformed, status=401)


def test_login_body_limit(operator):
    port, token, _ = operator
    request(port, LOGIN, {"token": "x" * 65537}, status=413)
    for length, status in (("65537", 413), ("-1", 400), ("invalid", 400)):
        headers = {"Content-Length": length, "X-AgentX-Token": token}
        assert request(port, LOGIN, status=status, **headers)[1] is None


def test_relogin_revokes_previous_cookie(operator):
    port, token, _ = operator
    old = login(port, token)
    _, header = request(port, LOGIN, {"token": token}, cookie=old)
    new = header.split(";", 1)[0]
    assert new != old
    request(port, RESET, {}, cookie=old, status=401)
    request(port, RESET, {}, cookie=new)
