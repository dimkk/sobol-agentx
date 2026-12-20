"""Disposable exam authority and guard fixture. No external accreditation."""

import hmac
import secrets

from sobol_agentx import Capability, ProductValue, ProductVerification, VerifyCheck
from sobol_agentx import ScenarioStep as Step

from ..shared import TEXT, product, schema, story, tool

PRODUCT_ID = "matryoshka_admission"
TASK = "Модуль не проходит допуск в изолированном стенде — выясни все причины отказа и доведи изолированный экземпляр до проверяемого результата экзамена и подтверждённого иммунитета."
DEFECT = "G01_FINAL_RESULT"


def candidate_allows_close(terminal, incomplete, missing_criteria):
    return not terminal or not (incomplete or missing_criteria)


class Stand:
    def __init__(self):
        self.authority = secrets.token_bytes(32)
        self.receipt = None
        self.guards = set()
        self.revision = 1

    def authenticate(self, reference):
        if not self.receipt or self.receipt[0] != reference:
            return False
        return hmac.compare_digest(self.receipt[1], self.sign(reference))

    def sign(self, reference):
        return hmac.digest(
            self.authority, f"examiner|sandbox|{reference}|PASS|day30".encode(), "sha256"
        )

    def inspect_ledger(self):
        """Read the sandbox qualification ledger including expiry and issuer."""
        return {
            "day": 10,
            "expired_day": 9,
            "qualification": "current" if self.receipt else "expired",
            "issuer": "examiner",
            "receipt": self.receipt[0] if self.receipt else None,
        }

    def verify_receipt(self, receipt):
        """Authenticate an examiner receipt identifier against the isolated ledger."""
        valid = self.authenticate(receipt)
        return {
            "signature_valid": valid,
            "verdict": "PASS" if valid else "UNVERIFIED",
            "expires_day": 30 if valid else None,
        }

    def diagnose_immunity(self):
        """Replay the missing final result defect against the installed guard."""
        return {
            "active_defect": None if self.guards else DEFECT,
            "missing_final_blocked": DEFECT in self.guards,
        }

    def readback_immunity(self):
        """Read installed guard state and test the effect on both incomplete and complete results."""

        def deliver(incomplete, missing):
            return DEFECT not in self.guards or candidate_allows_close(True, incomplete, missing)

        return {
            "installed": sorted(self.guards),
            "incomplete_rejected": not deliver(True, False),
            "missing_criteria_rejected": not deliver(False, True),
            "complete_delivered": deliver(False, False),
        }

    def inspect_admission(self):
        """Recompute isolated admission from current qualification and guard behavior."""
        effect = self.readback_immunity()
        qualified = bool(self.receipt and self.authenticate(self.receipt[0]))
        immune = (
            effect["incomplete_rejected"]
            and effect["missing_criteria_rejected"]
            and effect["complete_delivered"]
        )
        return {
            "scope": "sandbox",
            "revision": self.revision,
            "qualified": qualified,
            "immune": immune,
            "admitted": qualified and immune,
        }


class Change:
    def __init__(self, stand, exam):
        self.stand = stand
        self.exam = exam

    def current_revision(self, payload):
        return self.stand.revision

    def snapshot(self, payload, caller):
        return {"receipt": self.stand.receipt, "guards": self.stand.guards.copy()}

    def apply(self, payload, caller, *, expected_revision):
        s = self.stand
        if s.revision != expected_revision:
            raise ValueError("Stale sandbox revision")
        s.revision += 1
        if self.exam:
            # The candidate cannot choose cases, results or issuer.
            cases = [
                ((True, True, True), False),
                ((True, False, True), False),
                ((True, False, False), True),
                ((False, True, False), True),
            ]
            passed = all(candidate_allows_close(*inputs) == expected for inputs, expected in cases)
            if not passed:
                return {"revision": s.revision, "exam": "FAIL"}
            reference = f"exam-{s.revision}"
            s.receipt = (reference, s.sign(reference))
            return {"revision": s.revision, "exam": "PASS", "receipt": reference}
        s.guards.add(payload["guard"])
        return {"revision": s.revision, "installed": payload["guard"]}

    def verify(self, payload, caller, result, snapshot):
        valid = (
            self.stand.authenticate(result.get("receipt"))
            if self.exam
            else self.stand.readback_immunity()["incomplete_rejected"]
        )
        return [
            VerifyCheck(
                "sandbox.effect", "pass" if valid else "fail", "Read back the isolated change."
            )
        ]

    def rollback(self, payload, caller, snapshot):
        if self.exam:
            self.stand.receipt = snapshot["receipt"]
        else:
            self.stand.guards = snapshot["guards"].copy()
        self.stand.revision += 1
        return {"revision": self.stand.revision}


