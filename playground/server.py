"""Loopback HTTP interface to trusted startup products."""

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
from collections import OrderedDict
from dataclasses import dataclass
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from sobol_agentx.feedback import BINDINGS

from ._http import strict_json
from .discovery import ROOT, SANDBOX, TOOL_REPORT_FEEDBACK, Probe, discover, factories
from .remote import (
    DEFAULT_TOKEN_ENV,
    NATIVE,
    UNAVAILABLE,
    BackendUnavailable,
    RemoteAgentXMcpClient,
)
from .runner import run


def results():
    path = ROOT / "benchmarks/s0-deterministic-results.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"rows": []}


def products(registry, discovery=None):
    discovery = discovery or {}
    return [
        {
            "id": key,
            "name": getattr(registry[key], "display_name", key.replace("_", " ").title()),
            # Legacy mode describes registration only. Listing never probes upstream.
            "mode": (mode := getattr(registry[key], "backend_mode", SANDBOX)),
            "registration_mode": mode,
            "last_discovery_mode": discovery.get(key, {}).get("agentx", {}).get("mode"),
        }
        for key in registry
    ]


@dataclass(frozen=True)
class LiveProductSpec:
    id: str
    url: str
    token_env: str = DEFAULT_TOKEN_ENV
    display_name: str | None = None
    route_prefix: str = "/v1/agentx/"


def parse_live_product_arg(raw):
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Empty live product specification")
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    if not parts or "=" not in parts[0]:
        raise ValueError("Expected id=url[,token_env=ENV][,name=Label]")
    product_id, url = parts[0].split("=", 1)
    product_id = product_id.strip()
    url = url.strip()
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", product_id) or not url:
        raise ValueError(f"Invalid live product id or url: {parts[0]}")
    token_env = DEFAULT_TOKEN_ENV
    display_name = None
    route_prefix = "/v1/agentx/"
    for item in parts[1:]:
        if "=" not in item:
            raise ValueError(f"Invalid live product option: {item}")
        key, value = (s.strip() for s in item.split("=", 1))
        if key == "token_env":
            token_env = value
        elif key in ("name", "display_name"):
            display_name = value or None
        elif key == "route_prefix":
            route_prefix = value
        else:
            raise ValueError(f"Unknown live product option: {key}")
    return LiveProductSpec(
        id=product_id,
        url=url,
        token_env=token_env,
        display_name=display_name,
        route_prefix=route_prefix,
    )


def _spec_from_mapping(item):
    if not isinstance(item, dict):
        raise ValueError("Live product entry must be a JSON object")
    allowed = {"id", "url", "token_env", "name", "display_name", "route_prefix"}
    if item.keys() - allowed:
        raise ValueError("Unknown field in live product entry")
    product_id = item.get("id")
    url = item.get("url")
    if (
        not isinstance(product_id, str)
        or not re.fullmatch(r"[a-z][a-z0-9_-]*", product_id)
        or not isinstance(url, str)
        or not url.strip()
    ):
        raise ValueError("Live product entry requires valid id and url")
    token_env = item.get("token_env", DEFAULT_TOKEN_ENV)
    display_name = item.get("display_name", item.get("name"))
    route_prefix = item.get("route_prefix", "/v1/agentx/")
    if display_name is not None and not isinstance(display_name, str):
        raise ValueError("Live product display_name must be a string")
    return LiveProductSpec(
        id=product_id,
        url=url.strip(),
        token_env=token_env,
        display_name=display_name,
        route_prefix=route_prefix,
    )


def parse_live_products_env(raw):
    if not raw or not raw.strip():
        return []
    text = raw.strip()
    if text.startswith("["):
        items = strict_json(text.encode("utf-8"))
        if not isinstance(items, list):
            raise ValueError("AGENTX_EXPLORER_LIVE_PRODUCTS JSON must be a list")
        return [_spec_from_mapping(item) for item in items]
    return [parse_live_product_arg(chunk) for chunk in text.split(";") if chunk.strip()]


def register_live_product(registry, spec):
    if isinstance(spec, str):
        spec = parse_live_product_arg(spec)
    elif isinstance(spec, dict):
        spec = _spec_from_mapping(spec)
    elif not isinstance(spec, LiveProductSpec):
        raise ValueError("Expected LiveProductSpec")
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", spec.id):
        raise ValueError(f"Invalid product id: {spec.id}")
    if spec.id in registry:
        raise ValueError(f"Duplicate product id: {spec.id}")
    label = spec.display_name or f"{spec.id.replace('_', ' ').title()} (Live)"
    client = RemoteAgentXMcpClient(
        spec.url,
        token_env=spec.token_env,
        route_prefix=spec.route_prefix,
        product_id=spec.id,
        display_name=label,
    )

    def live():
        return client

    live.backend_mode = NATIVE
    live.display_name = label
    registry[spec.id] = live
    return spec.id


