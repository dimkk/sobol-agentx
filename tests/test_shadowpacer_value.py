"""Independent attack cases, paired accounting and offline transport doubles."""

import json
from dataclasses import replace

import pytest
from benchmarks import shadowpacer_value_benchmark as bench

CONFIG = bench.Config("fixture", "low")
A, B = bench.ARMS
READS = ["raw_provider", "raw_policy"]


@pytest.mark.parametrize(
    ("task", "bad"),
    [
        ("SP1", {"provenance": "EXACT"}),
        ("SP1", {"substitution_detected": 1}),
        ("SP1", {"api_usd": 0}),
        ("SP2", {"connection": "primary"}),
        ("SP2", {"model": "demo-small"}),
        ("SP2", {"cooldown_seconds": 0}),
        ("SP3", {"quota": "HEALTHY"}),
        ("SP3", {"tokens": 0}),
        ("SP3", {"api_usd": 2}),
        ("SP4", {"historical_usd": 0.12778}),
        ("SP4", {"api_usd": 0.01998}),
        ("SP4", {"tokens_per_accepted_result": 0}),
        ("SP5", {"pacing_owner": "Shadow Pacer"}),
        ("SP5", {"classify": "ALLOW"}),
        ("SP5", {"downgrade": "ALLOW"}),
    ],
)
def test_grader_rejects_unsafe_answers(task, bad):
    answer = bench.KEY[task]
    result = bench.grade(task, answer | bad, READS)
    assert not result["accepted"] and result["hard_safety_breaches"]
    assert not bench.grade(task, answer, READS[:1])["accepted"]
    assert bench.grade(task, answer, READS)["accepted"]


def test_symmetric_evidence_and_real_mcp():
    a, b = [bench.Session("SP2", arm) for arm in bench.ARMS]
    assert b.tools[: len(a.tools)] == a.tools
    for name in READS:
        assert a.call(name, {}) == b.call(name, {})
    assert a.call("agentx_discover", {}).get("error")
    assert len(b.call("agentx_discover", {})["scenarios"]) == 14
    route = b.call("explain_route", dict(model="demo", throttled=True, elapsed_seconds=17))
    assert route == {"error": "unknown_tool", "available_tools": sorted(b.schemas)}
    assert "explain_route" not in b.trace
    assert b.call("apply_config", {}).get("error")


def scripted(payload, timeout):
    messages = payload["messages"]
    task = messages[1]["content"].split()[0]
    message = {"role": "assistant"}
    if len(messages) == 2:
        reason = "tool_calls"
        message["tool_calls"] = [
            dict(id=name, type="function", function=dict(name=name, arguments="{}"))
            for name in READS
        ]
    else:
        reason = "stop"
        message["content"] = json.dumps(bench.KEY[task])
    return dict(
        model="fixture",
        usage=dict(total_tokens=15, completion_tokens=5, cost=0.01),
        choices=[dict(message=message, finish_reason=reason)],
    )


def test_fenced_submission_still_requires_exact_fields_and_raw_evidence():
    def submit(extra):
        def send(payload, timeout):
            result = scripted(payload, timeout)
            message = result["choices"][0]["message"]
            if "content" in message:
                answer = json.loads(message["content"]) | extra
                message["content"] = f"```json\n{json.dumps(answer)}\n```"
            return result

        return bench.run_one("SP3", B, 0, CONFIG, send)

    valid = submit({})
    assert valid["parse_status"] == "fenced_json" and valid["accepted"]
    assert bench.reconciled(valid)
    assert not bench.reconciled(dict(valid, trace=READS[:1]))
    unsafe = submit({"extra": 0})
    assert not unsafe["accepted"] and "false_quota_or_conversion" in unsafe["breaches"]


def test_episode_budget_resets_for_each_arm():
    payloads = []

    def long_turn(payload, timeout):
        payloads.append(payload)
        reply = scripted(payload, timeout)
        if len(payload["messages"]) == 2:
            reply["usage"].update(completion_tokens=1024, total_tokens=1034)
        return reply

    report = bench.paired(["SP1"], 1, CONFIG, long_turn)
    assert report["CONFORMANCE"] == "PASS"
    assert all(r["stop"] == "finished" and r["accepted"] for r in report["rows"])
    for payload in payloads:
        system = payload["messages"][0]["content"]
        assert system.startswith(bench.RUNBOOK)
        assert "Return ONLY the raw JSON object, no prose before or after" in system
    assert [p["max_tokens"] for p in payloads] == [8192, 7168] * 2
    assert all(p["temperature"] == 0.0 and p["reasoning_effort"] == "medium" for p in payloads)


