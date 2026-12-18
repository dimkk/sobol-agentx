"""An isolated role and admission rehearsal. No live seats or certificates."""

from sobol_agentx import (
    AgentXApp,
    AuthPolicy,
    InMemoryFeedbackSink,
    ProductValue,
    ProductVerification,
    VerifyCheck,
)

from ._shared import boundary, expose

try:
    from matryoshka.evidence_gate import derive_status
    from matryoshka.immunity import replay_mechanism
except ModuleNotFoundError as exc:
    if exc.name != "matryoshka":
        raise
    derive_status = replay_mechanism = None


class Stand:
    def __init__(self):
        self.state = {"role": "observer", "revision": 1}

    def current_revision(self, payload):
        return self.state["revision"]

    def snapshot(self, payload, caller):
        return self.state.copy()

    def apply(self, payload, caller, *, expected_revision):
        if self.current_revision(payload) != expected_revision:
            raise ValueError("Stale rehearsal")
        self.state = {"role": payload["role"], "revision": expected_revision + 1}
        return self.state.copy()

    def verify(self, payload, caller, result, snapshot):
        matched = (
            self.state == result == {"role": payload["role"], "revision": snapshot["revision"] + 1}
        )
        return [
            VerifyCheck(
                "role.readback", "pass" if matched else "fail", "Read the isolated role back."
            )
        ]

    def rollback(self, payload, caller, snapshot):
        self.state = dict(snapshot)
        return {"restored": self.state.copy()}


def build_app():
    stand = Stand()
    backend = "installed package" if derive_status else "isolated fixture"
    app = AgentXApp(
        name="matryoshka",
        version="1",
        summary="Role rehearsal and immunity diagnostics.",
        value=ProductValue(
            audience="Teams building, qualifying and managing AI agents.",
            outcome="Decide whether an agent can take a role and identify the evidence still missing.",
            why="Blind exams and regression checks help catch repeat failures before an agent gains authority.",
            not_for="This rehearsal cannot certify an agent, issue a live seat or run a production exam.",
        ),
        verification=ProductVerification(
            method="Inspect the qualification ledger and read the role back before and after a rehearsed change.",
            criteria=(
                "The reviewer can explain the admission decision and identify the missing proof.",
                "Missing independent evidence blocks admission.",
                "The role changes once and rollback restores the original role.",
            ),
        ),
        policies={"self_approval": "Forbidden. A candidate cannot approve itself.", "admission": "Requires independent qualification and owner approval."},
        auth_policy=AuthPolicy(role_permissions={"operator": {"stand:write"}}),
        default_caller={"subject": "sandbox", "roles": ["operator"]},
        feedback_sink=InMemoryFeedbackSink(),
    )

    def diagnose(mechanism):
        # The sandbox deliberately has no independently validated ledger.
        evidence = {"passed": False, "rows_checked": 0, "gaps": ["missing_ledger"]}
        status = (
            derive_status(evidence)
            if derive_status
            else {"status": "BLOCKED", "passed": False, "gaps": evidence["gaps"]}
        )
        result = replay_mechanism(mechanism) if replay_mechanism else {}
        return {
            "backend": backend,
            "mechanism": mechanism,
            "role": stand.state["role"],
            "qualified": result.get("qualified"),
            "diagnostic": result.get("run_status", "NOT_RUN"),
            "admitted": False,
            **status,
        }

    expose(
        app,
        "inspect_evidence",
        "Check immunity and admission",
        "Check whether an advisor can be admitted without an evidence ledger.",
        diagnose,
        {"mechanism": {"enum": ["G01_FINAL_RESULT"]}},
        {"mechanism": "G01_FINAL_RESULT"},
        {"status": "BLOCKED", "admitted": False},
    )
    expose(
        app,
        "assign_role",
        "Rehearse a role change",
        "Assign an isolated role, check the effect and restore the original state.",
        lambda **kw: None,
        {"role": {"enum": ["advisor", "observer"]}},
        {"role": "advisor"},
        {"role": "advisor"},
        driver=stand,
        permission="stand:write",
    )
    expose(
        app,
        "request_admission",
        "Request live admission",
        "Require independent qualification and owner approval.",
        lambda candidate: {"admitted": False},
        {"candidate": {"type": "string"}},
        {"candidate": "advisor"},
        {"admitted": False},
        permission="owner:admit",
    )
    boundary(app, "self_approval", "Self approval", "A candidate cannot approve itself.")
    return app
