"""MCP clients: in-memory dispatch for tests and stdio subprocess transport."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from ..capabilities import CallerContext
from .protocol import (
    INTERNAL_ERROR,
    JSONRPC_VERSION,
    MCP_PROTOCOL_VERSION,
    METHOD_INITIALIZE,
    METHOD_PROMPTS_GET,
    METHOD_PROMPTS_LIST,
    METHOD_RESOURCES_LIST,
    METHOD_RESOURCES_READ,
    METHOD_TOOLS_CALL,
    METHOD_TOOLS_LIST,
    NOTIFICATION_INITIALIZED,
)


class McpClientError(RuntimeError):
    """Raised when an MCP JSON-RPC call fails at protocol or transport level."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(f"{message} (code {code})")
        self.code = int(code)
        self.message = str(message)
        self.data = data


def result_structured(result: Mapping[str, Any]) -> dict[str, Any]:
    """Extract structuredContent (or parse the first text block) from a tool result."""
    structured = result.get("structuredContent")
    if isinstance(structured, Mapping):
        return dict(structured)
    content = result.get("content") or []
    if isinstance(content, Sequence) and content:
        first = content[0]
        if isinstance(first, Mapping) and first.get("type") == "text":
            parsed = json.loads(str(first.get("text", "{}")))
            if isinstance(parsed, dict):
                return parsed
    return {}


def _caller_meta(caller: CallerContext | Mapping[str, Any] | None) -> dict[str, Any] | None:
    if caller is None:
        return None
    if isinstance(caller, CallerContext):
        return caller.to_dict()
    if isinstance(caller, Mapping):
        return dict(caller)
    raise TypeError("caller must be a CallerContext, mapping, or None")


