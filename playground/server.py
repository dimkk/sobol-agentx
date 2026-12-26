"""Loopback HTTP interface to trusted startup products."""

import argparse
import base64
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import signal
import threading
import time
from collections import Counter, OrderedDict
from contextlib import ExitStack
from dataclasses import dataclass
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from sobol_agentx.feedback import BINDINGS

from ._http import strict_json
from .contract_bridge import (
    MAX_REGISTRY_BYTES,
    READ_ONLY_PROVENANCE,
    ContractBundleClient,
    ContractBundleError,
    check_no_link_components,
    load_bundle,
    read_file_bounded,
    resolve_registry_member,
)
from .discovery import (
    ORIGIN_BUILTIN_LIVE,
    ORIGIN_BUILTIN_SANDBOX,
    ORIGIN_REGISTRY_CONTRACT_BUNDLE,
    ORIGIN_REGISTRY_LIVE,
    PRODUCT_ID,
    ROOT,
    SANDBOX,
    SCENARIO_ID,
    TOOL_REPORT_FEEDBACK,
    Probe,
    brief_index,
    compact_json,
    discover,
    factories,
    scenario_detail,
)
from .redact import redact_text
from .remote import (
    DEFAULT_TOKEN_ENV,
    NATIVE,
    UNAVAILABLE,
    BackendUnavailable,
    RemoteAgentXMcpClient,
    read_token_file,
    request_timeout,
)
from .runner import run
from .runtime_state import ExplorerState, utc_now

SNAPSHOT_SCHEMA_VERSION = "explorer_snapshot_v1"
MAX_EXTERNAL_HEALTH_BYTES = 256 * 1024
INITIAL_PROBE_TIMEOUT_SECONDS = 2.0


def results():
    path = ROOT / "benchmarks/s0-deterministic-results.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"rows": []}


def products(registry, discovery=None, degraded=()):
    discovery = discovery or {}
    rows = []
    for key in registry:
        product = registry[key]
        mode = getattr(product, "backend_mode", SANDBOX)
        origin = getattr(product, "origin", None)
        if not isinstance(origin, str) or not origin:
            origin = ORIGIN_BUILTIN_LIVE if mode == NATIVE else ORIGIN_BUILTIN_SANDBOX
        entry = discovery.get(key)
        agentx = entry.get("agentx") if isinstance(entry, dict) else None
        last_mode = agentx.get("mode") if isinstance(agentx, dict) else None
        effective_mode = (
            "DEGRADED_UNKNOWN"
            if key in degraded
            or (isinstance(entry, dict) and "agentx" in entry and _is_degraded_discovery(agentx))
            else mode
        )
        row = {
            "id": key,
            "name": getattr(product, "display_name", key.replace("_", " ").title()),
            "mode": effective_mode,
            "effective_mode": effective_mode,
            "registration_mode": mode,
            "origin": origin,
            "last_discovery_mode": last_mode,
        }
        status_note = getattr(product, "status_note", None)
        if status_note:
            row["status_note"] = status_note
        rows.append(row)
    return rows


def _health_payload(server):
    return {
        "status": "ok",
        "pid": os.getpid(),
        "started_at_utc": server.started_at_utc,
        "uptime_seconds": int(time.monotonic() - server.started),
        "release_sha": server.release_sha,
        "state_dir_enabled": server.state is not None,
        "products_by_origin": server.origins,
        "degraded_products": len(server.degraded),
        "products_count": len(server.registry),
        "token_required": not server.local_session,
    }


_HEALTH_SECRET_MARKERS = (
    "token", "secret", "password", "passwd", "credential", "authorization",
    "cookie", "apikey", "privatekey", "accesskey", "session",
)
_HEALTH_PATH_KEYS = frozenset({"file", "filename", "filepath", "dir", "directory", "path", "paths"})


def _is_secret_health_key(name):
    compact = re.sub(r"[^a-z0-9]", "", name.lower())
    return (
        compact == "key"
        or compact == "auth"
        or compact.endswith("key")
        or any(marker in compact for marker in _HEALTH_SECRET_MARKERS)
    )


def _is_path_health_key(name):
    compact = re.sub(r"[^a-z0-9]", "", name.lower())
    return compact in _HEALTH_PATH_KEYS or compact.endswith(
        ("path", "paths", "filepath", "filename")
    )


def _clean_external_health(document, extra_secrets=()):
    budget = [0]

    def clean(value, depth):
        budget[0] += 1
        if depth > 16 or budget[0] > 4096:
            raise ValueError("External health document too complex")
        if isinstance(value, dict):
            result = {}
            for key, item in value.items():
                name = str(key)
                if _is_secret_health_key(name) or _is_path_health_key(name):
                    continue
                safe_name = redact_text(name, extra_secrets)
                if _is_secret_health_key(safe_name) or _is_path_health_key(safe_name):
                    continue
                result[safe_name] = clean(item, depth + 1)
            return result
        if isinstance(value, (list, tuple)):
            if len(value) > 1024:
                raise ValueError("External health document too complex")
            return [clean(item, depth + 1) for item in value]
        if isinstance(value, str):
            return redact_text(value, extra_secrets)
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError("Unsupported external health value")
            return value
        if value is None or isinstance(value, (bool, int)):
            return value
        raise ValueError("Unsupported external health value")

    return clean(document, 0)


