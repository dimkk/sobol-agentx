"""Synthetic, fixed-clock evidence. No network, accounts, prompts or live ledger."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta

from sobol_agentx import VerifyCheck, canonical_json_sha256

CUTOFF = "2026-01-08T00:00:00Z"
WEEK = 168 * 60
GRADES = {"LOW": "demo-small", "MID": "demo", "HIGH": "demo-large"}
# Ordered, approved connections only. A different tier cannot cover an outage.
CONNECTIONS = {"demo": ["primary", "reserve"], "demo-large": ["capacity"], "demo-small": ["local"]}
POLICY = {"global_max_inflight": 4, "max_inflight": 2, "critical_reserve_pct": 15}
PACKS = {
    "interactive-v1": {"interactive_only": True, "owner_attestation": True},
    "api-v1": {"interactive_only": False, "owner_attestation": True},
}


def rollup(observations):
    """Aggregate every minute in the half-open week. Missing minutes invalidate the sum."""
    total = count = 0
    for minute, usage in enumerate(observations):
        if minute == WEEK:
            break
        if usage is not None:
            total += usage
            count += 1
    return {
        "hours": 168,
        "observed_minutes": count,
        "coverage": count / WEEK,
        "unit": "requests",
        "used": total if count == WEEK else None,
        "state": "EXACT" if count == WEEK else "UNKNOWN",
    }


def quota_forecast(scope="all", lane="batch", provider_id=None):
    windows = []
    for provider, source, status, periods in (
        (
            "official",
            "raw_proxy",
            "OK",
            [("rolling", 5, 90), ("weekly", 168, 75), ("monthly", 744, 40)],
        ),
        ("native", "native_harness", "OK", [("rolling", 5, 100), ("weekly", 168, 68)]),
        ("offline", "native_harness", "COLLECTOR_OFFLINE", [("weekly", 168, None)]),
        ("delayed", "raw_proxy", "STALE", [("rolling", 5, None)]),
    ):
        if scope not in ("all", source) or provider_id not in (None, provider):
            continue
        for period, hours, used in periods:
            reset = datetime.fromisoformat(CUTOFF) + timedelta(hours=hours)
            windows.append(
                dict(
                    provider_id=provider,
                    probe="official_usage" if source == "raw_proxy" else "protocol_event",
                    period=period,
                    unit="percent",
                    used=used,
                    remaining=100 - used if used is not None else None,
                    status="QUOTA_EXHAUSTED" if used == 100 else status,
                    quota_exhausted=used == 100,
                    state="EXACT" if used is not None else "UNKNOWN",
                    limit_source="provider_observed",
                    reset_utc=reset.isoformat() if used is not None else None,
                )
            )
    if not windows:
        raise ValueError("Provider outside requested scope")
    # There is no common fleet unit or synchronized reset.
    return dict(
        windows=windows,
        lane=lane,
        quota="UNKNOWN",
        remaining=None,
        pacing_owner="Pacer",
        model_calls=0,
        weekly_rollup=rollup(1 for _ in range(WEEK))
        if any(w["provider_id"] == "official" for w in windows)
        else rollup(()),
        as_of_utc=CUTOFF,
    )


def inspect_usage_fact(request_id):
    actual = {"match": "demo", "mismatch": "demo-small", "omitted": None}[request_id]
    mismatch = actual is not None and actual != "demo"
    task_header = "X-ShadowPacer-" + "task_class".title().replace("_", "-")
    headers = {
        "X-ShadowPacer-Role": "reviewer",
        "X-ShadowPacer-Priority": "interactive",
        task_header: "review",
        "X-ShadowPacer-Work-Unit": "paired",
    }
    return dict(
        requested_model="demo",
        upstream_model="demo",
        actual_model=actual,
        provenance="UNKNOWN" if actual is None else "EXACT",
        substitution_detected=mismatch,
        error="E_UPSTREAM_MODEL_SUBSTITUTION" if mismatch else None,
        effort="high",
        effort_observation="configured",
        work_unit_id=headers["X-ShadowPacer-Work-Unit"],
        role_id=headers["X-ShadowPacer-Role"],
        priority_tier=headers["X-ShadowPacer-Priority"],
        task_class=headers[task_header],
    )


def inspect_throttling(elapsed_seconds=0, retry_after=60):
    remaining = max(0, retry_after - elapsed_seconds)
    return dict(
        upstream_status=429,
        connection_id="primary",
        retry_after_ms=retry_after * 1000,
        circuit="OPEN" if remaining else "CLOSED",
        remaining_seconds=remaining,
        **{"Retry-After": retry_after},
    )


def audit_dlp_events(pack="api-v1", traffic_class="batch", event="clean"):
    policy = PACKS.get(pack)
    compliant = bool(
        policy
        and policy["owner_attestation"]
        and (not policy["interactive_only"] or traffic_class == "interactive")
    )
    return dict(
        policy_pack_ref=pack,
        policy_pack_status="PASS" if compliant else "DENY",
        allowed=compliant and event == "clean",
        on_error="fail_closed",
        events=[]
        if event == "clean"
        else [{"rule_id": event, "digest": canonical_json_sha256(event)}],
    )


def audit_coverage_gaps(window_hours=168):
    return dict(
        window_hours=window_hours,
        truncated_windows=0,
        false_zero_rows=0,
        partial_usage_rows=1,
        unknown_usage_rows=1,
        coverage_by_provider={"official": 1, "offline": 0},
    )


def ledger_doctor(window_hours=168):
    holds = [
        {
            "reservation_id": "hold-1",
            "state": "UNCERTAIN",
            "unit": "requests",
            "held": 1,
            "age_minutes": 14,
        }
    ]
    return dict(
        sqlite_integrity="PASS",
        journal_mode="wal",
        audit_chain="PASS",
        policy_packs="PASS",
        source="synthetic recovery replay",
        uncertain_holds_count=len(holds),
        holds=holds,
        auto_released=0,
        **audit_coverage_gaps(window_hours),
    )


def export_calibration_pack(as_of_utc=CUTOFF, window_days=7):
    cutoff = datetime.fromisoformat(as_of_utc).astimezone(UTC)
    end = datetime.fromisoformat(CUTOFF)
    if cutoff > end:
        raise ValueError("Cutoff exceeds recorded interval")
    start = cutoff - timedelta(days=window_days)
    rows = [(end - timedelta(hours=h), h != 2) for h in (72, 2, 1, -1)]
    closed = [known for completed, known in rows if start < completed <= cutoff]
    n = len(closed)
    return dict(
        as_of_utc=as_of_utc,
        window_days=window_days,
        completed=n,
        unknown_ratio=1 - sum(closed) / n if n else None,
        role_coverage=sum(closed) / n if n else None,
        weekly_cycles=int(start <= end - timedelta(days=7) and cutoff == end),
        required={"weekly_cycles": 3, "role_coverage": 0.8, "receipts": 20, "probe_days": 30},
        observed_receipts=0,
        probe_days=min(7, window_days),
        status="INSUFFICIENT_SAMPLE",
        calibration_status="uncalibrated_safe_default",
    )


# Both attempts belong to the same deliverable. Cached input is a subset of input.
TURNS = (("raw_proxy", 10000, 9800, 300), ("native_harness", 1000, 980, 50))


class Sandbox:
    def __init__(self):
        self.policy = POLICY.copy()
        self.units = {"paired": "review", "pending": "review", "partial": "review"}
        self.outcomes = {
            "paired": {"outcome_kind": "accepted", "accepted_units": 1},
            "partial": {"outcome_kind": "accepted", "accepted_units": 1},
        }
        self.revision = 0

    def explain_route(
        self,
        model=None,
        grade=None,
        elapsed_seconds=0,
        throttled=False,
        global_inflight=0,
        primary_inflight=0,
        reserve_inflight=0,
        retry_after=60,
        exhausted=False,
    ):
        if (model is None) == (grade is None):
            raise ValueError("Specify exactly one explicit model or grade")
        model = model or GRADES[grade]
        approved = CONNECTIONS.get(model, [])
        global_inflight = max(global_inflight, primary_inflight + reserve_inflight)
        cooldown = (
            inspect_throttling(elapsed_seconds, retry_after)["remaining_seconds"]
            if throttled
            else 0
        )
        candidates = []
        for connection in approved:
            if exhausted or global_inflight >= self.policy["global_max_inflight"]:
                break
            if connection == "primary" and (
                cooldown or primary_inflight >= self.policy["max_inflight"]
            ):
                continue
            if connection == "reserve" and reserve_inflight >= self.policy["max_inflight"]:
                continue
            candidates.append(connection)
        selected = candidates[0] if candidates else None
        return dict(
            model_calls=0,
            requested_model=model,
            upstream_model=model if selected else None,
            selected_connection_id=selected,
            candidates=candidates,
            zero_substitution=True,
            policy_pack_status="PASS" if selected else "DENY",
            fallback_from="primary" if selected == "reserve" and cooldown else None,
            cooldown_seconds=cooldown,
            limits=self.policy.copy(),
            limit_source="local_protective_guard",
            error=None
            if selected
            else ("E_QUOTA_EXHAUSTED" if approved else "E_NO_APPROVED_CONNECTION"),
            **{"Retry-After": None if selected else cooldown or 60},
        )

    def harness_pacing_advice(self, traffic_class):
        remaining = quota_forecast(provider_id="official")["windows"][0]["remaining"]
        reserve = self.policy["critical_reserve_pct"]
        pause = traffic_class == "batch" and remaining <= reserve
        return dict(
            remaining_pct=remaining,
            critical_reserve_pct=reserve,
            admitted=not pause,
            error="E_CRITICAL_RESERVE_PROTECTED" if pause else None,
            calibration_status="uncalibrated_safe_default",
            **{"Retry-After": 300 if pause else None},
        )

    def accepted_result_cost(self, resource, work_unit_id="pending", rate_card_stale=False):
        if work_unit_id not in self.units:
            raise ValueError("Unknown work unit")
        outcome = self.outcomes.get(work_unit_id, {})
        accepted = outcome.get("accepted_units", 0)
        # Only replay IDs with linked telemetry may contribute observed spend.
        rows = {"paired": TURNS, "pending": TURNS, "partial": TURNS[:1], "review": TURNS}.get(
            work_unit_id, ()
        )
        totals = {
            "tokens": sum(i + o for _, i, _, o in rows),
            "requests": len(rows),
            "api_usd": sum((i - c) * 10 + c + o * 20 for _, i, c, o in rows) / 1_000_000,
        }
        coverage = len(rows) / len(TURNS) if resource in totals else 0
        stale = resource == "api_usd" and rate_card_stale
        reason = (
            "incomplete_coverage"
            if coverage < 1
            else "no_acceptance"
            if not accepted
            else "stale_tariff"
            if stale
            else None
        )
        return dict(
            resource=resource,
            accepted_units=accepted,
            outcome_events=int(bool(outcome)),
            accepted_inferred_from_http_status=False,
            coverage=coverage,
            reason=reason,
            sources=[row[0] for row in rows],
            observed_subtotal=totals.get(resource) if rows else None,
            linked_attempts=len(rows),
            unlinked_attempts=len(TURNS) - len(rows),
            accepted_result_cost=None if reason else totals[resource] / accepted,
            rate_card_stale=stale,
            rate_card_fetched_at="2025-01-01" if stale else "2026-01-07",
            state="UNKNOWN" if reason else "EXACT",
        )

    def snapshot(self):
        return deepcopy({"policy": self.policy, "units": self.units, "outcomes": self.outcomes})


class Change:
    """One revision clock fences all changes, including restoration of a snapshot."""

    def __init__(self, state, operation):
        self.state = state
        self.operation = operation

    def current_revision(self, payload):
        return self.state.revision

    def snapshot(self, payload, caller):
        unit = payload.get("work_unit_id")
        if self.operation == "create_work_unit" and unit in self.state.units:
            raise ValueError("Unit already registered")
        if self.operation == "record_outcome":
            if unit not in self.state.units:
                raise ValueError("Register the unit first")
            if (payload["outcome_kind"] == "accepted") != (payload["accepted_units"] > 0):
                raise ValueError("Only accepted outcomes require positive accepted units")
        return self.state.snapshot()

    def apply(self, payload, caller, *, expected_revision):
        state = self.state
        if self.operation == "config":
            state.policy.update(payload["proposed_document"])
        elif self.operation == "create_work_unit":
            state.units[payload["work_unit_id"]] = payload["task_class"]
        else:
            state.outcomes[payload["work_unit_id"]] = dict(payload)
        state.revision += 1
        return dict(
            revision=state.revision,
            document_sha256=canonical_json_sha256(state.snapshot()),
            verified_readback=self.matches(payload),
            restart_required=self.operation == "config",
        )

    def matches(self, payload):
        if self.operation == "config":
            return payload["proposed_document"].items() <= self.state.policy.items()
        if self.operation == "create_work_unit":
            return self.state.units.get(payload["work_unit_id"]) == payload["task_class"]
        return self.state.outcomes.get(payload["work_unit_id"]) == payload

    def verify(self, payload, caller, result, snapshot):
        return [VerifyCheck("readback", "pass" if self.matches(payload) else "fail")]

    def rollback(self, payload, caller, snapshot):
        state = self.state
        for key, value in deepcopy(snapshot).items():
            setattr(state, key, value)
        state.revision += 1
        return dict(
            revision=state.revision,
            restored=state.snapshot() == snapshot,
            document_sha256=canonical_json_sha256(state.snapshot()),
        )
