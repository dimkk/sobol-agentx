"""Apollo-pattern GraphQL adapter with read-only defaults and bounded execution."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from graphql import (
    ExecutionResult,
    FragmentDefinitionNode,
    GraphQLError,
    GraphQLObjectType,
    GraphQLSchema,
    GraphQLSyntaxError,
    OperationDefinitionNode,
    OperationType,
    build_schema,
    graphql_sync,
    is_enum_type,
    is_input_object_type,
    is_interface_type,
    is_object_type,
    is_union_type,
    parse,
)
from graphql import validate as graphql_validate

from .canon import json_pointer
from .errors import AgentXError, ErrorDetails, ErrorEnvelope, ErrorItem, ProblemDetail

_OPERATION_KINDS = {
    OperationType.QUERY: "query",
    OperationType.MUTATION: "mutation",
    OperationType.SUBSCRIPTION: "subscription",
}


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


def _type_kind(gql_type: Any) -> str:
    if is_object_type(gql_type):
        return "object"
    if is_input_object_type(gql_type):
        return "input"
    if is_enum_type(gql_type):
        return "enum"
    if is_interface_type(gql_type):
        return "interface"
    if is_union_type(gql_type):
        return "union"
    return "scalar"


def _field_summary(name: str, field_obj: Any) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "name": name,
        "type": str(field_obj.type),
    }
    if field_obj.description:
        summary["description"] = str(field_obj.description).strip()[:160]
    args = []
    for arg_name, arg in (field_obj.args or {}).items():
        arg_summary: dict[str, Any] = {"name": arg_name, "type": str(arg.type)}
        if arg.description:
            arg_summary["description"] = str(arg.description).strip()[:120]
        args.append(arg_summary)
    if args:
        summary["args"] = args
    return summary


class GraphQLAdapter:
    """Schema adapter exposing introspect/search/validate/execute operations."""

    def __init__(
        self,
        sdl: str,
        resolvers: Mapping[str, Any] | None = None,
        policy: GraphQLPolicy | None = None,
    ) -> None:
        self.policy = policy or GraphQLPolicy()
        self.schema: GraphQLSchema = build_schema(sdl)
        if resolvers:
            self._attach_resolvers(resolvers)

    def _attach_resolvers(self, resolvers: Mapping[str, Any]) -> None:
        for key, value in resolvers.items():
            if isinstance(value, Mapping) and key in self.schema.type_map:
                type_obj = self.schema.get_type(key)
                if not isinstance(type_obj, GraphQLObjectType):
                    raise ValueError(f"Resolvers for non-object type are not supported: {key!r}")
                for field_name, resolver in value.items():
                    if field_name not in type_obj.fields:
                        raise ValueError(f"Unknown field {key}.{field_name}")
                    type_obj.fields[field_name].resolve = resolver
            elif isinstance(value, Mapping) and "." in key:
                type_name, field_name = key.split(".", 1)
                type_obj = self.schema.get_type(type_name)
                if not isinstance(type_obj, GraphQLObjectType):
                    raise ValueError(f"Unknown resolver type: {type_name!r}")
                if field_name not in type_obj.fields:
                    raise ValueError(f"Unknown field {key}")
                type_obj.fields[field_name].resolve = value
            elif callable(value):
                if "." not in key:
                    raise ValueError(f"Resolver key must be 'Type.field': {key!r}")
                type_name, field_name = key.split(".", 1)
                type_obj = self.schema.get_type(type_name)
                if not isinstance(type_obj, GraphQLObjectType):
                    raise ValueError(f"Unknown resolver type: {type_name!r}")
                if field_name not in type_obj.fields:
                    raise ValueError(f"Unknown field {key}")
                type_obj.fields[field_name].resolve = value
            else:
                raise ValueError(f"Invalid resolver entry for {key!r}")

    def _error(
        self,
        code: str,
        title: str,
        detail: str,
        *,
        status: int = 422,
        hints: list[str] | None = None,
        errors: list[ErrorItem] | None = None,
        retryable: bool = False,
    ) -> AgentXError:
        envelope = ErrorEnvelope.from_items(
            code,
            detail,
            list(errors or []),
            retryable=retryable,
        )
        problem: ProblemDetail = ProblemDetail.from_envelope(
            envelope,
            status=status,
            title=title,
            detail=detail,
            recovery_hints=list(hints or []),
        )
        return AgentXError(problem)

    # ------------------------------------------------------------------ introspect
    def introspect(self, type_name: str | None = None) -> dict[str, Any]:
        if type_name is not None:
            gql_type = self.schema.get_type(str(type_name))
            if gql_type is None or str(type_name).startswith("__"):
                raise self._error(
                    "E_GRAPHQL_TYPE_NOT_FOUND",
                    "GraphQL type not found",
                    f"Type '{type_name}' does not exist in the schema.",
                    status=404,
                    hints=["Call graphql_introspect without type_name to list available types."],
                )
            data: dict[str, Any] = {
                "name": gql_type.name,
                "kind": _type_kind(gql_type),
            }
            if getattr(gql_type, "description", None):
                data["description"] = str(gql_type.description).strip()[:200]
            if is_object_type(gql_type) or is_interface_type(gql_type):
                data["fields"] = [
                    _field_summary(field_name, field_obj)
                    for field_name, field_obj in gql_type.fields.items()
                ]
            if is_input_object_type(gql_type):
                data["inputFields"] = [
                    _field_summary(field_name, field_obj)
                    for field_name, field_obj in gql_type.fields.items()
                ]
            if is_enum_type(gql_type):
                data["enumValues"] = list(gql_type.values.keys())
            if is_union_type(gql_type):
                data["possibleTypes"] = [str(item.name) for item in gql_type.types]
            return data
        query_type = self.schema.query_type
        mutation_type = self.schema.mutation_type
        queries = (
            [
                _field_summary(field_name, field_obj)
                for field_name, field_obj in query_type.fields.items()
            ]
            if query_type is not None
            else []
        )
        mutations = (
            [
                _field_summary(field_name, field_obj)
                for field_name, field_obj in mutation_type.fields.items()
            ]
            if mutation_type is not None and self.policy.allow_mutations
            else []
        )
        types = []
        for name, gql_type in self.schema.type_map.items():
            if name.startswith("__"):
                continue
            types.append({"name": name, "kind": _type_kind(gql_type)})
        types.sort(key=lambda item: item["name"])
        return {
            "queryFields": queries,
            "mutationFields": mutations,
            "mutationsEnabled": self.policy.allow_mutations,
            "types": types,
        }

    # ---------------------------------------------------------------------- search
    def search(self, query: str, limit: int = 20) -> dict[str, Any]:
        needle = str(query or "").strip().lower()
        if not needle:
            raise self._error(
                "E_FIELD_LENGTH",
                "Search query is empty",
                "query must contain at least one character.",
                hints=["Provide a type, field, or description keyword."],
            )
        bounded_limit = max(1, min(50, int(limit)))
        matches: list[dict[str, Any]] = []
        total = 0
        for name, gql_type in self.schema.type_map.items():
            if name.startswith("__"):
                continue
            type_desc = str(getattr(gql_type, "description", "") or "")
            haystack = f"{name} {type_desc}".lower()
            if needle in haystack:
                total += 1
                if len(matches) < bounded_limit:
                    entry: dict[str, Any] = {
                        "type": name,
                        "field": None,
                        "kind": "type",
                        "matched": _type_kind(gql_type),
                    }
                    if type_desc:
                        entry["description"] = type_desc.strip()[:120]
                    matches.append(entry)
            fields = getattr(gql_type, "fields", None)
            if not isinstance(fields, dict):
                continue
            for field_name, field_obj in fields.items():
                field_desc = str(getattr(field_obj, "description", "") or "")
                field_hay = f"{name}.{field_name} {field_desc}".lower()
                if needle in field_hay:
                    total += 1
                    if len(matches) < bounded_limit:
                        entry = {
                            "type": name,
                            "field": field_name,
                            "kind": "field",
                            "matched": str(field_obj.type),
                        }
                        if field_desc:
                            entry["description"] = field_desc.strip()[:120]
                        matches.append(entry)
                for arg_name, arg in (getattr(field_obj, "args", None) or {}).items():
                    arg_desc = str(getattr(arg, "description", "") or "")
                    arg_hay = f"{name}.{field_name}.{arg_name} {arg_desc}".lower()
                    if needle in arg_hay:
                        total += 1
                        if len(matches) < bounded_limit:
                            entry = {
                                "type": name,
                                "field": f"{field_name}({arg_name})",
                                "kind": "argument",
                                "matched": str(arg.type),
                            }
                            if arg_desc:
                                entry["description"] = arg_desc.strip()[:120]
                            matches.append(entry)
        return {
            "query": str(query),
            "matches": matches,
            "total": total,
            "truncated": total > len(matches),
        }

    # -------------------------------------------------------------------- parsing
    @staticmethod
    def _selection_depth(
        selection_set: Any,
        fragments: Mapping[str, Any],
        seen: frozenset[str],
    ) -> int:
        if selection_set is None:
            return 0
        best = 0
        for selection in selection_set.selections:
            kind = selection.kind
            if kind == "field":
                child = GraphQLAdapter._selection_depth(
                    selection.selection_set, fragments, seen
                )
                best = max(best, 1 + child)
            elif kind == "inline_fragment":
                best = max(
                    best,
                    GraphQLAdapter._selection_depth(selection.selection_set, fragments, seen),
                )
            elif kind == "fragment_spread":
                frag_name = selection.name.value
                if frag_name in seen:
                    continue
                fragment = fragments.get(frag_name)
                if fragment is not None:
                    best = max(
                        best,
                        GraphQLAdapter._selection_depth(
                            fragment.selection_set, fragments, seen | {frag_name}
                        ),
                    )
        return best

    @staticmethod
    def _root_field_names(
        selection_set: Any,
        fragments: Mapping[str, Any],
        seen: frozenset[str],
    ) -> list[str]:
        if selection_set is None:
            return []
        names: list[str] = []
        for selection in selection_set.selections:
            kind = selection.kind
            if kind == "field":
                names.append(selection.name.value)
            elif kind == "inline_fragment":
                names.extend(
                    GraphQLAdapter._root_field_names(
                        selection.selection_set, fragments, seen
                    )
                )
            elif kind == "fragment_spread":
                frag_name = selection.name.value
                if frag_name in seen:
                    continue
                fragment = fragments.get(frag_name)
                if fragment is not None:
                    names.extend(
                        GraphQLAdapter._root_field_names(
                            fragment.selection_set, fragments, seen | {frag_name}
                        )
                    )
        return names

    @staticmethod
    def _count_aliases(selection_set: Any, fragments: Mapping[str, Any], seen: frozenset[str]) -> int:
        if selection_set is None:
            return 0
        count = 0
        for selection in selection_set.selections:
            kind = selection.kind
            if kind == "field":
                if selection.alias is not None:
                    count += 1
                count += GraphQLAdapter._count_aliases(
                    selection.selection_set, fragments, seen
                )
            elif kind == "inline_fragment":
                count += GraphQLAdapter._count_aliases(selection.selection_set, fragments, seen)
            elif kind == "fragment_spread":
                frag_name = selection.name.value
                if frag_name in seen:
                    continue
                fragment = fragments.get(frag_name)
                if fragment is not None:
                    count += GraphQLAdapter._count_aliases(
                        fragment.selection_set, fragments, seen | {frag_name}
                    )
        return count

    # -------------------------------------------------------------------- validate
    def validate(
        self,
        document: str,
        operation_name: str | None = None,
        variables: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        del variables
        text = str(document or "").strip()
        if not text:
            raise self._error(
                "E_GRAPHQL_SYNTAX",
                "Empty GraphQL document",
                "document must be a non-empty GraphQL operation.",
                hints=["Call graphql_introspect to inspect available query fields."],
            )
        try:
            document_ast = parse(text)
        except GraphQLSyntaxError as exc:
            raise self._error(
                "E_GRAPHQL_SYNTAX",
                "GraphQL syntax error",
                f"GraphQL syntax error near line {exc.locations[0].line if exc.locations else 0}: {exc.message}",
                hints=[
                    "Fix the GraphQL syntax.",
                    "Call graphql_introspect to inspect available query fields.",
                ],
            ) from exc
        operations = [
            definition
            for definition in document_ast.definitions
            if isinstance(definition, OperationDefinitionNode)
        ]
        fragments = {
            definition.name.value: definition
            for definition in document_ast.definitions
            if isinstance(definition, FragmentDefinitionNode)
        }
        if not operations:
            raise self._error(
                "E_GRAPHQL_OPERATION_REQUIRED",
                "GraphQL operation required",
                "document must contain at least one operation.",
                hints=["Provide a query operation, for example: { field { id } }."],
            )
        if operation_name:
            matches = [
                operation
                for operation in operations
                if operation.name is not None and operation.name.value == operation_name
            ]
            if not matches:
                raise self._error(
                    "E_GRAPHQL_OPERATION_NOT_FOUND",
                    "GraphQL operation not found",
                    f"Operation '{operation_name}' was not found in the document.",
                    hints=["Use one of the operation names declared in the document."],
                )
            selected: OperationDefinitionNode = matches[0]
        else:
            if len(operations) > 1:
                raise self._error(
                    "E_GRAPHQL_OPERATION_NAME_REQUIRED",
                    "GraphQL operation_name required",
                    "document declares multiple operations; pass operation_name.",
                    hints=["Set operation_name to one of the declared operation names."],
                )
            selected = operations[0]
        operation_kind = _OPERATION_KINDS.get(selected.operation, "query")
        if operation_kind == "subscription":
            raise self._error(
                "E_GRAPHQL_SUBSCRIPTION_FORBIDDEN",
                "GraphQL subscriptions are not supported",
                "Subscriptions are not available through this adapter.",
                hints=["Use a query operation instead."],
            )
        root_names = self._root_field_names(selected.selection_set, fragments, frozenset())
        if operation_kind == "mutation":
            if not self.policy.allow_mutations:
                raise self._error(
                    "E_GRAPHQL_MUTATION_FORBIDDEN",
                    "GraphQL mutations are disabled",
                    "This adapter is read-only: mutations are rejected before execution.",
                    hints=[
                        "Use a read-only query operation.",
                        "Call graphql_introspect to inspect available query fields.",
                    ],
                    errors=[
                        ErrorItem(
                            code="E_GRAPHQL_MUTATION_FORBIDDEN",
                            field_path="",
                            message="Mutation operation rejected by read-only policy.",
                            retryable=False,
                            recovery_hint="Rewrite the document as a query.",
                        )
                    ],
                )
            forbidden = [
                name
                for name in root_names
                if name not in self.policy.allowed_mutation_fields
            ]
            if forbidden:
                raise self._error(
                    "E_GRAPHQL_MUTATION_NOT_ALLOWED",
                    "GraphQL mutation not allowed",
                    f"Mutation field(s) not in allowlist: {', '.join(sorted(set(forbidden)))}.",
                    hints=[
                        "Use only mutation fields listed in allowed_mutation_fields.",
                        "Call graphql_introspect to inspect allowed mutation fields.",
                    ],
                )
        elif self.policy.allowed_operations is not None:
            forbidden_ops = [
                name
                for name in root_names
                if name not in self.policy.allowed_operations
            ]
            if forbidden_ops:
                allowed = ", ".join(sorted(self.policy.allowed_operations)[:10])
                raise self._error(
                    "E_GRAPHQL_OPERATION_NOT_ALLOWED",
                    "GraphQL operation not allowed",
                    f"Operation field(s) not in allowlist: {', '.join(sorted(set(forbidden_ops)))}.",
                    hints=[f"Use only allowed operation fields: {allowed}."],
                )
        depth = self._selection_depth(selected.selection_set, fragments, frozenset())
        if depth > self.policy.max_depth:
            raise self._error(
                "E_GRAPHQL_DEPTH_EXCEEDED",
                "GraphQL query too deep",
                f"Query depth {depth} exceeds maximum depth {self.policy.max_depth}.",
                hints=[
                    f"Reduce nesting to at most {self.policy.max_depth} field levels.",
                    "Request fewer nested objects per query.",
                ],
            )
        alias_count = self._count_aliases(selected.selection_set, fragments, frozenset())
        if alias_count > self.policy.max_aliases:
            raise self._error(
                "E_GRAPHQL_TOO_MANY_ALIASES",
                "GraphQL query has too many aliases",
                f"Query uses {alias_count} aliases; maximum is {self.policy.max_aliases}.",
                hints=[f"Use at most {self.policy.max_aliases} aliases."],
            )
        validation_errors: list[GraphQLError] = graphql_validate(self.schema, document_ast)
        if validation_errors:
            items: list[ErrorItem] = []
            for error in validation_errors:
                refs = [
                    f"line:{loc.line}:column:{loc.column}"
                    for loc in (error.locations or [])
                ]
                items.append(
                    ErrorItem(
                        code="E_GRAPHQL_VALIDATION_FAILED",
                        field_path=error_pointer(error),
                        message=str(error.message),
                        retryable=False,
                        recovery_hint="Fix the field or argument to match the GraphQL schema.",
                        next_step="correct_input",
                        details=ErrorDetails(kind="graphql_validation", refs=refs) if refs else None,
                    )
                )
            error_envelope = ErrorEnvelope.from_items(
                "E_GRAPHQL_VALIDATION_FAILED",
                "GraphQL document failed schema validation.",
                items,
                retryable=False,
            )
            raise AgentXError(
                ProblemDetail.from_envelope(
                    error_envelope,
                    status=422,
                    title="GraphQL validation failed",
                    recovery_hints=[
                        "Call graphql_introspect to inspect valid fields and arguments.",
                        "Correct errors[].field_path and retry graphql_validate.",
                    ],
                )
            )
        return {
            "valid": True,
            "operationKind": operation_kind,
            "operationName": selected.name.value if selected.name is not None else None,
            "depth": depth,
            "aliases": alias_count,
            "mutationsEnabled": self.policy.allow_mutations,
        }

    # --------------------------------------------------------------------- execute
    def execute(
        self,
        document: str,
        operation_name: str | None = None,
        variables: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        validation = self.validate(document, operation_name, variables)
        result: ExecutionResult = graphql_sync(
            self.schema,
            document,
            variable_values=variables,
            operation_name=operation_name,
        )
        if result.errors:
            items: list[ErrorItem] = []
            for error in result.errors:
                original = getattr(error, "original_error", None)
                if isinstance(original, AgentXError):
                    raise original
                refs = [
                    f"line:{loc.line}:column:{loc.column}"
                    for loc in (error.locations or [])
                ]
                items.append(
                    ErrorItem(
                        code="E_GRAPHQL_EXECUTION_FAILED",
                        field_path=json_pointer_from_error_path(error.path),
                        message=str(error.message),
                        retryable=False,
                        recovery_hint="Adjust arguments or retry validation before execution.",
                        next_step="correct_input",
                        details=ErrorDetails(kind="graphql_execution", refs=refs) if refs else None,
                    )
                )
            envelope = ErrorEnvelope.from_items(
                "E_GRAPHQL_EXECUTION_FAILED",
                "GraphQL execution failed.",
                items,
                retryable=False,
            )
            raise AgentXError(
                ProblemDetail.from_envelope(
                    envelope,
                    status=422,
                    title="GraphQL execution failed",
                    recovery_hints=[
                        "Call graphql_validate with the same document and variables.",
                        "Inspect errors[].field_path for the failing response field.",
                    ],
                )
            )
        payload = {"data": result.data}
        encoded = json.dumps(payload, ensure_ascii=False, default=str, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > self.policy.max_result_bytes:
            raise self._error(
                "E_GRAPHQL_RESULT_TOO_LARGE",
                "GraphQL result too large",
                (
                    f"Serialized result exceeds {self.policy.max_result_bytes} bytes; "
                    "select fewer fields or reduce limits."
                ),
                hints=[
                    "Request fewer fields or add a smaller limit argument.",
                    "Call graphql_introspect to inspect available scalar fields.",
                ],
            )
        safe_payload = json.loads(encoded)
        safe_payload["operationKind"] = validation["operationKind"]
        return safe_payload


def error_pointer(error: GraphQLError) -> str:
    """Return an RFC 6901 pointer for a GraphQL error using path or AST node name."""
    if error.path:
        return json_pointer_from_error_path(error.path)
    for node in error.nodes or []:
        name_node = getattr(node, "name", None)
        value = getattr(name_node, "value", None)
        if isinstance(value, str) and value:
            return json_pointer(value)
    return ""


def json_pointer_from_error_path(path: Any) -> str:
    """Convert a GraphQL error path list into an RFC 6901 pointer."""
    if not path:
        return ""
    return json_pointer(*[item if isinstance(item, int) else str(item) for item in path])