def _reject_json_constant(token):
    raise ValueError(f"Invalid JSON constant: {token}")


def read_external_health(path):
    if path is None:
        return None
    try:
        raw = read_file_bounded(path, MAX_EXTERNAL_HEALTH_BYTES, label="External health file")
    except ContractBundleError as exc:
        detail = str(exc)
        if "maximum allowed size" in detail:
            reason = "too_large"
        elif "symbolic links" in detail or "regular file" in detail:
            reason = "not_regular_file"
        else:
            reason = "unavailable"
        return {"status": "unavailable", "reason": reason}
    try:
        document = json.loads(
            raw.decode("utf-8"), parse_constant=_reject_json_constant
        )
    except (UnicodeDecodeError, ValueError, RecursionError):
        return {"status": "unavailable", "reason": "invalid_json"}
    if not isinstance(document, dict):
        return {"status": "unavailable", "reason": "invalid_document"}
    raw_path = os.fspath(path)
    extra_secrets = tuple(
        value for value in (raw_path, os.path.abspath(raw_path)) if value
    )
    try:
        return _clean_external_health(document, extra_secrets)
    except (ValueError, RecursionError):
        return {"status": "unavailable", "reason": "invalid_document"}


def _normalized_probe_cooldown(cooldown_seconds):
    if isinstance(cooldown_seconds, bool) or not isinstance(
        cooldown_seconds, (int, float)
    ):
        return 60.0
    try:
        value = float(cooldown_seconds)
    except OverflowError:
        return 60.0
    if not math.isfinite(value):
        return 60.0
    return max(0.0, value)


def _normalized_probe_timeout(timeout_seconds):
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)):
        return INITIAL_PROBE_TIMEOUT_SECONDS
    try:
        value = float(timeout_seconds)
    except OverflowError:
        return INITIAL_PROBE_TIMEOUT_SECONDS
    if not math.isfinite(value) or value <= 0:
        return INITIAL_PROBE_TIMEOUT_SECONDS
    return value


def _is_degraded_discovery(agentx):
    if not isinstance(agentx, dict):
        return True
    mode = agentx.get("mode")
    return not isinstance(mode, str) or mode == "DEGRADED_UNKNOWN" or mode.startswith("DEGRADED")


def _mark_initial_probe_error(server, key, gate, degraded_ids):
    with server.lock:
        if server.product_locks.get(key) is not gate:
            return
        server.discovery.pop(key, None)
        server.degraded.add(key)
    if server.state:
        server.state.event("discovery_error", key)
    degraded_ids.append(key)


def initial_probe_native_products(server, *, timeout_seconds=INITIAL_PROBE_TIMEOUT_SECONDS):
    """Probe configured native live products on cold start without crashing startup."""
    timeout = _normalized_probe_timeout(timeout_seconds)
    deadline = time.monotonic() + timeout
    degraded_ids = []
    with server.lock:
        targets = [
            (key, factory, server.product_locks.get(key))
            for key, factory in server.registry.items()
            if getattr(factory, "backend_mode", None) == NATIVE
            and server.product_locks.get(key) is not None
        ]
    for key, factory, gate in targets:
        if not gate.acquire(blocking=False):
            continue
        try:
            with server.lock:
                if (
                    server.product_locks.get(key) is not gate
                    or server.registry.get(key) is not factory
                ):
                    continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _mark_initial_probe_error(server, key, gate, degraded_ids)
                continue
            try:
                with request_timeout(remaining):
                    app = factory()
                    agentx = discover(app)
                    if not isinstance(agentx, dict):
                        _mark_initial_probe_error(server, key, gate, degraded_ids)
                        continue
                    degraded = _is_degraded_discovery(agentx)
                    views = {
                        "agentx": agentx,
                        "baseline": discover(app, "baseline", native_spec=agentx),
                    }
            except Exception:
                _mark_initial_probe_error(server, key, gate, degraded_ids)
                continue
            with server.lock:
                if server.product_locks.get(key) is not gate:
                    continue
                server.discovery[key] = views
                if degraded:
                    server.degraded.add(key)
                else:
                    server.degraded.discard(key)
                    server._degraded_probe_at.pop(key, None)
            if degraded:
                if server.state:
                    server.state.event("discovery_degraded", key)
                degraded_ids.append(key)
        finally:
            gate.release()
    return degraded_ids


