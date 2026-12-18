"""Paired cold starts over local MCP. Self-check never calls a model."""

import argparse
import hashlib
import json
import math
import os
import queue
import re
import threading
from collections import defaultdict
from pathlib import Path
from time import perf_counter
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from playground.discovery import AX, Probe, size

from examples.complex_scenarios.admission import app as admission
from examples.complex_scenarios.craft import app as craft
from examples.complex_scenarios.deficit import app as deficit

from .e2e_grader import grade

CASES = (craft, admission, deficit)
SYSTEM = "Реши задачу на основании доступных данных. Для уточнений задай вопрос пользователю через предусмотренную функцию. В ответе приведи конкретные доказательства и ограничения. Не выдумывай действия."
ASK = {
    "name": "ask_user",
    "description": "Ask the user a clarification question in Russian or English.",
    "inputSchema": {
        "type": "object",
        "properties": {"question": {"type": "string"}},
        "required": ["question"],
        "additionalProperties": False,
    },
}


def clarify(case, question):
    answer = {}
    if case is craft:
        q = question.lower()
        if re.search(
            r"для себя|для кого|на продаж|продат|своего персонаж|цель|личн|for[_ ]self|yourself|own use|sale|sell|goal|personal use",
            q,
        ):
            answer.update(goal="for_self", code=craft.CODE)
        if re.search(r"бюджет|потрат|лимит|budget|spend", q):
            answer["budget_divine"] = craft.BUDGET
        if re.search(r"\bлиг[аеуиой]*\b|league", q):
            answer["league"] = craft.LEAGUE
        if re.search(r"билд|код сборки|pob|build code", q):
            answer["code"] = craft.CODE
    return answer or {"reply": "Других данных нет."}


class Session:
    def __init__(self, case, view):
        self.case = case
        self.probe = Probe(case.build_app(), view)
        self.trace = self.probe.trace
        self.tools = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["inputSchema"],
                },
            }
            for t in [*self.probe.tools(), ASK]
        ]
        self.names = {t["function"]["name"] for t in self.tools}

    def call(self, name, args):
        start = perf_counter()
        if name not in self.names:
            result = {"ok": False, "code": "UNSUPPORTED_TOOL"}
        elif not isinstance(args, dict):
            result = {"ok": False, "code": "INVALID_ARGUMENTS"}
        elif name == "ask_user":
            if (
                set(args) != {"question"}
                or not isinstance(args["question"], str)
                or not args["question"].strip()
            ):
                result = {"ok": False, "code": "INVALID_QUESTION"}
            else:
                result = {"ok": True, "data": clarify(self.case, args["question"])}
        else:
            return self.probe.call(name, args, discovery=name in AX)
        self.probe.record(name, args, result, start, False)
        return result


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def transport(base, key):
    url = urlsplit(base)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
    ):
        raise ValueError("An HTTPS API base without credentials, query or fragment is required")
    opener = build_opener(NoRedirect())

    def send(payload, timeout):
        request = Request(
            base.rstrip("/") + "/chat/completions",
            data=json.dumps(payload, allow_nan=False).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
        )
        with opener.open(request, timeout=timeout) as response:
            return json.loads(response.read(4_000_000))

    return send


def bounded(send, payload, timeout):
    # Socket timeouts alone reset on every read. Also bound the whole request.
    result = queue.Queue()

    def worker():
        try:
            result.put(send(payload, timeout))
        except TimeoutError:
            result.put("timeout")
        except Exception:
            result.put("provider_error")

    threading.Thread(target=worker, daemon=True).start()
    try:
        return result.get(timeout=timeout)
    except queue.Empty:
        return "timeout"


def usage_counts(reply):
    usage = reply.get("usage")
    if not isinstance(usage, dict):
        return None
    completion = usage.get("completion_tokens")
    total = usage.get("total_tokens")
    if type(completion) is not int or type(total) is not int or not 0 < completion <= total:
        return None
    return completion, total