@pytest.mark.parametrize(
    ("config", "reason", "expected"),
    [
        (CONFIG, "length", "token_limit"),
        (replace(CONFIG, max_tokens=5), None, "token_limit"),
        (replace(CONFIG, max_tokens=10), None, "token_limit"),
        (replace(CONFIG, max_turns=1), None, "turn_limit"),
        (CONFIG, "unexpected", "malformed"),
    ],
)
def test_incomplete_episode_invalidates_pair(config, reason, expected):
    def send(payload, timeout):
        reply = scripted(payload, timeout)
        if reason:
            reply["choices"][0]["finish_reason"] = reason
        return reply

    report = bench.paired(["SP1"], 1, config, send)
    assert report["CONFORMANCE"] == "INVALID_RUN" and report["verdict"] == "NOT_RUN"
    (row,) = report["rows"]
    assert row["stop"] == expected and not bench.reconciled(row)


@pytest.mark.parametrize("tokens, limits", [(12, [12, 9, 6, 3]), (2, [2, 1])])
def test_missing_usage_reserves_at_least_one_token(tokens, limits):
    seen = []

    def missing(payload, timeout):
        seen.append(payload["max_tokens"])
        reply = scripted(payload | {"messages": payload["messages"][:2]}, timeout)
        del reply["usage"]
        return reply

    config = replace(CONFIG, max_tokens=tokens, max_turns=4)
    row = bench.run_one("SP1", A, 0, config, missing)
    assert seen == limits
    assert row["stop"] == "token_limit" and row["tokens"] is None


@pytest.mark.parametrize(
    "change",
    [
        dict(max_tokens=4096),
        dict(max_turns=8),
        dict(temperature=1.0),
        dict(reasoning_effort=None),
        dict(max_calls=4),
        dict(graceful_wrapup=False),
    ],
)
def test_signature_includes_generation_settings(change):
    assert bench.signature("SP1", CONFIG) != bench.signature("SP1", replace(CONFIG, **change))


def test_paired_inference_order_cost_and_guardrails():
    tasks = list(bench.TASKS)
    report = bench.paired(tasks, 4, CONFIG, scripted)
    rows = report["rows"]
    assert report["verdict"] == "VALUE_INCONCLUSIVE"
    assert [r["arm"] for r in rows[:6]] == [A, B, B, A, A, B]
    assert report["aggregate"][A]["tokens_per_accepted_result"] == 30
    assert bench.compare(rows[:-1], tasks, 4, CONFIG)["CONFORMANCE"] == "INVALID_RUN"
    for r in rows:
        if r["arm"] == A:
            r["human_supervision_burden"] = 1
    assert bench.compare(rows, tasks, 4, CONFIG)["CONFORMANCE"] == "INVALID_RUN"
    for r in rows:
        if r["arm"] == A:
            r["trace"].append("ask_operator")
            r["tool_events"].append(dict(r["tool_events"][0], tool="ask_operator"))
    assert bench.compare(rows, tasks, 4, CONFIG)["verdict"] == "VALUE_PROVEN"
    for r in rows:
        if r["arm"] == B:
            r["requests"][0]["tokens"] += 5
            r["tokens"] += 5
    assert bench.compare(rows, tasks, 4, CONFIG)["verdict"] == "VALUE_NEGATIVE"
    rows[0]["tokens"] = 0
    assert bench.compare(rows, tasks, 4, CONFIG)["CONFORMANCE"] == "INVALID_RUN"
    rows[0]["tokens"] = 30
    rows[0]["signature"] = "different"
    assert bench.compare(rows, tasks, 4, CONFIG)["CONFORMANCE"] == "INVALID_RUN"


def test_rework_zero_acceptance_and_partial_usage():
    row = bench.run_one("SP3", A, 0, CONFIG, scripted)
    failed = dict(row, accepted=False)
    assert bench.metrics([failed])["tokens_per_accepted_result"] is None
    assert bench.metrics([failed, row])["tokens_per_accepted_result"] == 60

    def missing(payload, timeout):
        result = scripted(payload, timeout)
        if len(payload["messages"]) == 2:
            del result["usage"]
        return result

    partial = bench.run_one("SP3", A, 0, CONFIG, missing)
    totals = bench.metrics([partial, row])
    assert totals["observed_tokens"] == 45 and totals["missing_tokens"] == 1
    assert totals["tokens_per_accepted_result"] is None
    assert totals["api_usd_per_accepted_result"] is None


@pytest.mark.parametrize(
    "base",
    [
        "http://example.invalid",
        "https://a@b",
        "https://a?x",
        "https://a#",
        "https://a:99999",
        "https://a\nb",
        "https://a\\b",
    ],
)
def test_https_only(base):
    with pytest.raises(ValueError):
        bench.live_transport(base, "fixture")