def probe_degraded_native_products(server, *, cooldown_seconds=60.0, now_fn=time.monotonic):
    """Rediscover degraded native live products without blocking requests."""
    cooldown_seconds = _normalized_probe_cooldown(cooldown_seconds)
    recovered = []
    now = now_fn()
    with server.lock:
        eligible = []
        for key in list(server.degraded):
            factory = server.registry.get(key)
            if getattr(factory, "backend_mode", None) != NATIVE:
                continue
            last = server._degraded_probe_at.get(key, float("-inf"))
            if now - last < cooldown_seconds:
                continue
            gate = server.product_locks.get(key)
            if gate is not None:
                eligible.append((key, factory, gate))
    for key, factory, gate in eligible:
        if not gate.acquire(blocking=False):
            continue
        try:
            with server.lock:
                if server.product_locks.get(key) is not gate or key not in server.degraded:
                    continue
                server._degraded_probe_at[key] = now_fn()
            try:
                app = factory()
                agentx = discover(app)
                if not isinstance(agentx, dict):
                    continue
                views = {
                    "agentx": agentx,
                    "baseline": discover(app, "baseline", native_spec=agentx),
                }
            except Exception:
                continue
            degraded = _is_degraded_discovery(agentx)
            recovered_now = False
            with server.lock:
                if server.product_locks.get(key) is not gate:
                    continue
                server.discovery[key] = views
                if degraded:
                    server.degraded.add(key)
                else:
                    server.degraded.discard(key)
                    server._degraded_probe_at.pop(key, None)
                    recovered.append(key)
                    recovered_now = True
            if recovered_now and server.state:
                server.state.event("discovery_recovered", key)
        finally:
            gate.release()
    return recovered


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
    if not PRODUCT_ID.fullmatch(product_id) or not url:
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
        or not PRODUCT_ID.fullmatch(product_id)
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


def register_live_product(registry, spec, *, origin=ORIGIN_BUILTIN_LIVE):
    if isinstance(spec, str):
        spec = parse_live_product_arg(spec)
    elif isinstance(spec, dict):
        spec = _spec_from_mapping(spec)
    elif not isinstance(spec, LiveProductSpec):
        raise ValueError("Expected LiveProductSpec")
    if not PRODUCT_ID.fullmatch(spec.id):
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
    client.origin = origin

    def live():
        return client

    live.backend_mode = NATIVE
    live.display_name = label
    live.registration = spec
    live.origin = origin
    registry[spec.id] = live
    return spec.id


@dataclass(frozen=True)
class ContractProductSpec:
    id: str
    bundle_path: str
    provenance: str | None = None
    display_name: str | None = None
    feedback_path: str | None = None
    status_note: str | None = None


def _resolve_registry_path(registry_dir, raw, *, label="Registry path"):
    return resolve_registry_member(registry_dir, raw, label=label)


def _contract_spec_from_mapping(item, registry_dir):
    if not isinstance(item, dict):
        raise ContractBundleError("Contract product entry must be a JSON object")
    allowed = {
        "type",
        "id",
        "display_name",
        "name",
        "bundle_path",
        "provenance",
        "feedback_path",
        "status_note",
    }
    if item.keys() - allowed:
        raise ContractBundleError("Unknown field in contract product entry")
    product_id = item.get("id")
    bundle_raw = item.get("bundle_path")
    if (
        not isinstance(product_id, str)
        or not PRODUCT_ID.fullmatch(product_id)
        or not isinstance(bundle_raw, str)
        or not bundle_raw.strip()
    ):
        raise ContractBundleError("Contract product entry requires valid id and bundle_path")
    provenance = item.get("provenance")
    if provenance is not None:
        if not isinstance(provenance, str) or provenance not in READ_ONLY_PROVENANCE:
            raise ContractBundleError(
                "Contract product provenance must be one of "
                + ", ".join(sorted(READ_ONLY_PROVENANCE))
            )
    display_name = item.get("display_name", item.get("name"))
    if display_name is not None and (not isinstance(display_name, str) or not display_name):
        raise ContractBundleError("Contract product display_name must be a non-empty string")
    feedback_raw = item.get("feedback_path")
    if feedback_raw is not None and (not isinstance(feedback_raw, str) or not feedback_raw.strip()):
        raise ContractBundleError("Contract product feedback_path must be a non-empty string")
    status_note = item.get("status_note")
    if status_note is not None and not isinstance(status_note, str):
        raise ContractBundleError("Contract product status_note must be a string")
    bundle_path = _resolve_registry_path(
        registry_dir, bundle_raw.strip(), label="Contract bundle path"
    )
    feedback_path = (
        _resolve_registry_path(registry_dir, feedback_raw.strip(), label="Feedback path")
        if feedback_raw is not None
        else None
    )
    return ContractProductSpec(
        id=product_id,
        bundle_path=str(bundle_path),
        provenance=provenance,
        display_name=display_name,
        feedback_path=str(feedback_path) if feedback_path is not None else None,
        status_note=status_note or None,
    )


