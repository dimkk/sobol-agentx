"""Runnable MCP stdio server for the editorial catalog assistant demo."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from sobol_agentx import (
    AgentXApp,
    AgentXError,
    AuthPolicy,
    CallerContext,
    Capability,
    InMemoryFeedbackSink,
    JsonlFileFeedbackSink,
    ProductValue,
    ProductVerification,
    Scenario,
    ScenarioExample,
    VerifyCheck,
    make_problem,
)

from .domain import ROLE_PERMISSIONS, STATUSES, EditorialStore

APP_NAME = "editorial-assistant"
APP_VERSION = "0.1.0"
FEEDBACK_PATH_ENV = "AGENTX_FEEDBACK_PATH"

CATALOG_SEARCH_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "query": {"type": "string", "minLength": 1, "maxLength": 120},
        "status": {"type": "string", "enum": list(STATUSES)},
        "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
    },
}

DRAFT_PUBLISH_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["article_id", "title", "summary", "status"],
    "properties": {
        "article_id": {"type": "string", "pattern": "^article_[a-z0-9_]{1,47}$"},
        "title": {"type": "string", "minLength": 1, "maxLength": 120},
        "summary": {"type": "string", "minLength": 1, "maxLength": 400},
        "status": {"type": "string", "enum": list(STATUSES)},
    },
}

BULK_ARCHIVE_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["from_status", "to_status"],
    "properties": {
        "from_status": {"type": "string", "enum": list(STATUSES)},
        "to_status": {"type": "string", "enum": list(STATUSES)},
    },
}


def _forbidden_direct(**kwargs: Any) -> Any:
    del kwargs
    raise RuntimeError("Mutating capabilities must execute through the mutation lifecycle.")


class DraftPublishDriver:
    """Plan/apply hooks for guarded article updates."""

    def __init__(self, store: EditorialStore) -> None:
        self.store = store

    @staticmethod
    def _payload(payload: Mapping[str, Any]) -> dict[str, str]:
        return {
            "article_id": str(payload["article_id"]),
            "title": str(payload["title"]),
            "summary": str(payload["summary"]),
            "status": str(payload["status"]),
        }

    def current_revision(self, payload: Mapping[str, Any]) -> int:
        data = self._payload(payload)
        try:
            return self.store.current_revision(data["article_id"])
        except ValueError as exc:
            raise AgentXError(
                make_problem(
                    code="E_RESOURCE_NOT_FOUND",
                    title="Article not found",
                    status=404,
                    detail="The target article does not exist in the catalog.",
                    retryable=False,
                    recovery_hints=["Call catalog_search to list existing article ids."],
                )
            ) from exc

    def snapshot(self, payload: Mapping[str, Any], caller: CallerContext) -> dict[str, Any]:
        del caller
        data = self._payload(payload)
        return self.store.snapshot(data["article_id"])

    def apply(
        self,
        payload: Mapping[str, Any],
        caller: CallerContext,
        *,
        expected_revision: int,
    ) -> dict[str, Any]:
        del caller
        data = self._payload(payload)
        try:
            return self.store.update_article(
                data["article_id"],
                title=data["title"],
                summary=data["summary"],
                status=data["status"],
                expected_revision=expected_revision,
            )
        except ValueError as exc:
            raise AgentXError(
                make_problem(
                    code="E_REVISION_CONFLICT",
                    title="Revision conflict",
                    status=409,
                    detail="Article state changed after the plan was created.",
                    retryable=False,
                    recovery_hints=["Re-run plan_draft_publish_update to refresh expected_revision."],
                )
            ) from exc

    def verify(
        self,
        payload: Mapping[str, Any],
        caller: CallerContext,
        result: Any,
        snapshot: Mapping[str, Any],
    ) -> list[VerifyCheck]:
        del caller
        data = self._payload(payload)
        original_raw = snapshot.get("article") if isinstance(snapshot, Mapping) else None
        original = original_raw if isinstance(original_raw, Mapping) else {}
        if not isinstance(result, Mapping):
            return [
                VerifyCheck(
                    id="publish.result_present",
                    status="fail",
                    detail="Apply did not return the updated article.",
                )
            ]
        original_revision = int(original.get("revision", 0))
        return [
            VerifyCheck(
                id="publish.article_exists",
                status="pass" if result.get("id") == data["article_id"] else "fail",
                detail="Updated article id matches the planned target.",
            ),
            VerifyCheck(
                id="publish.revision_incremented",
                status=(
                    "pass"
                    if result.get("revision") == original_revision + 1
                    else "fail"
                ),
                detail="Revision increased by exactly one.",
            ),
            VerifyCheck(
                id="publish.fields_match",
                status=(
                    "pass"
                    if result.get("title") == data["title"]
                    and result.get("summary") == data["summary"]
                    and result.get("status") == data["status"]
                    else "fail"
                ),
                detail="Title, summary and status match the planned document.",
            ),
        ]

    def rollback(
        self,
        payload: Mapping[str, Any],
        caller: CallerContext,
        snapshot: Mapping[str, Any],
    ) -> dict[str, Any]:
        del payload, caller
        return self.store.restore(dict(snapshot))


class BulkArchiveDriver:
    """Plan/apply hooks for admin-only bulk status transitions."""

    def __init__(self, store: EditorialStore) -> None:
        self.store = store

    @staticmethod
    def _validate(payload: Mapping[str, Any]) -> dict[str, str]:
        from_status = str(payload.get("from_status", ""))
        to_status = str(payload.get("to_status", ""))
        if from_status not in STATUSES or to_status not in STATUSES:
            raise AgentXError(
                make_problem(
                    code="E_DOMAIN_REJECTED",
                    title="Unsupported status transition",
                    status=422,
                    detail="from_status and to_status must be draft, published or archived.",
                    retryable=False,
                    recovery_hints=["Use draft, published or archived for both status fields."],
                )
            )
        if from_status == to_status:
            raise AgentXError(
                make_problem(
                    code="E_DOMAIN_REJECTED",
                    title="Unsupported status transition",
                    status=422,
                    detail="from_status and to_status must differ.",
                    retryable=False,
                    recovery_hints=["Choose a different to_status value."],
                )
            )
        return {"from_status": from_status, "to_status": to_status}

    def current_revision(self, payload: Mapping[str, Any]) -> int:
        self._validate(payload)
        return self.store.bulk_revision()

    def snapshot(self, payload: Mapping[str, Any], caller: CallerContext) -> dict[str, Any]:
        del caller
        self._validate(payload)
        return self.store.bulk_snapshot()

    def apply(
        self,
        payload: Mapping[str, Any],
        caller: CallerContext,
        *,
        expected_revision: int,
    ) -> dict[str, Any]:
        del caller
        data = self._validate(payload)
        try:
            return self.store.archive_bulk(
                data["from_status"],
                data["to_status"],
                expected_revision=expected_revision,
            )
        except ValueError as exc:
            raise AgentXError(
                make_problem(
                    code="E_REVISION_CONFLICT",
                    title="Revision conflict",
                    status=409,
                    detail="Catalog revision changed after the plan was created.",
                    retryable=False,
                    recovery_hints=["Re-run plan_bulk_archive_delete to refresh expected_revision."],
                )
            ) from exc

    def verify(
        self,
        payload: Mapping[str, Any],
        caller: CallerContext,
        result: Any,
        snapshot: Mapping[str, Any],
    ) -> list[VerifyCheck]:
        del caller, result, snapshot
        data = self._validate(payload)
        articles = self.store.all_articles()
        remaining = sum(1 for item in articles if item["status"] == data["from_status"])
        arrived = sum(1 for item in articles if item["status"] == data["to_status"])
        return [
            VerifyCheck(
                id="bulk.source_status_cleared",
                status="pass" if remaining == 0 else "fail",
                detail=f"Remaining {data['from_status']} articles: {remaining}.",
            ),
            VerifyCheck(
                id="bulk.destination_present",
                status="pass" if arrived >= 1 else "fail",
                detail=f"{data['to_status']} articles present: {arrived}.",
            ),
        ]

    def rollback(
        self,
        payload: Mapping[str, Any],
        caller: CallerContext,
        snapshot: Mapping[str, Any],
    ) -> dict[str, Any]:
        del payload, caller
        return self.store.bulk_restore(dict(snapshot))


def build_app(feedback_path: str | os.PathLike[str] | None = None, *, sandbox: bool = False) -> AgentXApp:
    """Build a fully wired editorial assistant app."""
    path = Path(
        feedback_path
        if feedback_path is not None
        else os.environ.get(FEEDBACK_PATH_ENV, "./feedback.jsonl")
    )
    store = EditorialStore()
    policy = AuthPolicy(
        role_permissions={
            role: frozenset(perms) | {"local:feedback"} for role, perms in ROLE_PERMISSIONS.items()
        }
    )
    app = AgentXApp(
        name=APP_NAME,
        version=APP_VERSION,
        summary="Role-based catalog search and revision control.",
        value=ProductValue(
            audience="Editors and reviewers maintaining an article catalog.",
            outcome="Review a draft, check the published revision and undo an incorrect update.",
            why="Revision checks prevent an edit from silently overwriting another change.",
            not_for="No publication to external channels or permission escalation.",
        ),
        verification=ProductVerification(
            method="Compare the plan with the saved revision, repeat apply and inspect the rollback.",
            criteria=(
                "The editor confirms the intended text and can recover the prior version.",
                "Repeating apply produces one update.",
                "A reader cannot publish.",
                "Rollback restores the previous content.",
            ),
        ),
        policies={"updates": "An authorized editor must use the planned revision."},
        feedback_permission="local:feedback",
        feedback_sink=InMemoryFeedbackSink() if sandbox else JsonlFileFeedbackSink(path),
        default_caller=CallerContext(subject="default-reader", roles=frozenset({"reader"})),
        auth_policy=policy,
        instructions_budget=2048,
    )

    def _search(
        query: str | None = None,
        status: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        return store.search(query=query, status=status, limit=limit)

    app.register_capability(
        Capability(
            name="catalog_search",
            intent="Search catalog articles by keyword and status with explicit coverage.",
            handler=_search,
            kind="query",
            mutating=False,
            idempotency="idempotent",
            risk_class="low",
            permission="catalog:read",
            input_schema=CATALOG_SEARCH_SCHEMA,
            description="Search catalog articles by keyword and status.",
        )
    )
    app.register_capability(
        Capability(
            name="draft_publish_update",
            intent="Update an article title, summary and publication status via lifecycle.",
            handler=_forbidden_direct,
            kind="apply",
            mutating=True,
            idempotency="idempotent",
            risk_class="medium",
            side_effects=["local_write"],
            permission="catalog:write",
            input_schema=DRAFT_PUBLISH_SCHEMA,
            description=(
                "Mutating capability that must be executed through plan_draft_publish_update, "
                "apply_draft_publish_update, verify_draft_publish_update and "
                "rollback_draft_publish_update."
            ),
        )
    )
    app.register_capability(
        Capability(
            name="bulk_archive_delete",
            intent="Archive catalog articles by status in a destructive admin-only bulk action.",
            handler=_forbidden_direct,
            kind="apply",
            mutating=True,
            idempotency="idempotent",
            risk_class="high",
            side_effects=["destructive"],
            requires_confirmation=True,
            permission="catalog:admin",
            input_schema=BULK_ARCHIVE_SCHEMA,
            description=(
                "Destructive admin-only bulk status transition exposed only through the "
                "plan/apply/verify/rollback lifecycle tools."
            ),
        )
    )
    app.attach_lifecycle(
        drivers={
            "draft_publish_update": DraftPublishDriver(store),
            "bulk_archive_delete": BulkArchiveDriver(store),
        }
    )

    app.scenarios.register(
        Scenario(
            id="catalog_search",
            title="Search catalog articles",
            human_value=(
                "Find catalog articles by keyword and status with explicit coverage and revisions."
            ),
            kind="user_goal",
            expected_outcome=(
                "Returns matching articles with coverage='covered' and globalRevision."
            ),
            preconditions=["Caller has catalog:read (granted by reader, editor and admin)."],
            required_inputs=["query (optional)", "status (optional)", "limit (optional)"],
            capability_refs=["catalog_search"],
            examples=[
                ScenarioExample(
                    title="Search published guides",
                    input={
                        "tool": "catalog_search",
                        "checks":{"coverage":"covered","globalRevision":"$present"},
                        "arguments": {"query": "guide", "status": "published"},
                    },
                    expected_outcome=(
                        "Returns matching articles with coverage='covered' and globalRevision."
                    ),
                )
            ],
            counterexamples=[
                ScenarioExample(
                    title="Unknown argument is rejected",
                    input={
                        "tool": "catalog_search",
                        "arguments": {"query": "guide", "unexpected": True},
                    },
                    expected_outcome=(
                        "isError=true RFC 9457 E_VALIDATION_FAILED with recovery_hints."
                    ),
                )
            ],
            acceptance_criteria=[
                "Result includes coverage and explicit article revisions.",
                "Every caller role can read the catalog.",
            ],
            tags=["catalog", "read", "read-only"],
        )
    )
    app.scenarios.register(
        Scenario(
            id="draft_publish_update",
            title="Update and publish a catalog article",
            human_value=(
                "Update an article title, summary and status through a guarded "
                "plan/apply/verify/rollback lifecycle with idempotent apply."
            ),
            kind="user_goal",
            expected_outcome=(
                "Returns a plan_handle; apply with the handle fields is idempotent; "
                "verify passes with verify_report.passed=true."
            ),
            preconditions=["Caller has catalog:write (editor or admin role)."],
            required_inputs=["article_id", "title", "summary", "status"],
            capability_refs=["draft_publish_update"],
            required_permissions=["catalog:write"],
            examples=[
                ScenarioExample(
                    title="Publish a draft article",
                    input={
                        "tool": "plan_draft_publish_update",
                        "arguments": {
                            "article_id": "article_release_notes",
                            "title": "Release notes v2",
                            "summary": "Updated notes for the catalog release.",
                            "status": "published",
                        },
                    },
                    expected_outcome=(
                        "Returns a plan_handle; apply with the handle fields is idempotent; "
                        "verify passes with verify_report.passed=true."
                    ),
                )
            ],
            counterexamples=[
                ScenarioExample(
                    title="Reader role attempts to plan a mutation",
                    input={
                        "tool": "plan_draft_publish_update",
                        "caller": {"subject": "reader-1", "roles": ["reader"]},
                        "arguments": {
                            "article_id": "article_release_notes",
                            "title": "Blocked",
                            "summary": "Reader must not update articles.",
                            "status": "published",
                        },
                    },
                    expected_outcome=(
                        "isError=true RFC 9457 403 E_PERMISSION_DENIED; status is gated "
                        "for reader in agentx_discover."
                    ),
                )
            ],
            acceptance_criteria=[
                "apply is idempotent by idempotency_key and does not mutate twice.",
                "A stale expected_revision fails closed with 409 RFC 9457.",
                "verify reports passed=true only when all checks pass and not_run is 0.",
                "rollback restores the pre-plan snapshot.",
            ],
            tags=["catalog", "mutation", "lifecycle"],
        )
    )
    app.scenarios.register(
        Scenario(
            id="bulk_archive_delete",
            title="Bulk archive catalog articles",
            human_value=(
                "Archive catalog articles by status in one guarded, destructive, "
                "admin-only lifecycle operation."
            ),
            kind="user_goal",
            expected_outcome=(
                "Admin caller sees supported; apply archives drafts; verify passes; "
                "rollback restores the previous catalog revision."
            ),
            preconditions=["Caller has catalog:admin (admin role)."],
            required_inputs=["from_status", "to_status"],
            capability_refs=["bulk_archive_delete"],
            required_permissions=["catalog:admin"],
            examples=[
                ScenarioExample(
                    title="Admin archives draft articles",
                    input={
                        "tool": "plan_bulk_archive_delete",
                        "caller": {"subject": "admin-1", "roles": ["admin"]},
                        "arguments": {"from_status": "draft", "to_status": "archived"},
                    },
                    expected_outcome=(
                        "Admin caller sees supported; apply archives drafts; verify passes; "
                        "rollback restores the previous catalog revision."
                    ),
                )
            ],
            counterexamples=[
                ScenarioExample(
                    title="Editor attempts admin-only bulk archive",
                    input={
                        "tool": "plan_bulk_archive_delete",
                        "caller": {"subject": "editor-1", "roles": ["editor"]},
                        "arguments": {"from_status": "draft", "to_status": "archived"},
                    },
                    expected_outcome=(
                        "Scenario is gated with permission_denied and the call returns 403."
                    ),
                )
            ],
            acceptance_criteria=[
                "Tool annotations declare destructiveHint=true and risk_class='high'.",
                "Rollback restores all articles and the global revision.",
            ],
            tags=["catalog", "mutation", "admin", "destructive"],
        )
    )
    app.scenarios.register(
        Scenario(
            id="external_ad_bidding",
            title="External advertising bidding",
            human_value=(
                "Automatically bid on external advertising placements (not offered by this "
                "editorial assistant)."
            ),
            kind="technical_operation",
            explicit_status="unsupported",
            status_reason="editorial_assistant_no_advertising_bidding",
            capability_refs=[],
            examples=[
                ScenarioExample(
                    title="Ask for advertising bid automation",
                    input={"intent": "start bidding on ad placements"},
                    expected_outcome=(
                        "Assistant states the boundary; status stays unsupported for every caller."
                    ),
                )
            ],
            counterexamples=[
                ScenarioExample(
                    title="Offering ad bidding as a capability",
                    input={"intent": "promise automated ad bidding"},
                    expected_outcome="Never offered; status is always unsupported.",
                )
            ],
            acceptance_criteria=["Status is always unsupported."],
            tags=["ads", "unsupported"],
        )
    )
    return app


def main() -> int:
    return build_app().serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