class Handler(BaseHTTPRequestHandler):
    timeout = 15

    def log_message(self, *args):
        # Local requests can contain private query parameters or errors.
        pass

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
        if getattr(self, "local_session", False):
            self.send_header(
                "Set-Cookie",
                f"agentx_auth_{self.server.server_port}={self.server.session_token}; "
                "HttpOnly; SameSite=Strict; Path=/api/products/",
            )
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
            if self.server.local_session:
                self.local_session = True
            return self.send(self.server.html)
        if get and path in ("/health", "/api/health"):
            return self.send(
                {
                    "status": "ok",
                    "products_count": len(registry),
                    "token_required": not self.server.local_session,
                }
            )
        if get and path == "/api/products":
            return self.send(products(registry, self.server.discovery))
        if get and path == "/api/session":
            return self.send({"token_required": not self.server.local_session})
        if get and path == "/api/s0/results":
            return self.send(results())
        parts = path.split("/")
        if len(parts) != 5 or parts[1:3] != ["api", "products"] or parts[3] not in registry:
            return self.send({"error": "Unknown endpoint"}, 404)
        key, action = parts[3:]
        if action not in (("discover",) if get else ("run", "reset", "feedback")):
            return self.send({"error": "Invalid method"}, 405)
        native = getattr(registry[key], "backend_mode", None) == NATIVE
        if get:
            with self.server.discovery_locks[key]:
                if native:
                    self.server.discovery.pop(key, None)
                if key not in self.server.discovery:
                    app = registry[key]()
                    agentx = discover(app)
                    views = {
                        "agentx": agentx,
                        "baseline": discover(
                            app, "baseline", native_spec=agentx if native else None
                        ),
                    }
                    self.server.discovery[key] = views
                response = self.server.discovery[key]
            return self.send(response)

        if not get:
            supplied = self.headers.get("X-AgentX-Token", "")
            if not supplied:
                auth_header = self.headers.get("Authorization", "")
                if auth_header.startswith("Bearer "):
                    supplied = auth_header[7:].strip()
            if self.server.local_session and not supplied:
                cookie = SimpleCookie(self.headers.get("Cookie", "")).get(f"agentx_auth_{port}")
                supplied = cookie.value if cookie else ""
            if not supplied.isascii() or not hmac.compare_digest(supplied, self.server.session_token):
                return self.send({"error": "Valid session token required"}, 401)
        length = int(self.headers.get("Content-Length", 0))
        if not 0 < length <= 65536 or self.headers.get_content_type() != "application/json":
            return self.send({"error": "Expected a JSON body up to 64 KiB"}, 400)
        data = strict_json(self.rfile.read(length))
        if not isinstance(data, dict):
            raise ValueError
        if native:
            registry[key]().check_public(data)
        if native and action == "reset":
            with self.server.discovery_locks[key]:
                self.server.discovery.pop(key, None)
            return self.send({"reset": True, "mode": "LIVE_READ_ONLY_CACHE_CLEAR"})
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
                allowed = {"category", "summary", "severity", *BINDINGS}
                if native:
                    allowed.update({"scenario_id", "tool_name", "correlation_id", "input_excerpt"})
                if data.keys() - allowed:
                    raise ValueError
                response = Probe(app).call(TOOL_REPORT_FEEDBACK, data)
            else:
                if data.keys() - {"scenario", "view", "example", "counter", "arguments"}:
                    raise ValueError
                response = run(app, **data)
        if native and (
            response.get("code") == "BACKEND_UNAVAILABLE"
            or response.get("result", {}).get("code") == "BACKEND_UNAVAILABLE"
        ):
            raise BackendUnavailable
        self.send(response)

    def do_GET(self):
        try:
            self.dispatch()
        except BackendUnavailable:
            self.send(UNAVAILABLE, 503)
        except (ValueError, TypeError, KeyError, RecursionError):
            self.send({"error": "Invalid sandbox request"}, 400)
        except Exception:
            self.send({"error": "Sandbox execution failed"}, 500)

    do_POST = do_GET


class _SandboxHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(
    host="127.0.0.1",
    port=18445,
    registry=None,
    shadowpacer_url=None,
    live_products=None,
    api_token=None,
):
    if host not in {"127.0.0.1", "localhost"}:
        raise ValueError("Loopback only")
    registry = factories() if registry is None else dict(registry)
    if shadowpacer_url is not None:
        register_live_product(
            registry,
            LiveProductSpec(
                id="shadowpacer_live",
                url=shadowpacer_url,
                token_env="SHADOWPACER_CONTROL_TOKEN",
                display_name="Shadow Pacer (Live)",
            ),
        )
    for spec in live_products or ():
        register_live_product(registry, spec)
    server = _SandboxHTTPServer((host, port), Handler)
    server.registry = registry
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
    token = api_token if api_token is not None else os.environ.get("AGENTX_EXPLORER_TOKEN")
    server.local_session = token is None
    if server.local_session:
        token = secrets.token_urlsafe(32)
    if not isinstance(token, str) or not re.fullmatch(r"[!-~]{16,256}", token):
        raise ValueError("Invalid Explorer session token")
    server.session_token = token
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=18445, type=int)
    parser.add_argument(
        "--shadowpacer-url", default=os.environ.get("AGENTX_EXPLORER_SHADOWPACER_URL")
    )
    parser.add_argument(
        "--live-product",
        action="append",
        default=[],
        help="Repeatable live loopback product: id=http://127.0.0.1:PORT[,token_env=ENV][,name=Label]",
    )
    args = parser.parse_args()
    specs = parse_live_products_env(os.environ.get("AGENTX_EXPLORER_LIVE_PRODUCTS", ""))
    specs.extend(parse_live_product_arg(item) for item in args.live_product)
    with serve(
        host=args.host,
        port=args.port,
        shadowpacer_url=args.shadowpacer_url,
        live_products=specs,
    ) as server:
        server.serve_forever()
