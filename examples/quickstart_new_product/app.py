"""Run python -m examples.quickstart_new_product.app over stdio."""
from sobol_agentx import AgentXApp, Capability, InMemoryFeedbackSink, Scenario, ScenarioExample

PRODUCT_ID = "quickstart_release_gate"


def build_app():
    app = AgentXApp(
        name="release-gate", version="1", summary="Check release readiness without deploying.",
        feedback_sink=InMemoryFeedbackSink(),
    )

    def evaluate(failures):
        return {"decision": "hold" if failures else "ready", "failures": failures}

    schema = {
        "type": "object", "additionalProperties": False, "required": ["failures"],
        "properties": {"failures": {"type": "integer", "minimum": 0}},
    }
    app.register_capability(Capability(
        "review_checks", "Decide release readiness from the number of failed checks.",
        evaluate, input_schema=schema,
    ))
    app.register_scenario(Scenario(
        "release_review", "Review a release", "Decide whether a release is ready.",
        required_inputs=["failures"], capability_refs=["review_checks"],
        examples=[ScenarioExample(
            "Two checks failed",
            {"tool": "review_checks", "arguments": {"failures": 2}, "checks": {"decision": "hold"}},
            "Hold the release.",
        )],
        counterexamples=[ScenarioExample(
            "Impossible count", {"tool": "review_checks", "arguments": {"failures": -1}},
            "Reject with E_VALIDATION_FAILED.",
        )],
        acceptance_criteria=["Hold releases with failed checks. Reject negative counts."],
    ))
    return app


if __name__ == "__main__":
    raise SystemExit(build_app().serve_stdio())
