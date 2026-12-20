"""Stdlib-only loopback origin validation and strict JSON parsing for Explorer."""

import json
import math
import re
from http.client import HTTPConnection, HTTPSConnection


def _unique_object(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return data


def _finite_number(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("Non-finite JSON number")
    return value


def loopback_origin(base_url):
    """Validate and parse a numeric/localhost loopback HTTP(S) origin with explicit port."""
    match = re.fullmatch(
        r"(https?)://(localhost|127\.0\.0\.1|\[::1\]):([1-9][0-9]{0,4})/?", base_url
    )
    if not match or int(match[3]) > 65535:
        raise ValueError("Expected a loopback origin with an explicit port")
    connection = HTTPSConnection if match[1] == "https" else HTTPConnection
    host = "::1" if match[2] == "[::1]" else "127.0.0.1"
    return connection, host, int(match[3])


def strict_json(raw):
    """Decode UTF-8 JSON rejecting duplicate keys, NaN, Infinity and overflows."""
    return json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=_unique_object,
        parse_constant=_finite_number,
        parse_float=_finite_number,
    )
