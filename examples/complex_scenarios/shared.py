"""Common registrations for the isolated benchmark products."""

from sobol_agentx import (
    AgentXApp,
    Capability,
    InMemoryFeedbackSink,
    Scenario,
    ScenarioExample,
    ScenarioGuidance,
)

TEXT = {"type": "string", "minLength": 1}
GAP = "State unsupported requests explicitly. Only for a real gap, optionally report missing_capability with a brief summary. Never include user data."


def product(name, summary, *, value, verification, policies):
    return AgentXApp(
        name=name.replace("_", "-"),
        version="1",
        summary=summary,
        value=value,
        verification=verification,
        policies=policies,
        feedback_permission="local:feedback",
        default_caller={"permissions": ["local:feedback"]},
        feedback_sink=InMemoryFeedbackSink(),
    )


def tool(app, handler, **properties):
    app.register_capability(
        Capability(
            handler.__name__,
            handler.__doc__,
            handler,
            public_read_only=True,
            input_schema=schema(properties),
        )
    )


def schema(properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def story(app, title, human_value, steps, criteria, sample, args, checks):
    app.register_scenario(
        Scenario(
            app.name,
            title,
            human_value,
            kind="user_goal",
            expected_outcome=human_value,
            capability_refs=[cap.name for cap in app.capabilities.all()],
            guidance=ScenarioGuidance(steps, GAP),
            acceptance_criteria=criteria,
            examples=[
                ScenarioExample(
                    "Inspect initial evidence",
                    {"tool": sample, "arguments": args, "checks": checks},
                    "Read the sandbox snapshot.",
                )
            ],
        )
    )
