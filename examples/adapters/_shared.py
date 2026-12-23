"""Map sandbox operations to discoverable scenarios."""

from sobol_agentx import Capability, Scenario, ScenarioExample


def expose(
    app, name, title, value, handler, fields, sample, checks, *, driver=None, permission=None, story=True
):
    cap = Capability(
        name,
        value,
        handler,
        permission=permission,
        public_read_only=(driver is None and permission is None),
        mutating=driver is not None,
        kind="apply" if driver else "query",
        input_schema={
            "type": "object",
            "properties": fields,
            "required": list(fields),
            "additionalProperties": False,
        },
    )
    app.register_capability(cap)
    if driver:
        app.attach_lifecycle(drivers={name: driver})
    if not story:
        return
    tool = "plan_" + name if driver else name
    expected = ", ".join(f"{key} = {val}" for key, val in checks.items())
    app.register_scenario(
        Scenario(
            name + "_story",
            title,
            value,
            kind="user_goal",
            expected_outcome=expected,
            capability_refs=[name],
            required_inputs=list(fields),
            required_permissions=[permission] if permission else [],
            examples=[
                ScenarioExample(
                    title, {"tool": tool, "arguments": sample, "checks": checks}, expected
                )
            ],
            counterexamples=[
                ScenarioExample(
                    "Unexpected input",
                    {"tool": tool, "arguments": {**sample, "extra": True}},
                    "Reject with E_VALIDATION_FAILED.",
                )
            ],
            acceptance_criteria=[expected],
        )
    )


def boundary(app, name, title, reason):
    app.register_scenario(
        Scenario(
            name,
            title,
            reason,
            kind="technical_operation",
            explicit_status="unsupported",
            status_reason=reason,
            examples=[ScenarioExample("Inspect boundary", {}, reason)],
            acceptance_criteria=["No action taken."],
        )
    )
