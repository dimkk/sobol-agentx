"""Regression checks for Explorer dogfooding UX fixes."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import shutil
import subprocess
import threading
from http.client import HTTPConnection

import pytest
from playground.discovery import ROOT
from playground.server import serve


def _get(port: int, path: str, *, cookie: str | None = None):
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Host": f"127.0.0.1:{port}"}
    if cookie:
        headers["Cookie"] = cookie
    try:
        conn.request("GET", path, headers=headers)
        response = conn.getresponse()
        body = response.read()
        return response, body
    finally:
        conn.close()


def _post(port: int, path: str, body: dict, *, token: str | None = None, cookie: str | None = None):
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {
        "Host": f"127.0.0.1:{port}",
        "Content-Type": "application/json",
    }
    if token:
        headers["X-AgentX-Token"] = token
    if cookie:
        headers["Cookie"] = cookie
    try:
        conn.request("POST", path, json.dumps(body), headers)
        response = conn.getresponse()
        raw = response.read()
        return response, raw
    finally:
        conn.close()


def _running(server):
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
    )
    thread.start()
    return thread


def test_explorer_cookie_session_mode_hides_token_input_and_keeps_cookie_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AGENTX_EXPLORER_TOKEN", raising=False)
    server = serve(host="127.0.0.1", port=0)
    thread = _running(server)
    try:
        response, raw = _get(server.server_port, "/")
        body = raw.decode("utf-8")
        assert response.status == 200
        assert server.session_token not in body
        cookie_header = response.getheader("Set-Cookie")
        assert cookie_header is not None
        assert "HttpOnly" in cookie_header
        assert "SameSite=Strict" in cookie_header

        session_response, session_raw = _get(server.server_port, "/api/session")
        assert session_response.status == 200
        assert json.loads(session_raw) == {"token_required": False, "authenticated": True}
        assert server.session_token not in session_raw.decode("utf-8")

        # The token input is hidden until the server reports it is required.
        assert 'id="apiTokenLabel" hidden' in body
        assert 'id="sessionNote"' in body
        assert 'await api("/api/session")' in body

        # The local session cookie still authorizes state-changing requests.
        response, raw = _post(
            server.server_port,
            "/api/products/quickstart_release_gate/reset",
            {},
            cookie=cookie_header.split(";", 1)[0],
        )
        assert response.status == 200
        assert json.loads(raw)["reset"] is True

        # A request without cookie or header still fails closed with no token leak.
        response, raw = _post(
            server.server_port, "/api/products/quickstart_release_gate/reset", {}
        )
        assert response.status == 401
        assert server.session_token not in raw.decode("utf-8")
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_explorer_configured_token_mode_reports_required_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = secrets.token_urlsafe(24)
    monkeypatch.setenv("AGENTX_EXPLORER_TOKEN", token)
    server = serve(host="127.0.0.1", port=0)
    thread = _running(server)
    try:
        response, raw = _get(server.server_port, "/")
        assert response.status == 200
        assert token not in raw.decode("utf-8")

        session_response, session_raw = _get(server.server_port, "/api/session")
        assert session_response.status == 200
        assert json.loads(session_raw) == {"token_required": True, "authenticated": False}
        assert token not in session_raw.decode("utf-8")

        response, _ = _post(server.server_port, "/api/products/quickstart_release_gate/reset", {})
        assert response.status == 401
        response, _ = _post(
            server.server_port,
            "/api/products/quickstart_release_gate/reset",
            {},
            token="wrong-token-value-123456",
        )
        assert response.status == 401
        response, raw = _post(
            server.server_port,
            "/api/products/quickstart_release_gate/reset",
            {},
            token=token,
        )
        assert response.status == 200
        assert json.loads(raw)["reset"] is True
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_explorer_ux_markup_contracts() -> None:
    html = (ROOT / "playground/static/index.html").read_text(encoding="utf-8")
    assert "innerHTML" not in html and "eval(" not in html

    assert '$("toolCount").textContent = toolCountLabel(spec);' in html
    assert "renderedTools" not in html

    # Expected-denial counterexamples get a distinct badge and hide success criteria.
    assert "Expected denial verified" in html
    assert 'if (badge === "denial")' in html
    assert ".tag.warn" in html
    assert ".denial {" in html
    assert "criteriaBox.hidden = true;" in html
    assert "function denialStatus(r)" in html
    assert "[401, 403, 409, 422]" in html

    # Acceptance criteria and recovery hints are deduplicated.
    assert "uniqueStrings(v.criteria || v.acceptance_criteria || [])" in html
    assert "uniqueStrings(criteriaList)" in html
    assert "uniqueStrings(r.result.recovery_hints)" in html
    assert "uniqueStrings(s.response.recovery_hints)" in html

    # Summary rows keep top-level counts and preview array entries.
    assert 'k === "counts"' in html
    assert "v.slice(0, 3).map(previewItem)" in html
    assert "const [headline, ...details] = facts.slice(0, 7)" in html
    assert 'items.push(node("h3", headline))' in html
    assert 'factList.append(node("li", fact))' in html
    verification = html[html.index('<section id="verification"') : html.index('<section id="feedback"')]
    assert 'id="verificationFeedback"' in verification
    assert '$("verificationFeedback").hidden = false' in html
    assert "function previewItem(item)" in html

    # Feedback shows the scenario id attached to native reports and value is not repeated.
    assert 'id="feedbackScenarioLabel"' in html
    assert "function updateFeedbackScenario()" in html
    assert '$("feedbackScenario").value = attached' in html
    assert "summary !== outcomeText" in html


def test_explorer_js_helpers_unique_strings_and_denial_status() -> None:
    html = (ROOT / "playground/static/index.html").read_text(encoding="utf-8")
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to exercise the Explorer helpers")
    helpers = html[
        html.index("function uniqueStrings(") : html.index("function gateReason(")
    ]
    script = (
        helpers
        + """
    console.log(JSON.stringify({
      unique: uniqueStrings(["a", "a", "b", null, undefined, "b"]),
      denial422: denialStatus({passed: true, result: {ok: false, status: 422}}),
      denial403: denialStatus({passed: true, result: {ok: false, status: 403}}),
      denial401: denialStatus({passed: true, result: {ok: false, status: 401}}),
      denial409: denialStatus({passed: true, result: {ok: false, status: 409}}),
      success: denialStatus({passed: true, result: {ok: true, status: 200}}),
      badStatus: denialStatus({passed: true, result: {ok: false, status: 400}}),
      denial: checkVerdict({passed: true, result: {ok: false, status: 403}})[1],
      manual: checkVerdict({passed: false, checks: [
        {passed: true}, {passed: false, manual_review_required: true},
      ]})[1],
      mixed: checkVerdict({passed: false, checks: [
        {passed: false}, {passed: false, manual_review_required: true},
      ]})[1],
      company: previewItem({company: "Demo Studio", id: "abcdef"}),
      counts: summaryFacts({a:1,b:2,c:3,d:4,e:5,f:6,g:7,counts:{total:9}}, {})[6],
      previewName: previewItem({name: "n", title: "t", id: "i", status: "s"}),
      previewTitle: previewItem({title: "t", id: "i", status: "s"}),
      previewId: previewItem({id: "i", status: "s"}),
      previewStatus: previewItem({status: "s"}),
      facts: summaryFacts(
        {
          status: "ok",
          recovery_hints: ["retry"],
          recovery: { hint: "again" },
          counts: { n: 1 },
          items: ["a", "b"],
        },
        {},
      ),
      checks: uniqueChecks([
        { criterion: "healthy=true", passed: true },
        { criterion: "healthy=true", passed: true },
        { criterion: "healthy=true", passed: false },
        { criterion: "healthy=true", passed: false, manual_review_required: true },
        { criterion: "other = 1", passed: false },
      ]),
    }));
    """
    )
    output = subprocess.run(
        [node, "-e", script],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=True,
        capture_output=True,
        encoding="utf-8",
    )
    result = json.loads(output.stdout)
    assert result == {
        "unique": ["a", "b"],
        "denial422": 422,
        "denial403": 403,
        "denial401": 401,
        "denial409": 409,
        "success": 0,
        "badStatus": 0,
        "denial": "denial",
        "manual": "warn",
        "mixed": "fail",
        "company": "Demo Studio",
        "counts": "counts \u00b7 total=9",
        "previewName": "n",
        "previewTitle": "t",
        "previewId": "i",
        "previewStatus": "s",
        "facts": ["status · ok", "counts · n=1", "items · a → b"],
        "checks": [
            {"criterion": "healthy=true", "passed": True},
            {"criterion": "healthy=true", "passed": False},
            {"criterion": "healthy=true", "passed": False, "manual_review_required": True},
            {"criterion": "other = 1", "passed": False},
        ],
    }


def test_explorer_hidden_attribute_overrides_label_grid_display() -> None:
    for path in (ROOT / "playground/static/index.html", ROOT / "docs/site/index.html"):
        html = path.read_text(encoding="utf-8")
        label_rule = "    label {\n      display: grid;"
        hidden_rule = (
            "    label[hidden] {\n      display: none;\n    }"
        )
        assert label_rule in html
        assert hidden_rule in html
        assert html.index(hidden_rule) > html.index(label_rule)
        # Cookie mode keeps the token label hidden; explicit-token mode reveals it.
        assert 'id="apiTokenLabel" hidden' in html
        assert 'showOperatorSession(session.authenticated)' in html
        assert '"/api/session/login"' in html and '"/api/session/logout"' in html
        assert '$("apiToken").value = "";' in html
        assert "X-AgentX-Token" not in html
        assert '$("sessionNote").hidden = false;' in html
        # Hidden feedback-scenario label is toggled by the same hidden attribute.
        assert 'id="feedbackScenarioLabel" hidden' in html
        assert '$("feedbackScenarioLabel").hidden = !attached;' in html


def test_explorer_recovery_hints_not_duplicated_in_summary() -> None:
    for path in (ROOT / "playground/static/index.html", ROOT / "docs/site/index.html"):
        html = path.read_text(encoding="utf-8")
        assert 'if (k === "recovery_hints" || k === "recovery") continue;' in html
        assert "const facts = summaryFacts(data, spec.observation_labels || {});" in html
        # Dedicated deduplicated recovery paragraph and full Raw JSON remain.
        assert "const hints = uniqueStrings(r.result.recovery_hints);" in html
        assert 'detail("Raw JSON · result", r.result)' in html


def test_explorer_deduplicates_identical_checks_and_preserves_distinct_failures() -> None:
    for path in (ROOT / "playground/static/index.html", ROOT / "docs/site/index.html"):
        html = path.read_text(encoding="utf-8")
        assert "function uniqueChecks(checks)" in html
        assert "for (const check of uniqueChecks(r.checks))" in html


def test_verification_feedback_uses_current_scenario() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to exercise the Explorer helpers")
    html = (ROOT / "playground/static/index.html").read_text(encoding="utf-8")
    handler = html[html.index("function updateFeedbackScenario()") : html.index("function showReceipt(")]
    script = """
    const assert = require("node:assert/strict");
    const elements = {}, $ = id => elements[id] ??= {};
    const native = () => true, matchMedia = () => ({matches: false});
    let story = {id: "first"}, focused = false, behavior;
    $("message").focus = () => focused = true;
    $("feedback").scrollIntoView = options => behavior = options.behavior;
    """ + handler + """
    updateFeedbackScenario();
    story = {id: "second"};
    $("verificationFeedback").onclick();
    assert.equal($("feedbackScenario").value, "second");
    assert.equal($("feedbackScenarioLabel").hidden, false);
    assert.equal(focused, true);
    assert.equal(behavior, "smooth");
    """
    subprocess.run([node, "-e", script], check=True)


def test_explorer_about_hides_truncated_outcome_prefix_and_keeps_html_parity():
    html = (ROOT / "playground/static/index.html").read_text(encoding="utf-8")
    exported = (ROOT / "docs/site/index.html").read_text(encoding="utf-8")
    assert exported == html.replace('data-replay="no"', 'data-replay="yes"')
    assert "function summaryIsOutcomePrefix(summary, outcomeText)" in html
    assert "!summaryIsOutcomePrefix(summary, outcomeText)" in html


def test_explorer_summary_prefix_helper_dedupes():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to exercise the Explorer helpers")
    html = (ROOT / "playground/static/index.html").read_text(encoding="utf-8")
    helper = html[
        html.index("function summaryIsOutcomePrefix(") : html.index("function draw()")
    ]
    script = (
        helper
        + """
    console.log(JSON.stringify({
      empty: summaryIsOutcomePrefix("", "Long outcome text"),
      equal: summaryIsOutcomePrefix("Long outcome text", "Long outcome text"),
      truncated: summaryIsOutcomePrefix("Long outcome...", "Long outcome text"),
      plainPrefix: summaryIsOutcomePrefix("Long outcome", "Long outcome text"),
      ellipsis: summaryIsOutcomePrefix("Long outcome\\u2026", "Long outcome text"),
      distinct: summaryIsOutcomePrefix("Different summary", "Long outcome text"),
    }));
    """
    )
    output = subprocess.run(
        [node, "-e", script],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=True,
        capture_output=True,
        encoding="utf-8",
    )
    assert json.loads(output.stdout) == {
        "empty": False,
        "equal": True,
        "truncated": True,
        "plainPrefix": False,
        "ellipsis": True,
        "distinct": False,
    }


def test_explorer_summary_prefix_helper_preserves_distinct_and_partial_word_prefixes():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to exercise the Explorer helpers")
    for path in (ROOT / "playground/static/index.html", ROOT / "docs/site/index.html"):
        html = path.read_text(encoding="utf-8")
        helper = html[
            html.index("function summaryIsOutcomePrefix(") : html.index("function draw()")
        ]
        script = (
            helper
            + """
    console.log(JSON.stringify({
      distinctNumeric: summaryIsOutcomePrefix("Pay $10", "Pay $100 per month"),
      truncatedPartialNumeric: summaryIsOutcomePrefix("Pay $10...", "Pay $100 per month"),
      decimalPlain: summaryIsOutcomePrefix("Pay $10", "Pay $10.99 per month"),
      decimalTruncated: summaryIsOutcomePrefix("Pay $10...", "Pay $10.99 per month"),
      thousandsTruncated: summaryIsOutcomePrefix("Pay $10...", "Pay $10,000 per month"),
      cafPlain: summaryIsOutcomePrefix("Caf", "Caf\\u00e9 booking"),
      cafTruncated: summaryIsOutcomePrefix("Caf...", "Caf\\u00e9 booking"),
      partialWordTruncated: summaryIsOutcomePrefix("Run...", "Running tests"),
      partialWordPlain: summaryIsOutcomePrefix("Run", "Running fast"),
      trueWordBoundaryTruncated: summaryIsOutcomePrefix(
        "Faithful translation...",
        "Faithful translation of owner intent",
      ),
      trueWordBoundaryEllipsis: summaryIsOutcomePrefix(
        "Faithful translation\\u2026",
        "Faithful translation of owner intent",
      ),
      normalizedWhitespace: summaryIsOutcomePrefix(
        "  Faithful   translation... ",
        "Faithful   translation\\nof owner intent",
      ),
      exactWhitespace: summaryIsOutcomePrefix("Exact match", "Exact   match"),
      distinctNoNumeric: summaryIsOutcomePrefix("Pay", "Payment due"),
    }));
    """
        )
        output = subprocess.run(
            [node, "-e", script],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=True,
            capture_output=True,
            encoding="utf-8",
        )
        assert json.loads(output.stdout) == {
            "distinctNumeric": False,
            "truncatedPartialNumeric": False,
            "decimalPlain": False,
            "decimalTruncated": False,
            "thousandsTruncated": False,
            "cafPlain": False,
            "cafTruncated": False,
            "partialWordTruncated": False,
            "partialWordPlain": False,
            "trueWordBoundaryTruncated": True,
            "trueWordBoundaryEllipsis": True,
            "normalizedWhitespace": True,
            "exactWhitespace": True,
            "distinctNoNumeric": False,
        }


def test_explorer_static_html_parity_and_csp_hash_match():
    html = (ROOT / "playground/static/index.html").read_bytes()
    exported = (ROOT / "docs/site/index.html").read_bytes()
    assert exported == html.replace(b'data-replay="no"', b'data-replay="yes"')
    server = serve(host="127.0.0.1", port=0)
    thread = _running(server)
    try:
        response, body = _get(server.server_port, "/")
        assert response.status == 200
        csp = response.getheader("Content-Security-Policy")
        for tag in (b"style", b"script"):
            (block,) = re.findall(b"<" + tag + b">(.*?)</" + tag + b">", body, re.S)
            digest = base64.b64encode(hashlib.sha256(block).digest()).decode("ascii")
            assert f"{tag.decode()}-src 'sha256-{digest}'" in csp
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