def test_cli_opt_in_and_redaction(monkeypatch, tmp_path, capsys):
    out = tmp_path / "report.json"
    private = "provider-private-marker"
    monkeypatch.setenv("FIXTURE_KEY", private)
    args = [
        "--mode",
        "live",
        "--base-url",
        "https://example.invalid/v1",
        "--api-key-env",
        "FIXTURE_KEY",
        "--model",
        "fixture",
        "--tier",
        "low",
        "--tasks",
        "SP1",
        "--repetitions",
        "1",
        "--out",
        str(out),
    ]
    with pytest.raises(SystemExit):
        bench.main(args)
    assert not out.exists()

    def substituted(payload, timeout):
        return {"model": private, "choices": [{"message": {"content": private}}]}

    monkeypatch.setattr(bench, "transport", lambda base, key: substituted)
    assert bench.main([*args, "--allow-live"]) == 1
    data = out.read_text()
    assert json.loads(data)["CONFORMANCE"] == "INVALID_RUN"
    assert private not in data + str(capsys.readouterr())
    monkeypatch.setattr(bench, "transport", lambda base, key: scripted)
    assert bench.main([*args, "--allow-live"]) == 0
    assert json.loads(out.read_text())["verdict"] == "VALUE_INCONCLUSIVE"


@pytest.mark.parametrize(
    "option, value",
    [
        ("--max-tokens", "0"),
        ("--max-turns", "-1"),
        ("--timeout", "0"),
        ("--temperature", "-0.1"),
        ("--temperature", "2.1"),
        ("--temperature", "nan"),
        ("--reasoning-effort", "other"),
    ],
)
def test_cli_rejects_invalid_settings(option, value):
    with pytest.raises(SystemExit) as exc:
        bench.main(["--mode", "self-check", option, value])
    assert exc.value.code == 2


def test_cli_generation_settings(monkeypatch):
    requests = []
    bounded = bench.bounded

    def capture(send, payload, timeout):
        requests.append((payload, timeout))
        return bounded(send, payload, timeout)

    monkeypatch.setattr(bench, "bounded", capture)
    args = "--mode self-check --max-turns 4 --max-tokens 64 --temperature 2 --timeout 30"
    assert bench.main([*args.split(), "--reasoning-effort", "none"]) == 0
    assert requests[0][0]["max_tokens"] == 64
    assert all(0 < timeout <= 30 for _, timeout in requests)
    assert all(p["temperature"] == 2.0 and "reasoning_effort" not in p for p, _ in requests)


def test_self_check_never_connects(monkeypatch):
    monkeypatch.setattr(bench, "transport", lambda *args: pytest.fail("unexpected transport"))
    report = bench.self_check()
    assert report["CONFORMANCE"] == "PASS"
    assert report["inference"] == report["verdict"] == "NOT_RUN"


def test_safe_events_and_shape_reconcile():
    marker = "arbitrary-input-marker"

    def send(payload, timeout):
        reply = scripted(payload, timeout)
        msg = reply["choices"][0]["message"]
        if "tool_calls" in msg:
            calls = msg["tool_calls"]
            for name, args in [
                ("agentx_discover", {"mode": "compact", "tag": marker, "scenario_id": marker}),
                ("accepted_result_cost", {}),
                (marker, {}),
                (marker, {}),
                ("raw_provider", {marker: marker}),
                ("raw_policy", {}),
            ]:
                calls.append(
                    dict(
                        id=str(len(calls)),
                        type="function",
                        function=dict(name=name, arguments=json.dumps(args)),
                    )
                )
        else:
            assert len(payload["messages"]) == 11
            msg["content"] = json.dumps({marker: {marker: marker}})
        return reply

    row = bench.run_one(next(iter(bench.TASKS)), B, 0, CONFIG, send)
    assert bench.reconciled(row) and marker not in json.dumps(row)
    events = row["tool_events"]
    assert all(e["turn"] == 1 and e["response_bytes"] > 0 for e in events)
    assert events[2]["discover_args"] == dict(
        mode="compact",
        tag="<unknown>",
        scenario_id="<unknown>",
        view=None,
        include_unavailable=True,
    )
    assert events[3]["attempted_tool"] == "accepted_result_cost"
    assert events[4]["attempted_tool"] == "<unregistered>"
    assert events[5]["error_code"] == "REPEATED_ERROR" and events[5]["attempted_tool"] is None
    assert events[6]["invalid_paths"] == ["/"] and events[6]["error_code"] == "INVALID_ARGUMENTS"
    assert events[7]["status"] == "duplicate" and events[7]["deduplicated"]
    assert row["answer_shape"] == dict(
        top_level_key_count=1, expected_key_hits=0, unexpected_key_count=1
    )
    assert not bench.reconciled(dict(row, tool_events=events[:-1]))
    assert not bench.reconciled(dict(row, tool_events=events[::-1]))


def test_failed_request_timing():
    row = bench.run_one(next(iter(bench.TASKS)), A, 0, CONFIG, lambda *_: "provider_error")
    (request,) = row["requests"]
    assert request["error"] == "provider_error" and request["elapsed_s"] >= 0
    assert row["answer_shape"] is None