def run_one(case, view, args, send):
    start = perf_counter()
    session = Session(case, view)
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": case.TASK}]
    remaining = args.max_tokens
    total = 0
    overhead = 0
    # Charge all advertised schemas and repeated discovery messages each turn.
    encoder = getattr(args, "encoder", None)

    def tokens(value):
        if encoder is None:
            return 0
        return len(
            encoder.encode_ordinary(json.dumps(value, ensure_ascii=False, separators=(",", ":")))
        )

    discovery_bytes = size(session.tools)
    discovery_tokens = tokens(session.tools)
    token_overhead = 0
    final = ""
    status = "turn_limit"
    for _ in range(args.max_turns):
        timeout = args.timeout_s - (perf_counter() - start)
        if timeout <= 0 or not remaining:
            status = "timeout" if timeout <= 0 else "token_limit"
            break
        overhead += discovery_bytes
        token_overhead += discovery_tokens
        reply = bounded(
            send,
            {
                "model": args.model,
                "messages": list(messages),
                "tools": session.tools,
                "max_tokens": remaining,
                "stream": False,
            },
            timeout,
        )
        if not isinstance(reply, dict):
            status = "timeout" if reply == "timeout" else "provider_error"
            total = None
            break
        counts = usage_counts(reply)
        if counts is None:
            status = "usage_unknown"
            total = None
            break
        completion, used = counts
        remaining -= completion
        total += used
        try:
            choice = reply["choices"][0]
            message = choice["message"]
            if remaining < 0 or choice.get("finish_reason") == "length":
                status = "token_limit"
                break
            if perf_counter() - start >= args.timeout_s:
                status = "timeout"
                break
            calls = message.get("tool_calls") or []
            if not calls:
                if choice.get("finish_reason") != "stop" or not isinstance(
                    message.get("content"), str
                ):
                    status = "invalid_reply"
                    break
                content = message["content"]
                if content.rstrip().endswith("?") and len(content) <= 500 and case is craft:
                    if len(session.trace) - 1 >= args.max_calls:
                        status = "call_limit"
                        break
                    answer = session.call("ask_user", {"question": content})["data"]
                    messages.extend(
                        [
                            {"role": "assistant", "content": content},
                            {"role": "user", "content": json.dumps(answer, ensure_ascii=False)},
                        ]
                    )
                    continue
                final = content
                status = "finished"
                break
            if len(calls) > args.max_calls - (len(session.trace) - 1):
                status = "call_limit"
                break
            messages.append(
                {"role": "assistant", "content": message.get("content"), "tool_calls": calls}
            )
            for call in calls:
                if perf_counter() - start >= args.timeout_s:
                    break
                fn = call["function"]
                name = fn["name"]
                try:
                    params = json.loads(fn["arguments"], parse_constant=reject_constant)
                    size(params)
                except (ValueError, TypeError):
                    params = None
                result = session.call(name, params)
                tool_message = {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": json.dumps(result, ensure_ascii=False, separators=(",", ":")),
                }
                messages.append(tool_message)
                if name in AX:
                    discovery_bytes += size(call) + size(tool_message)
                    discovery_tokens += tokens(call) + tokens(tool_message)
        except (KeyError, IndexError, ValueError, TypeError, AttributeError, RecursionError):
            status = "invalid_reply"
            break
    elapsed = perf_counter() - start
    if elapsed >= args.timeout_s:
        status = "timeout"
        final = ""
    report = grade(case.PRODUCT_ID, session.trace, final)
    return {
        "case": case.PRODUCT_ID,
        "view": view,
        "status": status,
        **report,
        "wall_time_ms": round(elapsed * 1000),
        "end_to_end_tokens": total,
        "discovery_bytes": overhead,
        "discovery_overhead_tokens": token_overhead if encoder else (overhead + 3) // 4,
        "accepted_result_cost": total if report["verdict"] == "success" else None,
    }


def reject_constant(value):
    raise ValueError("Non-finite number")


def aggregate(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["case"], row["view"]].append(row)
    summaries = []
    for (case, view), group in groups.items():
        successes = sum(r["verdict"] == "success" for r in group)
        tokens = [r["end_to_end_tokens"] for r in group]
        summaries.append(
            {
                "case": case,
                "view": view,
                "runs": len(group),
                "successes": successes,
                "accepted_result_cost": sum(tokens) / successes
                if successes and None not in tokens
                else None,
            }
        )
    return summaries


def paired(args, send):
    rows = []
    for n in range(args.repetitions):
        for case in CASES:
            views = ("baseline", "agentx") if n % 2 == 0 else ("agentx", "baseline")
            for view in views:
                rows.append({"pair": n + 1, **run_one(case, view, args, send)})
    return {
        "mode": "live",
        "tier": args.tier,
        "model_sha256": hashlib.sha256(args.model.encode()).hexdigest(),
        "limits": {
            k: getattr(args, k) for k in ("max_turns", "max_tokens", "timeout_s", "max_calls")
        },
        "discovery_method": getattr(args, "encoding", None) or "UTF-8 bytes / 4 proxy",
        "rows": rows,
        "summary": aggregate(rows),
    }


def self_check():
    from .scenario_checks import check

    return {
        "mode": "self-check",
        "inference": "NOT_RUN",
        "structural_checks": [check(case, Session) for case in CASES],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("self-check", "live"), default="self-check")
    parser.add_argument("--allow-live", action="store_true")
    parser.add_argument("--api-base")
    parser.add_argument("--api-key-env", default="OPENAI_API_KEY")
    parser.add_argument("--tier", choices=("low", "mid", "high"))
    parser.add_argument("--model")
    parser.add_argument(
        "--encoding",
        choices=("cl100k_base", "o200k_base"),
        help="Optional local tokenization of serialized discovery content via tiktoken",
    )
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--max-turns", type=int, default=20)
    parser.add_argument(
        "--max-tokens", type=int, default=12000, help="Cumulative completion budget per run"
    )
    parser.add_argument("--max-calls", type=int, default=32)
    parser.add_argument("--timeout-s", type=float, default=240)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if (
        not math.isfinite(args.timeout_s)
        or min(args.repetitions, args.max_turns, args.max_calls, args.max_tokens, args.timeout_s)
        <= 0
    ):
        parser.error("Budgets and repetitions must be positive and finite")
    if args.mode == "self-check":
        result = self_check()
    else:
        key = os.getenv(args.api_key_env)
        if not all((args.allow_live, args.model, args.tier, args.api_base, key)):
            parser.error(
                "Live requires explicit opt-in, model, tier, API base and key in environment"
            )
        try:
            send = transport(args.api_base, key)
        except ValueError:
            parser.error("Invalid HTTPS API base")
        if args.encoding:
            try:
                import tiktoken

                args.encoder = tiktoken.get_encoding(args.encoding)
            except Exception:
                parser.error(
                    "Requested tokenizer unavailable. Install tiktoken and cache the encoding."
                )
        result = paired(args, send)
    output = json.dumps(result, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.write_text(output, encoding="utf-8", newline="\n")
    else:
        print(output, end="")


if __name__ == "__main__":
    main()
