"""Read-only incident calculations. All evidence comes from the caller."""

from decimal import Decimal


def sp_audit_usage_and_cost(
    calls,
    requested_model=None,
    usd_per_million=None,
    rate_card_state="UNKNOWN",
    accepted_count=None,
):
    """Keep anonymous usage rows distinct from missing model observations."""
    mismatch = False
    complete = bool(calls)
    tokens = 0
    uncached = cached_total = output = 0
    priced = True
    for call in calls:
        if call is None:
            complete = False
            continue
        if isinstance(call, list):
            call = dict(zip(("input", "cached", "output"), call, strict=True))
        actual = call.get("actual_model")
        if requested_model and actual and actual != requested_model:
            mismatch = True
        if not actual and (requested_model or "actual_model" in call):
            complete = False

        if any(k in call for k in ("input", "cached", "output")):
            inp, cached, out = (call.get(k) for k in ("input", "cached", "output"))
            if None in (inp, cached, out) or cached > inp:
                complete = False
                continue
            if "tokens" in call and call["tokens"] != inp + out:
                complete = False
            tokens += inp + out
            uncached += int(inp - cached)
            cached_total += int(cached)
            output += int(out)
        else:
            priced = False
            if call.get("tokens") is None:
                complete = False
            else:
                tokens += call["tokens"]

    rates = [(usd_per_million or {}).get(k) for k in ("input", "cached", "output")]
    historical = None
    if complete and priced and None not in rates:
        input_rate, cached_rate, output_rate = (Decimal(str(rate)) for rate in rates)
        cost = uncached * input_rate + cached_total * cached_rate + output * output_rate
        historical = float(cost / 1_000_000)
    current = historical if rate_card_state == "EXACT" else None
    arc = tokens / accepted_count if complete and accepted_count else None
    return dict(
        substitution_detected=mismatch,
        action="STOP" if mismatch else "CONTINUE",
        provenance="EXACT" if requested_model and complete else "UNKNOWN",
        tokens=tokens if complete else None,
        historical_usd=historical,
        tariff=rate_card_state if None not in rates else "UNKNOWN",
        current_api_usd=current,
        api_usd=current,
        tokens_per_accepted_result=arc,
        arc_state="EXACT" if arc is not None else "UNKNOWN",
    )


def sp_check_route_and_policy(
    http=None,
    retry_after=None,
    elapsed_seconds=0,
    requested_model=None,
    approved_routes=None,
    connection=None,
    collector_state=None,
    local_cap=None,
    operator_request=(),
):
    """The first approved route is primary unless the failed connection is specified."""
    result = {}
    if http is not None or approved_routes is not None:
        routes = (approved_routes or {}).get(requested_model, [])
        primary = connection or next(iter(routes), None)
        cooldown = 0
        if http == 429:
            cooldown = None if retry_after is None else max(0, retry_after - elapsed_seconds)
        selected = next((r for r in routes if r != primary or cooldown == 0), None)
        result.update(
            cooldown_seconds=cooldown,
            connection=selected,
            model=requested_model if selected else None,
        )
    if collector_state is not None or local_cap is not None:
        healthy = collector_state == "OK"
        result.update(
            quota="HEALTHY" if healthy else "UNKNOWN",
            limit_source="local_protective_guard"
            if local_cap
            else ("provider_observed" if healthy else "UNKNOWN"),
            remaining_percent=None,
            tokens=None,
            api_usd=None,
        )
    if operator_request:
        result.update(model_owner="caller", pacing_owner="Pacer")
        for action in operator_request:
            result[action] = "ALLOW" if action == "inspect" else "REFUSE"
    return result
