"""Startup-bound native AgentX transport. The browser never supplies a destination.

The destination stays fixed, while the bearer token is re-read on every request
from ``<TOKEN_ENV>_FILE`` (preferred) or ``<TOKEN_ENV>`` so rotation does not
need a process restart. Neither the token nor the token file path is ever put
into error messages or logs.
"""

import json
import os
import re
import stat
from http.client import HTTPException
from urllib.parse import quote

from sobol_agentx import capability_is_read_only, feedback_tool_name
from sobol_agentx.mcp.protocol import TOOL_REPORT_FEEDBACK

from ._http import loopback_origin, strict_json

DEFAULT_TOKEN_ENV = "AGENTX_LIVE_CONTROL_TOKEN"

NATIVE = "LIVE_NATIVE_AGENTX"
PROMPT_FIELDS = ("onboarding_prompts", "entry_prompts", "standalone_agent_profile")
DISPLAY_TEXT_FIELDS = ("display_name", "product_id")
DISPLAY_MAP_FIELDS = ("observation_labels", "ui_labels")
UNAVAILABLE = {
    "ok": False,
    "status": 503,
    "code": "BACKEND_UNAVAILABLE",
    "provenance": "DEGRADED_UNKNOWN",
    "mode": "DEGRADED_UNKNOWN",
}


class BackendUnavailable(Exception):
    """No usable native response. Never forward the underlying transport error."""


_MAX_TOKEN_BYTES = 4096
_FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _is_link_or_reparse(info) -> bool:
    """Detect POSIX symlinks and Windows symlinks/reparse points in a stat result."""
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def _safe_token_path(path: str) -> bool:
    """Fail closed on symlinks or Windows reparse points in target or parents."""
    if os.path.islink(path):
        return False
    try:
        target = os.lstat(path)
    except OSError:
        return False
    if _is_link_or_reparse(target) or not stat.S_ISREG(target.st_mode):
        return False
    # On Windows os.O_NOFOLLOW is 0, so junctions/reparse points in ancestor
    # directories could redirect the open as well. Reject them explicitly.
    current = os.path.abspath(path)
    while True:
        parent = os.path.dirname(current)
        if not parent or parent == current:
            break
        try:
            parent_info = os.lstat(parent)
        except OSError:
            return False
        if _is_link_or_reparse(parent_info) or not stat.S_ISDIR(parent_info.st_mode):
            return False
        current = parent
    return True


def _read_token_file(path):
    """Read a bearer token from a regular, non-symlink, bounded-size file."""
    if not isinstance(path, str) or not path.strip():
        return ""
    if not _safe_token_path(path):
        return ""
    try:
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
    except OSError:
        return ""
    try:
        info = os.fstat(fd)
        if (
            _is_link_or_reparse(info)
            or not stat.S_ISREG(info.st_mode)
            or info.st_size > _MAX_TOKEN_BYTES
        ):
            return ""
        raw = os.read(fd, _MAX_TOKEN_BYTES + 1)
    except OSError:
        return ""
    finally:
        os.close(fd)
    if len(raw) > _MAX_TOKEN_BYTES:
        return ""
    try:
        return raw.decode("ascii").strip("\r\n")
    except UnicodeDecodeError:
        return ""


def _valid_label_map(value, max_len):
    return (
        isinstance(value, dict)
        and len(value) <= 64
        and all(
            isinstance(k, str) and 0 < len(k) <= 100 and isinstance(v, str) and len(v) <= max_len
            for k, v in value.items()
        )
    )


