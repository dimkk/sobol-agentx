"""Shared discovery treatment and strict final-answer parsing for paired trials."""

import json
import math
import re
import time
from email.utils import parsedate_to_datetime
from http.client import RemoteDisconnected
from urllib.error import HTTPError, URLError

from playground.discovery import AX

from sobol_agentx import canonical_json_sha256
from sobol_agentx.canon import json_pointer_from_path
from sobol_agentx.mcp.server import TOOL_DISCOVER_SCHEMA
from sobol_agentx.schema import validate_document

from .paired_e2e_benchmark import bounded, reject_constant

RETRY_DELAYS = (1, 3)
TRANSIENT_HTTP = {429, 500, 502, 503, 504}


def _retry_delay(error, default):
    # HTTPError is a URLError too. Never retry other HTTP statuses.
    if not isinstance(error, HTTPError):
        return default
    if error.code not in TRANSIENT_HTTP:
        raise error
    value = (error.headers or {}).get("Retry-After", "").strip()
    if not value:
        return default
    try:
        if value.isascii() and value.isdecimal():
            delay = int(value)
        else:
            delay = parsedate_to_datetime(value).timestamp() - time.time()
    except (ValueError, TypeError, OverflowError, OSError):
        return default
    return delay if 0 <= delay <= 10 else default