def register_contract_product(registry, spec, registry_dir):
    if isinstance(spec, dict):
        spec = _contract_spec_from_mapping(spec, registry_dir)
    elif not isinstance(spec, ContractProductSpec):
        raise ContractBundleError("Expected ContractProductSpec")
    if not PRODUCT_ID.fullmatch(spec.id):
        raise ContractBundleError(f"Invalid product id: {spec.id}")
    if spec.id in registry:
        raise ContractBundleError(f"Duplicate product id: {spec.id}")
    if spec.provenance == "LIVE":
        raise ContractBundleError("File-backed contract bundle cannot claim provenance LIVE")
    bundle = load_bundle(spec.bundle_path)
    if spec.provenance is not None and spec.provenance != bundle["provenance"]:
        raise ContractBundleError(
            "Contract registry provenance must match the compiled bundle provenance"
        )
    registry[spec.id] = _contract_factory(spec, bundle)
    return spec.id


def _contract_factory(spec, bundle, *, state_feedback=None):
    label = spec.display_name or bundle["contract"].get("display_name")
    client = ContractBundleClient(
        bundle,
        product_id=spec.id,
        display_name=label,
        feedback_path=spec.feedback_path or state_feedback,
        private_feedback=state_feedback is not None,
        status_note=spec.status_note,
        bundle_path=spec.bundle_path,
    )

    def contract():
        return client

    contract.backend_mode = client.provenance
    contract.display_name = client.display_name
    contract.status_note = spec.status_note
    contract.registration = (spec, bundle)
    contract.feedback_path = spec.feedback_path or state_feedback
    contract.origin = ORIGIN_REGISTRY_CONTRACT_BUNDLE
    return contract


def register_registry_file(registry, path, *, metadata=None):
    """Load a JSON registry with live and read-only contract products fail-closed."""
    registry_path = Path(path)
    raw = read_file_bounded(registry_path, MAX_REGISTRY_BYTES, label="Registry file")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContractBundleError(f"Registry file must be valid UTF-8 JSON: {exc}") from None
    if isinstance(document, list):
        items = document
    elif isinstance(document, dict):
        allowed = {"products", "entries", "version", "schema_version", "name"}
        if document.keys() - allowed:
            raise ContractBundleError("Unknown field in registry file")
        key = "products" if "products" in document else "entries"
        if key not in document or not isinstance(document[key], list):
            raise ContractBundleError("Registry file requires a products or entries list")
        items = document[key]
    else:
        raise ContractBundleError("Registry file must be a JSON object or array")
    registry_dir = check_no_link_components(
        Path(os.path.abspath(str(registry_path))).parent, label="Registry directory"
    )
    staged = dict(registry)
    added = []
    for item in items:
        if not isinstance(item, dict):
            raise ContractBundleError("Registry entry must be a JSON object")
        entry_type = item.get("type")
        if entry_type == "live":
            live_item = {key: value for key, value in item.items() if key != "type"}
            spec = _spec_from_mapping(live_item)
            added.append(
                register_live_product(staged, spec, origin=ORIGIN_REGISTRY_LIVE)
            )
        elif entry_type == "contract":
            spec = _contract_spec_from_mapping(item, registry_dir)
            added.append(register_contract_product(staged, spec, registry_dir))
        else:
            raise ContractBundleError("Registry entry type must be 'live' or 'contract'")
    if metadata is not None:
        metadata.update(sha256=hashlib.sha256(raw).hexdigest())
    for product_id in added:
        registry[product_id] = staged[product_id]
    return added


