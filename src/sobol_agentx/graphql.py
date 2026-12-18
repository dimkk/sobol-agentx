"""Policy and lazy factory for the optional GraphQL integration."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib import import_module
from typing import TYPE_CHECKING, Any


@dataclass(frozen=True, slots=True)
class GraphQLPolicy:
    """Bounded execution policy; read-only unless explicitly widened."""

    allow_mutations: bool = False
    max_depth: int = 6
    max_aliases: int = 15
    max_result_bytes: int = 65536
    allowed_operations: frozenset[str] | None = None
    allowed_mutation_fields: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        if int(self.max_depth) < 1:
            raise ValueError("max_depth must be >= 1")
        if int(self.max_aliases) < 0:
            raise ValueError("max_aliases must be >= 0")
        if int(self.max_result_bytes) < 256:
            raise ValueError("max_result_bytes must be >= 256")
        if self.allowed_operations is not None and not isinstance(
            self.allowed_operations, frozenset
        ):
            object.__setattr__(self, "allowed_operations", frozenset(self.allowed_operations))
        if not isinstance(self.allowed_mutation_fields, frozenset):
            object.__setattr__(
                self, "allowed_mutation_fields", frozenset(self.allowed_mutation_fields)
            )


class GraphQLAdapter:
    """Load the GraphQL implementation only for applications that opt in."""

    if TYPE_CHECKING:
        policy: GraphQLPolicy

        def __init__(
            self,
            sdl: str,
            resolvers: Mapping[str, Any] | None = None,
            policy: GraphQLPolicy | None = None,
        ) -> None: ...

        def introspect(self, type_name: str | None = None) -> dict[str, Any]: ...

        def search(self, query: str, limit: int = 20) -> dict[str, Any]: ...

        def validate(
            self,
            document: str,
            operation_name: str | None = None,
            variables: Mapping[str, Any] | None = None,
        ) -> dict[str, Any]: ...

        def execute(
            self,
            document: str,
            operation_name: str | None = None,
            variables: Mapping[str, Any] | None = None,
        ) -> dict[str, Any]: ...

    def __new__(cls, *args: Any, **kwargs: Any) -> Any:
        try:
            backend = import_module("sobol_agentx_graphql")
        except ModuleNotFoundError as exc:
            if exc.name != "graphql":
                raise
            raise ImportError("Install sobol-agentx[graphql] to use GraphQLAdapter") from exc
        return backend.GraphQLAdapter(*args, **kwargs)