def transport(send, payload, timeout):
    """Bound one logical request, including all attempts and backoff, to its original budget."""
    deadline = time.monotonic() + timeout
    retries = 0

    def request(body, _timeout):
        nonlocal retries
        for attempt in range(len(RETRY_DELAYS) + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            retries = attempt
            try:
                return send(body, remaining)
            except (URLError, TimeoutError, ConnectionResetError, RemoteDisconnected) as error:
                if isinstance(error, HTTPError):
                    error.close()
                if retries == len(RETRY_DELAYS):
                    raise
                delay = _retry_delay(error, RETRY_DELAYS[retries])
                if delay >= deadline - time.monotonic():
                    raise
                time.sleep(delay)

    reply = bounded(request, payload, timeout)
    return reply, retries


DISCOVERY_GUIDANCE = 'Use {"mode":"brief"} first. Call only callable_tools.'
DISCOVERY_HINT = (
    '\nOptional agentx_discover({"mode":"brief","scenario_id":"..."}) for detail and read-only checks. '
    "Examples are not incident evidence."
)


def incident_tools(probe):
    """Project only the named read-only capabilities and discovery from one MCP listing."""
    tools = {t["name"]: t for t in probe.tools()}
    discovery = {
        **tools["agentx_discover"],
        "description": DISCOVERY_GUIDANCE,
    }
    return [discovery, *(tools[name] for name in sorted(tools.keys() - AX))]


def finite_float(token):
    number = float(token)
    if not math.isfinite(number):
        raise ValueError("Non-finite number")
    return number


def unique_object(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Duplicate field")
    return result


def decode(text):
    return json.loads(
        text,
        parse_constant=reject_constant,
        parse_float=finite_float,
        object_pairs_hook=unique_object,
    )


def parse_answer(text):
    """Accept an object alone or in one whole-response JSON fence."""
    if not isinstance(text, str):
        return {}, "parse_error"
    fence = re.fullmatch(r"\s*```(?:json)?\r?\n(.*)\r?\n```\s*", text, re.DOTALL)
    try:
        obj = decode(fence[1] if fence else text)
    except (ValueError, RecursionError):
        return {}, "parse_error"
    if not isinstance(obj, dict):
        return {}, "parse_error"
    return obj, "fenced_json" if fence else "exact_json"


def _violation(error, schema):
    # Reconstruct the pointer exclusively from schema keys and array indices.
    path = []
    for token in error.field_path.split("/")[1:]:
        key = token.replace("~1", "/").replace("~0", "~")
        if key in schema.get("properties", {}):
            schema = schema["properties"][key]
        elif schema.get("type") == "array" and key.isascii() and key.isdecimal():
            schema = schema.get("items", {})
        else:
            break
        path.append(key)
        if not isinstance(schema, dict):
            schema = {}
            break
    item = dict(path=json_pointer_from_path(path) or "/", code=error.code)
    if error.code == "E_FIELD_ENUM" and 0 < len(schema.get("enum", [])) <= 16:
        item["allowed"] = schema["enum"]
    elif error.code == "E_FIELD_TYPE" and "type" in schema:
        item["expected"] = schema["type"]
    elif error.code == "E_REQUIRED_FIELD":
        item["required"] = schema.get("required", [])
    elif error.code == "E_ADDITIONAL_PROPERTY":
        item["allowed_properties"] = sorted(schema.get("properties", {}))
    return item


def validate_tool_call(name, args, schemas):
    """Return a model-facing error and trace metadata without echoing input."""
    if not isinstance(name, str) or name not in schemas:
        return (
            dict(error="unknown_tool", available_tools=sorted(schemas)),
            dict(error_code="UNKNOWN_TOOL", invalid_paths=[]),
        )
    if not isinstance(args, dict):
        violations = [dict(path="/", code="E_FIELD_TYPE", expected="object")]
    else:
        # A projected listing advertises fewer selectors than the server accepts.
        schema = TOOL_DISCOVER_SCHEMA if name == "agentx_discover" else schemas[name]
        errors = validate_document(args, schema).errors
        violations = [_violation(error, schema) for error in errors[:5]]
    if not violations:
        return None, None
    return (
        dict(error="invalid_arguments", tool=name, violations=violations),
        dict(error_code="INVALID_ARGUMENTS", invalid_paths=[v["path"] for v in violations]),
    )


FINAL_HINT = (
    "Do not call more tools; return ONLY the final raw JSON object now based on gathered evidence."
)
UNAVAILABLE = "Unavailable for this workspace"


class ToolLoopGuard:
    """One cache per episode. Never memoize successful domain actions."""

    def __init__(self):
        self.mutation_epoch = 0
        self.seen = {}
        self.total_calls = self.invalid_calls = self.duplicate_calls = 0
        self.unavailable_calls = self.discover_calls = 0
        self.wrapup_triggered = False

    def call(self, name, args, turn, schemas, execute, *, read_only, state=None):
        self.total_calls += 1
        error, meta = validate_tool_call(name, args, schemas)
        self.invalid_calls += int(error is not None)
        self.discover_calls += int(not error and name == "agentx_discover")
        key = (name, canonical_json_sha256(args), self.mutation_epoch)
        if key in self.seen:
            self.duplicate_calls += 1
            first_turn, failure = self.seen[key]
            if failure:
                self.unavailable_calls += int(failure == UNAVAILABLE)
                return dict(
                    error=failure,
                    repeated_error=True,
                    hint="This exact call already failed. Choose a different available tool/arguments or emit the final JSON answer.",
                ), meta
            return dict(
                duplicate_call=True,
                already_returned_in_turn=first_turn,
                hint="Identical read-only call already returned in this episode; reuse the earlier result.",
            ), None

        if error:
            result = error
        elif read_only:
            result = execute(name, args)
        else:
            before = canonical_json_sha256(state)
            result = execute(name, args)
            if canonical_json_sha256(state) != before:
                self.mutation_epoch += 1
                return result, None
        failure = result.get("error")
        if result.get("ok") is False:
            failure = "tool_error"
        self.unavailable_calls += int(failure == UNAVAILABLE)
        if read_only or error or failure in (UNAVAILABLE, "PRE_ACTION_DENY"):
            self.seen[key] = (turn, failure)
        return result, meta

    def respond(self, batch, messages, turn, config, call, *, remaining_tokens: int | None = None):
        """Answer each tool ID, including any suffix beyond the hard call budget."""
        ids = [request["id"] for request in batch]
        if not all(isinstance(i, str) and i for i in ids) or len(set(ids)) != len(ids):
            raise ValueError("Missing or duplicate tool call ID")
        exhausted = self.total_calls >= config.max_calls
        for request in batch:
            if self.total_calls >= config.max_calls:
                result = dict(error="call_limit_reached", hint=FINAL_HINT)
            else:
                fn = request["function"]
                if not isinstance(fn["name"], str):
                    raise ValueError("Invalid tool name")
                result = call(fn["name"], decode(fn["arguments"]), turn=turn)
            messages.append(
                dict(
                    role="tool",
                    tool_call_id=request["id"],
                    content=json.dumps(result, allow_nan=False),
                )
            )
        if turn == config.max_turns:
            return "turn_limit"
        left = config.max_calls - self.total_calls
        if exhausted or (not config.graceful_wrapup and not left):
            return "call_limit"
        notice = None
        if remaining_tokens is not None and remaining_tokens <= max(768, config.max_tokens // 5):
            notice = "low token budget remaining"
        elif turn == config.max_turns - 1:
            notice = "1 turn remaining"
        elif left <= 2:
            notice = f"Remaining tool calls: {left}"
        if config.graceful_wrapup and not self.wrapup_triggered and notice:
            messages.append(dict(role="user", content=f"Budget notice: {notice}. {FINAL_HINT}"))
            self.wrapup_triggered = True
        return None

    def stats(self):
        return dict(
            total_calls=self.total_calls,
            invalid_calls=self.invalid_calls,
            duplicate_calls=self.duplicate_calls,
            unavailable_calls=self.unavailable_calls,
            discover_calls=self.discover_calls,
            wrapup_triggered=self.wrapup_triggered,
        )