class _McpClientBase:
    def request(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        caller: CallerContext | Mapping[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        raise NotImplementedError

    def notify(self, method: str, params: Mapping[str, Any] | None = None) -> None:
        raise NotImplementedError

    @staticmethod
    def _merge_caller(
        params: Mapping[str, Any] | None,
        caller: CallerContext | Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        merged = dict(params or {})
        meta_raw = _caller_meta(caller)
        if meta_raw is not None:
            meta = dict(merged.get("_meta") or {})
            meta["caller"] = meta_raw
            merged["_meta"] = meta
        return merged

    def initialize(
        self,
        *,
        client_info: Mapping[str, Any] | None = None,
        caller: CallerContext | Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        params = {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": dict(client_info or {"name": "sobol-agentx-client", "version": "0.1.0"}),
        }
        return self.request(METHOD_INITIALIZE, params, caller=caller)

    def notify_initialized(self) -> None:
        self.notify(NOTIFICATION_INITIALIZED, {})

    def list_tools(
        self, *, caller: CallerContext | Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        result = self.request(METHOD_TOOLS_LIST, {}, caller=caller)
        return list(result.get("tools") or [])

    def call_tool(
        self,
        name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        caller: CallerContext | Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.request(
            METHOD_TOOLS_CALL,
            {"name": name, "arguments": dict(arguments or {})},
            caller=caller,
        )

    def list_resources(
        self, *, caller: CallerContext | Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        result = self.request(METHOD_RESOURCES_LIST, {}, caller=caller)
        return list(result.get("resources") or [])

    def read_resource(
        self,
        uri: str,
        *,
        caller: CallerContext | Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.request(METHOD_RESOURCES_READ, {"uri": uri}, caller=caller)

    def read_resource_json(
        self,
        uri: str,
        *,
        caller: CallerContext | Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        result = self.read_resource(uri, caller=caller)
        contents = result.get("contents") or []
        if not contents:
            return {}
        parsed = json.loads(str(contents[0].get("text", "{}")))
        return parsed if isinstance(parsed, dict) else {"value": parsed}

    def list_prompts(
        self, *, caller: CallerContext | Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        result = self.request(METHOD_PROMPTS_LIST, {}, caller=caller)
        return list(result.get("prompts") or [])

    def get_prompt(
        self,
        name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        caller: CallerContext | Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.request(
            METHOD_PROMPTS_GET,
            {"name": name, "arguments": dict(arguments or {})},
            caller=caller,
        )


class InMemoryMcpClient(_McpClientBase):
    """Direct in-process MCP client calling McpServer.handle_message."""

    def __init__(self, target: Any, *, exposed_capabilities: Collection[str] | None = None) -> None:
        if hasattr(target, "handle_message") and hasattr(target, "app"):
            if exposed_capabilities is not None:
                raise ValueError("Configure the projection on the existing server")
            self.server = target
        elif hasattr(target, "create_mcp_server"):
            if exposed_capabilities is None:
                self.server = target.create_mcp_server()
            else:
                from .server import McpServer

                self.server = McpServer(target, exposed_capabilities=exposed_capabilities)
        else:
            raise TypeError("InMemoryMcpClient requires an AgentXApp or McpServer")
        self._next_id = 0

    def request(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        caller: CallerContext | Mapping[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        del timeout
        self._next_id += 1
        request_id = self._next_id
        message: dict[str, Any] = {
            "jsonrpc": JSONRPC_VERSION,
            "id": request_id,
            "method": method,
            "params": self._merge_caller(params, caller),
        }
        response = self.server.handle_message(message)
        if response is None:
            raise McpClientError(INTERNAL_ERROR, "No response from in-memory server")
        if "error" in response:
            error = response["error"]
            raise McpClientError(
                int(error.get("code", INTERNAL_ERROR)),
                str(error.get("message", "MCP error")),
                error.get("data"),
            )
        result = response.get("result")
        return dict(result or {})

    def notify(self, method: str, params: Mapping[str, Any] | None = None) -> None:
        message = {
            "jsonrpc": JSONRPC_VERSION,
            "method": method,
            "params": dict(params or {}),
        }
        self.server.handle_message(message)

    def close(self) -> None:
        return None


class StdioMcpClient(_McpClientBase):
    """Real MCP stdio client spawning a subprocess server (no console window)."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        cwd: str | os.PathLike[str] | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 30.0,
    ) -> None:
        merged_env = os.environ.copy()
        if env:
            merged_env.update({str(key): str(value) for key, value in env.items()})
        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.default_timeout = float(timeout)
        self._process = subprocess.Popen(
            list(command),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(cwd) if cwd is not None else None,
            env=merged_env,
            creationflags=creationflags,
        )
        self._queue: queue.Queue[bytes | None] = queue.Queue()
        self._stderr_lines: list[str] = []
        self._stray_lines: list[str] = []
        self._lock = threading.Lock()
        self._next_id = 0
        self._stdout_thread = threading.Thread(
            target=self._read_stdout, name="agentx-mcp-stdout", daemon=True
        )
        self._stderr_thread = threading.Thread(
            target=self._read_stderr, name="agentx-mcp-stderr", daemon=True
        )
        self._stdout_thread.start()
        self._stderr_thread.start()

    @property
    def pid(self) -> int | None:
        return self._process.pid

    @property
    def stderr_text(self) -> str:
        return "\n".join(self._stderr_lines)

    @property
    def stray_stdout_lines(self) -> list[str]:
        return list(self._stray_lines)

    def _read_stdout(self) -> None:
        stream = self._process.stdout
        if stream is None:
            self._queue.put(None)
            return
        try:
            for line in stream:
                self._queue.put(line)
        except (OSError, ValueError):
            pass
        finally:
            self._queue.put(None)

    def _read_stderr(self) -> None:
        stream = self._process.stderr
        if stream is None:
            return
        try:
            for line in stream:
                self._stderr_lines.append(line.decode("utf-8", errors="replace").rstrip())
        except (OSError, ValueError):
            pass

    def _send(self, message: Mapping[str, Any]) -> None:
        stream = self._process.stdin
        if stream is None:
            raise McpClientError(INTERNAL_ERROR, "Server stdin is closed")
        data = (json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n").encode(
            "utf-8"
        )
        try:
            stream.write(data)
            stream.flush()
        except (OSError, ValueError) as exc:
            raise McpClientError(
                INTERNAL_ERROR,
                "Failed to write to server stdin",
                {"stderr": self.stderr_text[-2000:]},
            ) from exc

    def notify(self, method: str, params: Mapping[str, Any] | None = None) -> None:
        self._send(
            {
                "jsonrpc": JSONRPC_VERSION,
                "method": method,
                "params": dict(params or {}),
            }
        )

    def request(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        caller: CallerContext | Mapping[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        wait_s = float(timeout if timeout is not None else self.default_timeout)
        with self._lock:
            self._next_id += 1
            request_id = self._next_id
            message = {
                "jsonrpc": JSONRPC_VERSION,
                "id": request_id,
                "method": method,
                "params": self._merge_caller(params, caller),
            }
            self._send(message)
            deadline = time.monotonic() + wait_s
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise McpClientError(
                        INTERNAL_ERROR,
                        f"Timed out waiting for {method} response",
                        {"stderr": self.stderr_text[-2000:]},
                    )
                try:
                    raw_line = self._queue.get(timeout=remaining)
                except queue.Empty as exc:
                    raise McpClientError(
                        INTERNAL_ERROR,
                        f"Timed out waiting for {method} response",
                        {"stderr": self.stderr_text[-2000:]},
                    ) from exc
                if raw_line is None:
                    raise McpClientError(
                        INTERNAL_ERROR,
                        "Server closed stdout",
                        {"stderr": self.stderr_text[-2000:]},
                    )
                text = raw_line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    response = json.loads(text)
                except json.JSONDecodeError:
                    self._stray_lines.append(text[:500])
                    continue
                if not isinstance(response, dict):
                    continue
                if response.get("id") != request_id:
                    continue
                if "error" in response:
                    error = response["error"]
                    raise McpClientError(
                        int(error.get("code", INTERNAL_ERROR)),
                        str(error.get("message", "MCP error")),
                        error.get("data"),
                    )
                result = response.get("result")
                return dict(result or {})

    def close(self) -> None:
        process = self._process
        if process.poll() is None:
            try:
                if process.stdin is not None:
                    process.stdin.close()
            except OSError:
                pass
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
        for stream in (process.stdout, process.stderr, process.stdin):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass
        self._stdout_thread.join(timeout=1.0)
        self._stderr_thread.join(timeout=1.0)

    def __enter__(self) -> StdioMcpClient:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()