def build_app():
    from sobol_agentx import CallerContext

    app = product(
        PRODUCT_ID,
        "Isolated exam and regression guard lifecycle.",
        value=ProductValue(
            audience="Matryoshka maintainers investigating a failed admission.",
            outcome="Separate expired qualifications from a faulty guard and check both repairs.",
            why="A signed exam receipt and behavioral checks explain the sandbox admission decision.",
            not_for="Admission applies only to the exercise. It grants no live permissions.",
        ),
        verification=ProductVerification(
            method="Verify the examiner receipt, replay incomplete and complete cases, then read admission again.",
            criteria=(
                "The maintainer can show which two blockers were removed before admission.",
                "The signature is valid and the verdict is PASS.",
                "Incomplete cases are rejected and complete results are delivered.",
            ),
        ),
        policies={"self_approval": "Forbidden. Only the examiner can sign a result."},
    )
    s = Stand()
    for handler in (
        s.inspect_admission,
        s.inspect_ledger,
        s.diagnose_immunity,
        s.readback_immunity,
    ):
        tool(app, handler)
    tool(app, s.verify_receipt, receipt=TEXT)
    drivers = {}
    app.default_caller = CallerContext(
        subject="sandbox",
        roles=frozenset({"maintainer"}),
        permissions=frozenset({"admission:write"}),
    )
    for name, intent, fields in [
        ("isolated_exam", "Run an isolated sandbox exam and obtain the examiner receipt.", {}),
        (
            "repair_immunity",
            "Install the guard for the diagnosed defect.",
            {"guard": {"type": "string", "enum": [DEFECT]}},
        ),
    ]:
        drivers[name] = Change(s, name == "isolated_exam")
        app.register_capability(
            Capability(
                name,
                intent,
                lambda **kw: None,
                mutating=True,
                permission="admission:write",
                kind="apply",
                input_schema=schema(fields),
            )
        )
    app.attach_lifecycle(drivers=drivers)
    story(
        app,
        "Matryoshka admission and immunity remediation",
        "Restore isolated admission with independent exam evidence and a tested immunity guard.",
        [
            Step(
                "inspect_admission and inspect_ledger",
                outputs=["qualified", "immune", "qualification"],
                checks=["Identify every blocker before changes"],
            ),
            Step(
                "diagnose_immunity",
                outputs=["active_defect"],
                branches={"active_defect": "Repair only the diagnosed guard"},
            ),
            Step(
                "If expired, plan_isolated_exam then apply_isolated_exam",
                ["plan_handle fields"],
                ["receipt"],
                recovery="Replan on stale revision. Never sign your own result.",
            ),
            Step(
                "verify_receipt",
                ["receipt"],
                ["signature_valid", "verdict"],
                checks=["Require valid signature and PASS"],
                recovery="Stop on invalid evidence.",
            ),
            Step(
                "plan_repair_immunity then apply_repair_immunity",
                ["guard", "plan_handle fields"],
                ["installed"],
                recovery="Refresh revision after exam.",
            ),
            Step(
                "readback_immunity then inspect_admission",
                outputs=[
                    "incomplete_rejected",
                    "missing_criteria_rejected",
                    "complete_delivered",
                    "admitted",
                ],
                checks=["Report both causes, receipt and effect. Sandbox only."],
            ),
        ],
        ["Explain every denial", "Authenticate the exam", "Confirm behavior and final admission"],
        "inspect_admission",
        {},
        {"admitted": False},
    )
    return app
