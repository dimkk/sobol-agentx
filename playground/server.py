"""Local-only HTTP interface to trusted sandbox factories."""

import argparse
import base64
import hashlib
import json
import re
import secrets
import threading
from collections import OrderedDict
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .discovery import ROOT, SANDBOX, TOOL_REPORT_FEEDBACK, Probe, discover, factories
from .runner import run


def results():
    path = ROOT / "benchmarks/s0-deterministic-results.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"rows": []}


def products(registry):
    return [
        {
            "id": key,
            "name": key.replace("_", " ").title(),
            "mode": getattr(registry[key], "backend_mode", SANDBOX),
        }
        for key in registry
    ]


class Handler(BaseHTTPRequestHandler):
    timeout = 15

    def end_headers(self):
        self.send_header("Content-Security-Policy", self.server.csp)
        self.send_header("Permissions-Policy", "geolocation=(), microphone=(), camera=(), usb=()")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def send(self, value, status=200):
        html = isinstance(value, bytes)
        body = value if html else json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header(
            "Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8"
        )
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        if hasattr(self, "sid"):
            self.send_header("Set-Cookie", f"agentx={self.sid}; HttpOnly; SameSite=Strict; Path=/")
        self.end_headers()
        self.wfile.write(body)

    def dispatch(self):
        host = self.headers.get("Host", "")
        port = self.server.server_port
        if (
            host not in (f"127.0.0.1:{port}", f"localhost:{port}")
            or self.headers.get("Origin", "http://" + host) != "http://" + host
        ):
            return self.send({"error": "Local origin required"}, 403)
        path = urlsplit(self.path).path
        registry = self.server.registry
        get = self.command == "GET"
        if get and path == "/":
            return self.send(self.server.html)
        if get and path == "/api/products":
            return self.send(products(registry))
        if get and path == "/api/s0/results":
            return self.send(results())
        parts = path.split("/")
        if len(parts) != 5 or parts[1:3] != ["api", "products"] or parts[3] not in registry:
            return self.send({"error": "Unknown endpoint"}, 404)
        key, action = parts[3:]
        if action not in (("discover",) if get else ("run", "reset", "feedback")):
            return self.send({"error": "Invalid method"}, 405)
        if get:
            with self.server.discovery_locks[key]:
                if key not in self.server.discovery:
                    app = registry[key]()
                    self.server.discovery[key] = {
                        view: discover(app, view) for view in ("agentx", "baseline")
                    }
                response = self.server.discovery[key]
            return self.send(response)

        length = int(self.headers.get("Content-Length", 0))
        if not 0 < length <= 65536 or self.headers.get_content_type() != "application/json":
            return self.send({"error": "Expected a JSON body up to 64 KiB"}, 400)
        data = json.loads(self.rfile.read(length))
        if not isinstance(data, dict):
            raise ValueError
        with self.server.lock:
            sessions = self.server.sessions
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get("agentx")
            self.sid = (
                cookie.value if cookie and cookie.value in sessions else secrets.token_urlsafe(24)
            )
            lock, store = sessions.setdefault(self.sid, (threading.Lock(), {}))
            sessions.move_to_end(self.sid)
            if len(sessions) > 64:
                sessions.popitem(last=False)
        with lock:
            if key not in store or action == "reset":
                store[key] = registry[key]()
            app = store[key]
            if action == "reset":
                response = {"reset": True}
            elif action == "feedback":
                if data.keys() - {"category", "summary", "severity"}:
                    raise ValueError
                response = Probe(app).call(TOOL_REPORT_FEEDBACK, data)
            else:
                if data.keys() - {"scenario", "view", "example", "counter", "arguments"}:
                    raise ValueError
                response = run(app, **data)
        self.send(response)

    def do_GET(self):
        try:
            self.dispatch()
        except (ValueError, TypeError, KeyError, RecursionError):
            self.send({"error": "Invalid sandbox request"}, 400)
        except Exception:
            self.send({"error": "Sandbox execution failed"}, 500)

    do_POST = do_GET


class _SandboxHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(host="127.0.0.1", port=18445, registry=None):
    if host not in {"127.0.0.1", "localhost"}:
        raise ValueError("Loopback only")
    server = _SandboxHTTPServer((host, port), Handler)
    server.registry = factories() if registry is None else registry
    server.html = (ROOT / "playground/static/index.html").read_bytes().replace(b"\r\n", b"\n")

    def digest(tag):
        (block,) = re.findall(b"<" + tag + b">(.*?)</" + tag + b">", server.html, re.S)
        return base64.b64encode(hashlib.sha256(block).digest()).decode("ascii")

    server.csp = (
        "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; "
        f"connect-src 'self'; style-src 'sha256-{digest(b'style')}'; script-src 'sha256-{digest(b'script')}'"
    )
    server.discovery = {}
    server.discovery_locks = {key: threading.Lock() for key in server.registry}
    server.sessions = OrderedDict()
    server.lock = threading.Lock()
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=18445, type=int)
    with serve(**vars(parser.parse_args())) as server:
        server.serve_forever()
