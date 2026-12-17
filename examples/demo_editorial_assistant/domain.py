"""Revisioned article store and role policy for the editorial catalog demo."""

from __future__ import annotations

import copy
import threading
from dataclasses import dataclass, field
from typing import Any

STATUSES: tuple[str, ...] = ("draft", "published", "archived")

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "reader": frozenset({"catalog:read"}),
    "editor": frozenset({"catalog:read", "catalog:write"}),
    "admin": frozenset({"catalog:read", "catalog:write", "catalog:admin"}),
}


@dataclass(slots=True)
class Article:
    id: str
    title: str
    summary: str
    status: str
    revision: int
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "summary": self.summary,
            "status": self.status,
            "revision": self.revision,
            "tags": list(self.tags),
        }


class EditorialStore:
    """In-memory revisioned catalog store; product domain stays outside the package."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._global_revision = 1
        self._articles: dict[str, Article] = {
            "article_welcome": Article(
                id="article_welcome",
                title="Welcome to the catalog",
                summary="An onboarding article for the editorial catalog.",
                status="published",
                revision=1,
                tags=["guide"],
            ),
            "article_release_notes": Article(
                id="article_release_notes",
                title="Release notes",
                summary="Draft notes describing an upcoming catalog release.",
                status="draft",
                revision=1,
                tags=["changelog"],
            ),
            "article_style_guide": Article(
                id="article_style_guide",
                title="Editorial style guide",
                summary="Voice and formatting guidelines for catalog entries.",
                status="published",
                revision=1,
                tags=["guide", "style"],
            ),
        }

    def search(
        self,
        query: str | None = None,
        status: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        with self._lock:
            needle = query.strip().lower() if isinstance(query, str) and query.strip() else None
            results: list[Article] = []
            for article in self._articles.values():
                if status is not None and article.status != status:
                    continue
                if needle is not None:
                    haystack = " ".join(
                        [article.title, article.summary, " ".join(article.tags)]
                    ).lower()
                    if needle not in haystack:
                        continue
                results.append(article)
            results.sort(key=lambda article: article.id)
            total = len(results)
            bounded_limit = max(1, min(50, int(limit)))
            selected = results[:bounded_limit]
            return {
                "articles": [article.to_dict() for article in selected],
                "coverage": "covered",
                "total": total,
                "truncated": total > len(selected),
                "globalRevision": self._global_revision,
            }

    def get(self, article_id: str) -> dict[str, Any] | None:
        with self._lock:
            article = self._articles.get(article_id)
            return article.to_dict() if article is not None else None

    def all_articles(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                article.to_dict()
                for article in sorted(self._articles.values(), key=lambda item: item.id)
            ]

    def current_revision(self, article_id: str) -> int:
        with self._lock:
            article = self._articles.get(article_id)
            if article is None:
                raise ValueError("Unknown article_id.")
            return article.revision

    def snapshot(self, article_id: str) -> dict[str, Any]:
        with self._lock:
            article = self._articles.get(article_id)
            if article is None:
                raise ValueError("Unknown article_id.")
            return {
                "article": article.to_dict(),
                "global_revision": self._global_revision,
            }

    def update_article(
        self,
        article_id: str,
        *,
        title: str,
        summary: str,
        status: str,
        expected_revision: int,
    ) -> dict[str, Any]:
        if status not in STATUSES:
            raise ValueError("Unsupported article status.")
        with self._lock:
            article = self._articles.get(article_id)
            if article is None:
                raise ValueError("Unknown article_id.")
            if article.revision != int(expected_revision):
                raise ValueError("Article revision changed after the plan was created.")
            article.title = title
            article.summary = summary
            article.status = status
            article.revision += 1
            self._global_revision += 1
            return article.to_dict()

    def restore(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            raw = copy.deepcopy(snapshot.get("article"))
            if not isinstance(raw, dict):
                raise ValueError("Invalid snapshot.")
            article = Article(
                id=str(raw["id"]),
                title=str(raw["title"]),
                summary=str(raw["summary"]),
                status=str(raw["status"]),
                revision=int(raw["revision"]),
                tags=[str(tag) for tag in raw.get("tags", [])],
            )
            self._articles[article.id] = article
            self._global_revision = int(snapshot.get("global_revision", self._global_revision))
            return {
                "restored": article.to_dict(),
                "globalRevision": self._global_revision,
            }

    def bulk_revision(self) -> int:
        with self._lock:
            return self._global_revision

    def bulk_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "articles": {
                    article_id: article.to_dict()
                    for article_id, article in self._articles.items()
                },
                "global_revision": self._global_revision,
            }

    def archive_bulk(
        self,
        from_status: str,
        to_status: str,
        *,
        expected_revision: int,
    ) -> dict[str, Any]:
        if from_status not in STATUSES or to_status not in STATUSES:
            raise ValueError("Unsupported status transition.")
        if from_status == to_status:
            raise ValueError("from_status and to_status must differ.")
        with self._lock:
            if self._global_revision != int(expected_revision):
                raise ValueError("Catalog revision changed after the plan was created.")
            updated: list[str] = []
            for article in sorted(self._articles.values(), key=lambda item: item.id):
                if article.status == from_status:
                    article.status = to_status
                    article.revision += 1
                    updated.append(article.id)
            if updated:
                self._global_revision += 1
            return {
                "updated": updated,
                "count": len(updated),
                "fromStatus": from_status,
                "toStatus": to_status,
                "globalRevision": self._global_revision,
            }

    def bulk_restore(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            raw_articles = snapshot.get("articles")
            if not isinstance(raw_articles, dict):
                raise ValueError("Invalid snapshot.")
            restored: dict[str, Article] = {}
            for article_id, raw in raw_articles.items():
                if not isinstance(raw, dict):
                    raise ValueError("Invalid snapshot article.")
                restored[str(article_id)] = Article(
                    id=str(raw["id"]),
                    title=str(raw["title"]),
                    summary=str(raw["summary"]),
                    status=str(raw["status"]),
                    revision=int(raw["revision"]),
                    tags=[str(tag) for tag in raw.get("tags", [])],
                )
            self._articles = restored
            self._global_revision = int(snapshot.get("global_revision", 1))
            return {
                "restoredCount": len(restored),
                "globalRevision": self._global_revision,
            }