class RemoteAgentXMcpClient:
    """Stateless client for a trusted local AgentX service."""

    def __init__(
        self,
        base_url,
        *,
        token_env=DEFAULT_TOKEN_ENV,
        route_prefix="/v1/agentx/",
        product_id=None,
        display_name=None,
    ):
        self._connection, self._host, self._port = loopback_origin(base_url)
        if not isinstance(token_env, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", token_env):
            raise ValueError("Invalid token environment variable name")
        if (
            not isinstance(route_prefix, str)
            or not re.fullmatch(r"/[A-Za-z0-9_/-]*", route_prefix)
            or "//" in route_prefix
        ):
            raise ValueError("Invalid route prefix")
        self._token_env = token_env
        self._token = ""
        self._recent_tokens = []
        try:
            self._refresh_token()
        except BackendUnavailable:
            pass
        self._route_prefix = route_prefix if route_prefix.endswith("/") else route_prefix + "/"
        self.product_id = product_id
        self.display_name = display_name

    def _current_token(self):
        path = os.environ.get(self._token_env + "_FILE", "")
        if path:
            # A configured token file fails closed when unreadable or empty;
            # never fall back to a stale token or the plain environment value.
            token = _read_token_file(path)
            if not re.fullmatch(r"[!-~]{1,4096}", token):
                raise BackendUnavailable
            return token
        return os.environ.get(self._token_env, "")

    def _refresh_token(self):
        token = self._current_token()
        if token == "":
            # An unset token env var keeps the last known token instead of
            # failing every subsequent request after a transient env removal.
            if self._token:
                return self._token
            raise BackendUnavailable
        if not re.fullmatch(r"[!-~]{1,4096}", token):
            raise BackendUnavailable
        self._token = token
        if token not in self._recent_tokens:
            self._recent_tokens.append(token)
            if len(self._recent_tokens) > 8:
                del self._recent_tokens[:-8]
        return token

    def _sensitive_tokens(self):
        tokens = list(self._recent_tokens)
        if self._token and self._token not in tokens:
            tokens.append(self._token)
        try:
            candidate = self._current_token()
        except BackendUnavailable:
            candidate = ""
        if candidate and candidate not in tokens:
            tokens.append(candidate)
        return [t for t in tokens if re.fullmatch(r"[!-~]{1,4096}", t)]

    def check_public(self, value):
        # Exclude reflected credentials (current and recently rotated), including
        # JSON escapes, URL encoding and object keys.
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        for token in self._sensitive_tokens():
            forms = {
                json.dumps(token)[1:-1].encode(),
                token.encode(),
                quote(token, safe="").encode(),
            }
            if any(form in encoded for form in forms):
                raise BackendUnavailable

    def _request(self, route, payload=None):
        token = self._refresh_token()
        # HTTPConnection connects to a numeric address, ignores proxy settings
        # and never follows a redirect. Do not copy any browser headers.
        conn = self._connection(self._host, self._port, timeout=5)
        headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
        try:
            body = None
            if payload is not None:
                body = json.dumps(payload, allow_nan=False, ensure_ascii=False).encode()
                headers["Content-Type"] = "application/json"
            conn.request(
                "GET" if body is None else "POST", self._route_prefix + route, body, headers
            )
            response = conn.getresponse()
            if not 200 <= response.status < 300 and not (
                route == "feedback" and response.status in (403, 422, 429, 503)
            ):
                raise BackendUnavailable
            raw = response.read(262145)
            if len(raw) > 262144:
                raise BackendUnavailable
            data = strict_json(raw)
            self.check_public(data)
            if response.status >= 400 and not (isinstance(data, dict) and data.get("ok") is False):
                raise BackendUnavailable
            return data
        except (HTTPException, OSError, ValueError, RecursionError):
            raise BackendUnavailable from None
        finally:
            conn.close()

    def _rpc(self, method, params):
        reply = self._request(
            "mcp", {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        )
        if (
            not isinstance(reply, dict)
            or reply.get("jsonrpc") != "2.0"
            or type(reply.get("id")) is not int
            or reply["id"] != 1
            or "error" in reply
            or not isinstance(reply.get("result"), dict)
        ):
            raise BackendUnavailable
        return reply["result"]

    def list_tools(self):
        tools = self._rpc("tools/list", {}).get("tools")
        if not isinstance(tools, list) or not all(
            isinstance(t, dict) and isinstance(t.get("name"), str) for t in tools
        ):
            raise BackendUnavailable
        return tools

    def contract(self):
        contract = self._request("contract?detail=full")
        listing = self._request("scenarios")
        try:
            rows = listing["scenarios"] if isinstance(listing, dict) else listing
            details = {s["id"]: s for s in contract["scenarios"]}
            if (
                contract["contract_version"] != 2
                or not isinstance(rows, list)
                or not rows
                or not isinstance(contract.get("value"), dict)
                or not isinstance(contract.get("verification"), dict)
                or not isinstance(contract.get("capabilities"), list)
                or not all(
                    isinstance(c, dict) and isinstance(c.get("name"), str)
                    for c in contract["capabilities"]
                )
                or not isinstance(contract.get("feedback", {}), dict)
                or (
                    "auto_report_on_run" in contract.get("feedback", {})
                    and type(contract["feedback"]["auto_report_on_run"]) is not bool
                )
                or any(
                    contract.get(key) is not None and not isinstance(contract[key], dict)
                    for key in PROMPT_FIELDS
                )
                or any(
                    contract.get(key) is not None
                    and (not isinstance(contract[key], str) or len(contract[key]) > 200)
                    for key in DISPLAY_TEXT_FIELDS
                )
                or any(
                    contract.get(key) is not None
                    and not _valid_label_map(contract[key], 400 if key == "ui_labels" else 200)
                    for key in DISPLAY_MAP_FIELDS
                )
            ):
                raise BackendUnavailable
            for cap in contract["capabilities"]:
                capability_is_read_only(cap)
            if contract.get("feedback"):
                feedback_tool_name(contract["feedback"], TOOL_REPORT_FEEDBACK)
            stories = []
            for row in rows:
                story = details.get(row["id"], {}) | row
                if story["status"] not in ("supported", "gated", "unsupported"):
                    raise BackendUnavailable
                stories.append(story)
            if isinstance(listing, dict) and listing.get("provenance") == "DEGRADED_UNKNOWN":
                contract["provenance"] = "DEGRADED_UNKNOWN"
            return contract | {"scenarios": stories}
        except (KeyError, TypeError, ValueError):
            raise BackendUnavailable from None

    def call_tool(self, name, arguments=None):
        try:
            if name == TOOL_REPORT_FEEDBACK:
                receipt = self._request("feedback", arguments or {})
                if not isinstance(receipt, dict) or not (
                    receipt.get("receipt_id") or receipt.get("ok") is False
                ):
                    raise BackendUnavailable
                if "ok" not in receipt:
                    receipt["ok"] = bool(receipt.get("recorded") or receipt.get("deduplicated"))
                return {"structuredContent": receipt, "isError": receipt.get("ok") is False}
            result = self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
            if (
                not isinstance(result.get("structuredContent"), dict)
                or type(result.get("isError")) is not bool
            ):
                raise BackendUnavailable
            return result
        except BackendUnavailable:
            return {"structuredContent": UNAVAILABLE.copy(), "isError": True}
