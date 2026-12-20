"""Run python -m examples.quickstart_new_product.app over stdio.

Value names the developer outcome. Scenarios give the model examples to try.
Capabilities expose schemas, Constraints bound the decision, Verification
describes the human check and Feedback accepts reports in memory.
"""

from sobol_agentx import (
    AgentXApp,
    Capability,
    InMemoryFeedbackSink,
    ProductValue,
    ProductVerification,
    Scenario,
    ScenarioExample,
)

PRODUCT_ID = "quickstart_release_gate"


def build_app():
    app = AgentXApp(
        name="release-gate",
        version="1",
        summary="Release readiness from a failed-check count.",
        value=ProductValue(
            audience="Developers connecting their first MCP product to AgentX.",
            outcome="Expose a ready or hold decision through all six parts of the contract without editing Explorer.",
            why="A small release gate makes the decision rule and its failure cases easy to test.",
            not_for="This example neither runs the checks nor deploys a release.",
        ),
        verification=ProductVerification(
            method="Submit zero, positive and negative failure counts and compare the decisions.",
            criteria=(
                "A developer can find and test the gate without changing Explorer.",
                "Zero returns ready and positive counts return hold.",
                "Negative counts fail validation.",
            ),
        ),
        policies={"deployment": "Decision only. The caller supplies the count."},
        feedback_permission="local:feedback",
        default_caller={"permissions": ["local:feedback"]},
        feedback_sink=InMemoryFeedbackSink(),
    )

    def evaluate(failures):
        return {"decision": "hold" if failures else "ready", "failures": failures}

    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["failures"],
        "properties": {"failures": {"type": "integer", "minimum": 0}},
    }
    app.register_capability(
        Capability(
            "review_checks",
            "Decide release readiness from the number of failed checks.",
            evaluate,
            public_read_only=True,
            input_schema=schema,
            output_schema={
                "type": "object",
                "additionalProperties": False,
                "required": ["decision", "failures"],
                "properties": {
                    "decision": {"enum": ["ready", "hold"]},
                    "failures": {"type": "integer"},
                },
            },
        )
    )
    app.register_scenario(
        Scenario(
            "release_review",
            "Review a release",
            "Decide whether a release is ready.",
            kind="user_goal",
            expected_outcome="The reviewer sees whether failed checks block the release.",
            required_inputs=["failures"],
            capability_refs=["review_checks"],
            examples=[
                ScenarioExample(
                    "Two checks failed",
                    {
                        "tool": "review_checks",
                        "arguments": {"failures": 2},
                        "checks": {"decision": "hold"},
                    },
                    "Hold the release.",
                ),
                ScenarioExample(
                    "All checks passed",
                    {
                        "tool": "review_checks",
                        "arguments": {"failures": 0},
                        "checks": {"decision": "ready"},
                    },
                    "The release is ready.",
                ),
            ],
            counterexamples=[
                ScenarioExample(
                    "Impossible count",
                    {"tool": "review_checks", "arguments": {"failures": -1}},
                    "Reject with E_VALIDATION_FAILED.",
                )
            ],
            acceptance_criteria=["Hold releases with failed checks. Reject negative counts."],
        )
    )
    return app


if __name__ == "__main__":
    raise SystemExit(build_app().serve_stdio())
