"""Offline failures and accounting for one logical provider request."""

import json
from dataclasses import replace
from http.client import RemoteDisconnected
from unittest.mock import Mock, call
from urllib.error import HTTPError, URLError

import pytest
from benchmarks import matryoshka_value_benchmark as bench
from benchmarks import value_common as common


def http(status, after=""):
    return HTTPError("https://example.invalid", status, "", {"Retry-After": after}, None)


@pytest.fixture
def sleep(monkeypatch):
    pause = Mock()
    monkeypatch.setattr(common.time, "sleep", pause)
    return pause


@pytest.mark.parametrize(
    "error",
    [http(n) for n in (429, 500, 502, 503, 504)]
    + [URLError("offline"), TimeoutError(), ConnectionResetError(), RemoteDisconnected()],
)
def test_transient_retry_preserves_request(error, sleep):
    send = Mock(side_effect=[error, http(503), {"ok": True}])
    payload = {"model": "fixture"}
    assert common.transport(send, payload, 30) == ({"ok": True}, 2)
    assert sleep.call_args_list == [call(1), call(3)]
    assert all(c.args[0] is payload for c in send.call_args_list)
    assert all(0 < c.args[1] <= 30 for c in send.call_args_list)


@pytest.mark.parametrize(
    "error",
    [http(n) for n in (400, 401, 403, 404, 501)]
    + [json.JSONDecodeError("invalid", "", 0), ValueError(), ConnectionRefusedError()],
)
def test_permanent_failure_is_terminal(error, sleep):
    send = Mock(side_effect=error)
    assert common.transport(send, {}, 30) == ("provider_error", 0)
    send.assert_called_once()
    sleep.assert_not_called()


@pytest.mark.parametrize("after,delay", [("0", 0), ("10", 10), ("11", 1), ("bad", 1)])
def test_retry_after_is_bounded(after, delay, sleep):
    send = Mock(side_effect=[http(429, after), {}])
    assert common.transport(send, {}, 30) == ({}, 1)
    sleep.assert_called_once_with(delay)


def test_no_retry_past_deadline(sleep):
    send = Mock(side_effect=TimeoutError())
    assert common.transport(send, {}, 0.5) == ("timeout", 0)
    sleep.assert_not_called()
    send.assert_called_once()


@pytest.mark.parametrize("exhausted", [True, False])
def test_symmetric_retry_metadata_and_signature(exhausted, sleep):
    config = bench.Config("fixture", "low", "offline")
    reply = {
        "model": config.model,
        "choices": [{"message": {"content": "invalid JSON"}, "finish_reason": "stop"}],
        "usage": {"completion_tokens": 1, "total_tokens": 3},
    }
    signatures = set()
    for arm in bench.ARMS:
        send = Mock(side_effect=[http(502), http(503), http(504) if exhausted else reply])
        row = bench.run_one("B8", arm, 0, config, send)
        signatures.add(row["signature"])
        (request,) = row["requests"]
        assert request["retries"] == 2 and send.call_count == 3
        if exhausted:
            assert row["stop"] == "provider_error" and row["tokens"] is None
        else:
            assert row["parse_status"] == "parse_error" and row["tokens"] == 3
        changed = replace(config, retry_protocol="none")
        other = bench.run_one("B8", arm, 0, changed, lambda *_: reply)
        assert other["signature"] != row["signature"] and other["requests"][0]["retries"] == 0
    assert len(signatures) == 1