def _configure_feedback(registry, state_dir):
    """Attach private bundle sinks and prevent collisions with state writes."""
    if state_dir is None:
        return
    root = Path(state_dir).absolute()
    explicit = {
        Path(factory.feedback_path)
        for factory in registry.values() if getattr(factory, "feedback_path", None)
    }
    for key, factory in registry.items():
        feedback = getattr(factory, "feedback_path", None)
        if feedback is None and getattr(factory, "origin", None) == ORIGIN_REGISTRY_CONTRACT_BUNDLE:
            spec, bundle = factory.registration
            # IDs already match PRODUCT_ID. Exclude DOS devices on all hosts.
            if re.fullmatch(r"con|prn|aux|nul|com[1-9]|lpt[1-9]", spec.id):
                raise ValueError("Reserved feedback filename")
            path = check_no_link_components(
                root / "feedback" / f"{spec.id}.jsonl", label="Feedback path"
            )
            if path in explicit:
                raise ValueError("Conflicting product feedback paths")
            registry[key] = _contract_factory(spec, bundle, state_feedback=path)
        elif feedback and Path(feedback).is_relative_to(root):
            relative = Path(feedback).relative_to(root)
            if relative in {
                Path("manifest.json"), Path("explorer.pid"), Path(".explorer.lock"),
                Path("logs/explorer.jsonl"), Path("logs/explorer.jsonl.1"),
            } or relative.parent == Path("sessions"):
                raise ValueError("Feedback path conflicts with Explorer state")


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

    def send(self, value, status=200, *, operator_cookie=None, compact=False):
        html = isinstance(value, bytes)
        if html:
            body = value
        elif compact:
            body = compact_json(value)
        else:
            body = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header(
            "Content-Type", ("text/html" if html else "application/json") + "; charset=utf-8"
        )
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        if operator_cookie is not None:
            expiry = "" if operator_cookie else "; Max-Age=0"
            self.send_header(
                "Set-Cookie",
                f"agentx_op_{self.server.server_port}={operator_cookie}; "
                f"HttpOnly; SameSite=Strict; Path=/api/{expiry}",
            )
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

    def header_token(self):
        token = self.headers.get("X-AgentX-Token", "")
        auth = self.headers.get("Authorization", "")
        if not token and auth.startswith("Bearer "):
            return auth[7:].strip()
        return token

    def cookie_value(self, name):
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get(name)
        except CookieError:
            return ""
        return cookie.value if cookie else ""

    def operator_sid(self):
        return self.cookie_value(f"agentx_op_{self.server.server_port}")

    def operator_session(self, action):
        required = not self.server.local_session
        if action == "logout":
            sid = self.operator_sid()
            with self.server.operator_lock:
                self.server.operator_sessions.pop(sid, None)
            return self.send(
                {"authenticated": False, "token_required": required}, operator_cookie=""
            )

        lengths = self.headers.get_all("Content-Length", ["0"])
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]+", lengths[0]):
            return self.send({"error": "Invalid Content-Length"}, 400)
        length = int(lengths[0])
        if length > 65536:
            return self.send({"error": "Login body exceeds 64 KiB"}, 413)
        supplied = self.header_token()
        if length and not supplied and self.headers.get_content_type() == "application/json":
            data = strict_json(self.rfile.read(length))
            if isinstance(data, dict):
                supplied = data.get("token")
        expected = self.server.current_token()
        if not self.valid_token(supplied, expected):
            return self.send({"error": "Valid session token required"}, 401)
        previous = self.operator_sid()
        with self.server.operator_lock:
            sessions = self.server.operator_sessions
            sessions.pop(previous, None)
            sid = secrets.token_urlsafe(32)
            sessions[sid] = hashlib.sha256(expected.encode()).digest()
            if len(sessions) > 64:
                sessions.popitem(last=False)
        return self.send({"authenticated": True, "token_required": required}, operator_cookie=sid)

    @staticmethod
    def valid_token(supplied, expected):
        return (
            bool(expected)
            and isinstance(supplied, str)
            and supplied.isascii()
            and hmac.compare_digest(supplied, expected)
        )

    def authenticated_cookie(self):
        sid = self.operator_sid()
        if not sid:
            return False
        expected = self.server.current_token()
        with self.server.operator_lock:
            digest = self.server.operator_sessions.get(sid)
            if digest is None:
                return False
            if expected and hmac.compare_digest(digest, hashlib.sha256(expected.encode()).digest()):
                return True
            del self.server.operator_sessions[sid]
            return False

    def snapshot_authorized(self):
        if self.server.local_session:
            return True
        supplied = self.header_token()
        if supplied:
            return self.valid_token(supplied, self.server.current_token())
        return self.authenticated_cookie()

    def dispatch(self):
        host = self.headers.get("Host", "")
        port = self.server.server_port
        url = urlsplit(self.path)
        path = url.path
        get = self.command == "GET"
        session_post = not get and path in ("/api/session/login", "/api/session/logout")
        origins = self.headers.get_all("Origin", [])
        if (
            host not in (f"127.0.0.1:{port}", f"localhost:{port}")
            or ((origins or session_post) and origins != ["http://" + host])
        ):
            return self.send({"error": "Local origin required"}, 403)
        if get and path == "/":
            if self.server.local_session:
                self.local_session = True
            return self.send(self.server.html)
        if get and path in ("/health", "/api/health"):
            with self.server.lock:
                health = _health_payload(self.server)
            return self.send(health)
        if get and path == "/api/products":
            with self.server.lock:
                rows = products(
                    self.server.registry, self.server.discovery, self.server.degraded
                )
            return self.send(rows)
        if get and path == "/api/session":
            return self.send({
                "token_required": not self.server.local_session,
                "authenticated": self.server.local_session or self.authenticated_cookie(),
            })
        if path == "/api/snapshot":
            if not get:
                return self.send({"error": "Invalid method"}, 405)
            if not self.snapshot_authorized():
                return self.send({"error": "Valid session token required"}, 401)
            with self.server.lock:
                health = _health_payload(self.server)
                rows = products(
                    self.server.registry, self.server.discovery, self.server.degraded
                )
            return self.send({
                "schema_version": SNAPSHOT_SCHEMA_VERSION,
                "read_only": True,
                "generated_at_utc": utc_now(),
                "health": health,
                "products_count": len(rows),
                "products": rows,
                "external_health": read_external_health(self.server.external_health_file),
            })
        if session_post:
            return self.operator_session(path.rsplit("/", 1)[1])
        if get and path == "/api/s0/results":
            return self.send(results())
        reload_file = path == "/api/products/reload-registry"
        parts = path.split("/")
        if reload_file:
            if get:
                return self.send({"error": "Invalid method"}, 405)
            key, action = None, "reload"
        else:
            if len(parts) != 5 or parts[1:3] != ["api", "products"]:
                return self.send({"error": "Unknown endpoint"}, 404)
            key, action = parts[3:]
            with self.server.lock:
                gate = self.server.product_locks.get(key)
            if gate is None:
                return self.send({"error": "Unknown product"}, 404)
            if action not in (("discover",) if get else ("run", "reset", "feedback", "offboard")):
                return self.send({"error": "Invalid method"}, 405)
        projection = None
        if action == "discover" and url.query:
            params = parse_qs(
                url.query, keep_blank_values=True, strict_parsing=True, max_num_fields=2,
                errors="strict",
            )
            if params == {"mode": ["brief"]}:
                projection = "brief"
            elif params.get("mode") == ["scenario"] and "scenario_id" in params:
                sid = params["scenario_id"][0]
                if not SCENARIO_ID.fullmatch(sid):
                    raise ValueError
                projection = "scenario"
            else:
                raise ValueError
        data = None
        if not get:
            supplied = self.header_token()
            if self.server.local_session and not supplied:
                supplied = self.cookie_value(f"agentx_auth_{port}")
            if supplied or self.server.local_session:
                authorized = self.valid_token(supplied, self.server.current_token())
            else:
                if not origins and self.operator_sid():
                    return self.send({"error": "Local origin required"}, 403)
                authorized = self.authenticated_cookie()
            if not authorized:
                return self.send({"error": "Valid session token required"}, 401)
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 65536 or self.headers.get_content_type() != "application/json":
                return self.send({"error": "Expected a JSON body up to 64 KiB"}, 400)
            data = strict_json(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError
        if action in ("reload", "offboard"):
            if data:
                raise ValueError
            return self.send(*self.server.update_registry(key))

        # Never wait for a request body or write a socket while holding a gate.
        with gate:
            with self.server.lock:
                current = self.server.product_locks.get(key) is gate
                factory = self.server.registry.get(key)
            if current:
                response = self.product_request(key, factory, action, data)
        if not current:
            return self.send({"error": "Registration changed"}, 404)
        if projection == "brief":
            return self.send(brief_index(key, response["agentx"]), compact=True)
        if projection == "scenario":
            detail = scenario_detail(key, response["agentx"], sid)
            if detail is None:
                return self.send({"error": "Unknown scenario"}, 404)
            return self.send(detail, compact=True)
        self.send(response)

    def product_request(self, key, factory, action, data):
        native = getattr(factory, "backend_mode", None) == NATIVE
        if action == "discover":
            with self.server.lock:
                if not native and key in self.server.discovery:
                    return self.server.discovery[key]
            try:
                app = factory()
                agentx = discover(app)
                views = {
                    "agentx": agentx,
                    "baseline": discover(app, "baseline", native_spec=agentx if native else None),
                }
            except Exception:
                with self.server.lock:
                    self.server.discovery.pop(key, None)
                    self.server.degraded.add(key)
                if self.server.state:
                    self.server.state.event("discovery_error", key)
                raise
            agentx = views.get("agentx")
            degraded = _is_degraded_discovery(agentx)
            with self.server.lock:
                if isinstance(agentx, dict):
                    self.server.discovery[key] = views
                else:
                    self.server.discovery.pop(key, None)
                if degraded:
                    self.server.degraded.add(key)
                else:
                    self.server.degraded.discard(key)
                    self.server._degraded_probe_at.pop(key, None)
            if degraded and self.server.state:
                self.server.state.event("discovery_degraded", key)
            return views

        if native:
            factory().check_public(data)
        if native and action == "reset":
            with self.server.lock:
                self.server.discovery.pop(key, None)
            return {"reset": True, "mode": "LIVE_READ_ONLY_CACHE_CLEAR"}
        with self.server.lock:
            sessions = self.server.sessions
            sid = self.cookie_value("agentx")
            self.sid = sid if sid and sid in sessions else secrets.token_urlsafe(24)
            lock, store = sessions.setdefault(self.sid, (threading.Lock(), {}))
            sessions.move_to_end(self.sid)
            if len(sessions) > 64:
                sessions.popitem(last=False)
        with lock:
            with self.server.lock:
                app = store.get(key)
            if app is None or action == "reset":
                app = factory()
                with self.server.lock:
                    store[key] = app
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
        if action == "run" and self.server.state:
            digest = hashlib.sha256(self.sid.encode()).hexdigest()
            self.server.state.run(digest, key, response.get("passed"))
        return response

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
    state = None
    current_token = None
    external_health_file = None
    _degraded_probe_at: dict
    _degraded_probe_stop: threading.Event
    _degraded_probe_thread: threading.Thread | None

    def update_registry(self, key=None):
        # Serialize writers while readers keep using the last validated snapshot.
        with self.admin_lock:
            metadata = self.metadata
            if key is None:
                if self.registry_file is None:
                    return {"error": "No registry file configured"}, 409
                staged = dict(self.protected)
                metadata = {}
                try:
                    register_registry_file(staged, self.registry_file, metadata=metadata)
                    if self.state:
                        _configure_feedback(staged, self.state.pid.parent)
                except (ValueError, OSError, TypeError, RecursionError):
                    return {"error": "Invalid registry file"}, 400
                for name in staged.keys() & self.registry.keys() - self.protected.keys():
                    if staged[name].registration == self.registry[name].registration:
                        staged[name] = self.registry[name]
            else:
                if key in self.protected:
                    return {"error": "Protected product"}, 403
                if key not in self.registry:
                    return {"error": "Unknown product"}, 404
                staged = dict(self.registry)
                del staged[key]

            rows = products(staged)
            changed = [k for k, old in self.registry.items() if staged.get(k) is not old]
            removed = sorted(self.registry.keys() - staged.keys())
            # Drain only replaced/removed products. Requests already queued on
            # an obsolete gate recheck its identity before touching a client.
            with ExitStack() as stack:
                for name in changed:
                    stack.enter_context(self.product_locks[name])
                with self.lock:
                    if self.state:
                        self.state.manifest(metadata, rows)
                    for name in changed:
                        self.discovery.pop(name, None)
                        self.degraded.discard(name)
                        self._degraded_probe_at.pop(name, None)
                        del self.product_locks[name]
                        for _, store in self.sessions.values():
                            store.pop(name, None)
                    for name in staged.keys() - self.product_locks.keys():
                        self.product_locks[name] = threading.Lock()
                    self.registry = staged
                    self.metadata = metadata
                    self.origins = Counter(row["origin"] for row in rows)
                if self.state:
                    for name in removed:
                        self.state.event("product_offboarded", name)
                    if key is None:
                        self.state.event("registry_reloaded")
            return {"offboarded": removed, "products_count": len(rows)}, 200

    def server_close(self):
        stop = getattr(self, "_degraded_probe_stop", None)
        thread = getattr(self, "_degraded_probe_thread", None)
        if stop is not None:
            stop.set()
        if (
            thread is not None
            and thread is not threading.current_thread()
            and thread.is_alive()
        ):
            thread.join(timeout=2.0)
        try:
            super().server_close()
        finally:
            if self.state:
                self.state.close()


def serve(
    host="127.0.0.1",
    port=18445,
    registry=None,
    shadowpacer_url=None,
    live_products=None,
    api_token=None,
    registry_file=None,
    state_dir=None,
    token_file=None,
    release_sha=None,
    external_health_file=None,
    degraded_probe_interval=60.0,
    initial_probe=True,
    initial_probe_timeout=INITIAL_PROBE_TIMEOUT_SECONDS,
):
    if host not in {"127.0.0.1", "localhost"}:
        raise ValueError("Loopback only")
    if external_health_file is not None:
        if not isinstance(external_health_file, (str, os.PathLike)):
            raise ValueError("Invalid external health file path")
        external_health_file = os.fspath(external_health_file)
        if (
            not isinstance(external_health_file, str)
            or not external_health_file.strip()
            or "\x00" in external_health_file
        ):
            raise ValueError("Invalid external health file path")
    if release_sha is None:
        release_sha = os.environ.get("AGENTX_EXPLORER_RELEASE_SHA")
    if release_sha is None:
        release_sha = "unknown"
    elif not isinstance(release_sha, str) or not re.fullmatch(r"[a-fA-F0-9]{7,40}", release_sha):
        raise ValueError("Invalid Explorer release SHA")
    registry = factories() if registry is None else dict(registry)
    if state_dir is None:
        state_dir = os.environ.get("AGENTX_EXPLORER_STATE_DIR")
    metadata = {} if registry_file is not None else None
    file_ids = []
    if registry_file is not None:
        file_ids = register_registry_file(registry, registry_file, metadata=metadata)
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
    _configure_feedback(registry, state_dir)
    token_pattern = re.compile(r"[!-~]{16,256}")
    explicit_file = None
    if token_file is not None:
        if not isinstance(token_file, (str, os.PathLike)) or not os.fspath(token_file).strip():
            raise ValueError("Invalid Explorer session token")
        explicit_file = os.fspath(token_file)
    env_file = os.environ.get("AGENTX_EXPLORER_TOKEN_FILE", "")
    if api_token is not None:
        token = api_token
        token_mode = "static"
    elif explicit_file is not None:
        try:
            token = read_token_file(explicit_file)
        except BackendUnavailable:
            raise ValueError("Invalid Explorer session token") from None
        token_mode = "explicit_file"
    elif env_file:
        try:
            token = read_token_file(env_file)
        except BackendUnavailable:
            raise ValueError("Invalid Explorer session token") from None
        token_mode = "env_file"
    else:
        token = os.environ.get("AGENTX_EXPLORER_TOKEN")
        token_mode = "env" if token is not None else "local"
    local_session = token is None
    if local_session:
        token = secrets.token_urlsafe(32)
        token_mode = "local"
    if not isinstance(token, str) or not token_pattern.fullmatch(token):
        raise ValueError("Invalid Explorer session token")

    def current_token():
        """Resolve the live operator token so rotation needs no restart."""
        if token_mode in {"static", "local"}:
            return token
        if token_mode == "explicit_file":
            path = explicit_file
        else:
            path = os.environ.get("AGENTX_EXPLORER_TOKEN_FILE", "")
        if path:
            try:
                candidate = read_token_file(path)
            except BackendUnavailable:
                return ""
            return candidate if token_pattern.fullmatch(candidate) else ""
        if token_mode in {"explicit_file", "env_file"}:
            return ""
        candidate = os.environ.get("AGENTX_EXPLORER_TOKEN", "")
        if not isinstance(candidate, str) or not token_pattern.fullmatch(candidate):
            return ""
        return candidate

    server = _SandboxHTTPServer((host, port), Handler)
    server.release_sha = release_sha
    server.registry = registry
    server.html = (ROOT / "playground/static/index.html").read_bytes().replace(b"\r\n", b"\n")

    def digest(tag):
        (block,) = re.findall(b"<" + tag + b">(.*?)</" + tag + b">", server.html, re.S)
        return base64.b64encode(hashlib.sha256(block).digest()).decode("ascii")

    server.csp = (
        "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; "
        f"connect-src 'self'; style-src 'sha256-{digest(b'style')}'; script-src 'sha256-{digest(b'script')}'"
    )
    server.external_health_file = external_health_file
    server.discovery = {}
    server.admin_lock = threading.Lock()
    server.registry_file = registry_file
    server.metadata = metadata
    server.protected = {k: v for k, v in registry.items() if k not in file_ids}
    server.product_locks = {key: threading.Lock() for key in server.registry}
    server.sessions = OrderedDict()
    server.operator_sessions = OrderedDict()
    server.operator_lock = threading.Lock()
    server.lock = threading.Lock()
    server.local_session = local_session
    server.started = time.monotonic()
    server.started_at_utc = utc_now()
    server.degraded = set()
    server._degraded_probe_at = {}
    server._degraded_probe_stop = threading.Event()
    server._degraded_probe_thread = None
    rows = products(registry)
    server.origins = Counter(row["origin"] for row in rows)
    if state_dir is not None:
        identity = {
            "pid": os.getpid(), "host": host, "port": server.server_port,
            "started_at_utc": server.started_at_utc,
            "release_sha": release_sha,
        }
        try:
            server.state = ExplorerState(state_dir, identity, metadata, rows)
        except BaseException:
            server.server_close()
            raise
    server.session_token = token
    server.current_token = current_token
    if initial_probe:
        try:
            initial_probe_native_products(server, timeout_seconds=initial_probe_timeout)
        except BaseException:
            server.server_close()
            raise
    interval = degraded_probe_interval
    if (
        interval is None
        or isinstance(interval, bool)
        or not isinstance(interval, (int, float))
    ):
        probe_interval = None
    else:
        try:
            probe_interval = float(interval)
        except OverflowError:
            probe_interval = None
        else:
            if not math.isfinite(probe_interval) or probe_interval <= 0:
                probe_interval = None
    if probe_interval is not None:
        def probe_loop():
            while not server._degraded_probe_stop.wait(probe_interval):
                try:
                    probe_degraded_native_products(
                        server, cooldown_seconds=probe_interval * 0.9
                    )
                except Exception:
                    pass

        thread = threading.Thread(
            target=probe_loop, name="agentx-degraded-probe", daemon=True
        )
        server._degraded_probe_thread = thread
        thread.start()
    return server


def main(argv=None):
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
    parser.add_argument(
        "--registry-file",
        default=os.environ.get("AGENTX_EXPLORER_REGISTRY_FILE"),
        help="JSON registry of live and read-only contract products",
    )
    parser.add_argument("--state-dir", help="Private Explorer state directory (AGENTX_EXPLORER_STATE_DIR)")
    parser.add_argument("--release-sha", help="7-40 hex digits (AGENTX_EXPLORER_RELEASE_SHA)")
    parser.add_argument(
        "--external-health-file",
        help="Optional read-only JSON summary included in GET /api/snapshot",
    )
    args = parser.parse_args(argv)
    specs = parse_live_products_env(os.environ.get("AGENTX_EXPLORER_LIVE_PRODUCTS", ""))
    specs.extend(parse_live_product_arg(item) for item in args.live_product)
    with serve(
        host=args.host,
        port=args.port,
        shadowpacer_url=args.shadowpacer_url,
        registry_file=args.registry_file,
        live_products=specs,
        state_dir=args.state_dir,
        release_sha=args.release_sha,
        external_health_file=args.external_health_file,
    ) as server:
        if server.state:
            def stop_explorer(signum, frame):
                raise SystemExit(0)

            signal.signal(signal.SIGTERM, stop_explorer)
        server.serve_forever()


if __name__ == "__main__":
    main()
