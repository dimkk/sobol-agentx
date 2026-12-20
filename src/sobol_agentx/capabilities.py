"""Capabilities, caller context, authorization policy and capability metadata."""

from __future__ import annotations

import copy
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from .canon import canonical_json_bytes, json_pointer
from .product import ProductValue, ProductVerification

CAPABILITY_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")
PRODUCT_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,31}$")
_INPUT_SCHEMA_REF_RE = re.compile(r"^[A-Za-z0-9_./:#-]{1,128}$")
_DOCS_REF_RE = re.compile(r"^urn:agentx:docs:[A-Za-z0-9._/#-]{1,160}$")

CapabilityKind = Literal[
    "validate", "plan", "apply", "rollback", "verify", "doctor", "probe", "query", "discover", "other"
]
Mutability = Literal["read_only", "mutating"]
Idempotency = Literal["idempotent", "non_idempotent", "unknown"]
RiskClass = Literal["low", "medium", "high"]
SideEffect = Literal["none", "local_write", "remote_write", "credential_use", "destructive"]

KINDS: frozenset[str] = frozenset(
    {"validate", "plan", "apply", "rollback", "verify", "doctor", "probe", "query", "discover", "other"}
)
IDEMPOTENCY_VALUES: frozenset[str] = frozenset({"idempotent", "non_idempotent", "unknown"})
RISK_CLASSES: frozenset[str] = frozenset({"low", "medium", "high"})
SIDE_EFFECTS: frozenset[str] = frozenset(
    {"none", "local_write", "remote_write", "credential_use", "destructive"}
)

EMPTY_INPUT_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "properties": {},
}


@dataclass(slots=True, frozen=True)
class CallerContext:
    """Auth overlay describing the caller without carrying raw secrets."""

    subject: str = "anonymous"
    roles: frozenset[str] = frozenset()
    permissions: frozenset[str] = frozenset()
    feature_flags: frozenset[str] = frozenset()
    correlation_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "subject", str(self.subject or "anonymous")[:128])
        for attr in ("roles", "permissions", "feature_flags"):
            value = getattr(self, attr)
            if not isinstance(value, frozenset):
                object.__setattr__(self, attr, frozenset(str(item) for item in value or ()))
            else:
                object.__setattr__(self, attr, frozenset(str(item) for item in value))
        if self.correlation_id is not None:
            object.__setattr__(self, "correlation_id", str(self.correlation_id)[:128])

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "subject": self.subject,
            "roles": sorted(self.roles),
            "permissions": sorted(self.permissions),
            "feature_flags": sorted(self.feature_flags),
        }
        if self.correlation_id is not None:
            data["correlation_id"] = self.correlation_id
        return data

    @classmethod
    def from_dict(
        cls,
        data: Mapping[str, Any] | None,
        *,
        role_permissions: Mapping[str, Iterable[str]] | None = None,
        role_flags: Mapping[str, Iterable[str]] | None = None,
    ) -> CallerContext:
        raw = dict(data or {})
        roles = {str(role) for role in (raw.get("roles") or [])}
        permissions = {str(perm) for perm in (raw.get("permissions") or [])}
        flags = {str(flag) for flag in (raw.get("feature_flags") or [])}
        for role in roles:
            if role_permissions and role in role_permissions:
                permissions.update(str(item) for item in role_permissions[role])
            if role_flags and role in role_flags:
                flags.update(str(item) for item in role_flags[role])
        return cls(
            subject=str(raw.get("subject") or "anonymous"),
            roles=frozenset(roles),
            permissions=frozenset(permissions),
            feature_flags=frozenset(flags),
            correlation_id=raw.get("correlation_id"),
        )


@dataclass(slots=True, frozen=True)
class PolicyDecision:
    """Result of an authorization check."""

    allowed: bool
    reason: str | None = None


@dataclass(slots=True)
class AuthPolicy:
    """Default-deny authorization policy evaluated before any execution."""

    role_permissions: dict[str, frozenset[str]] = field(default_factory=dict)
    role_flags: dict[str, frozenset[str]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.role_permissions = {
            str(role): frozenset(str(item) for item in perms)
            for role, perms in self.role_permissions.items()
        }
        self.role_flags = {
            str(role): frozenset(str(item) for item in flags)
            for role, flags in self.role_flags.items()
        }

    def resolve_caller(
        self,
        raw: CallerContext | Mapping[str, Any] | None,
        *,
        default: CallerContext | None = None,
    ) -> CallerContext:
        if isinstance(raw, CallerContext):
            permissions = set(raw.permissions)
            flags = set(raw.feature_flags)
            for role in raw.roles:
                permissions.update(self.role_permissions.get(role, ()))
                flags.update(self.role_flags.get(role, ()))
            if permissions == set(raw.permissions) and flags == set(raw.feature_flags):
                return raw
            return CallerContext(
                subject=raw.subject,
                roles=raw.roles,
                permissions=frozenset(permissions),
                feature_flags=frozenset(flags),
                correlation_id=raw.correlation_id,
            )
        if raw is None:
            return default if default is not None else CallerContext()
        return CallerContext.from_dict(
            raw,
            role_permissions=self.role_permissions,
            role_flags=self.role_flags,
        )

    def authorize(
        self,
        caller: CallerContext,
        capability: Capability,
        arguments: Mapping[str, Any] | None = None,
    ) -> PolicyDecision:
        del arguments
        for flag in sorted(capability.required_flags):
            if flag not in caller.feature_flags:
                return PolicyDecision(False, f"feature_flag_disabled:{flag}")
        permission = capability.permission
        if permission is not None and permission.strip():
            if permission not in caller.permissions and "*" not in caller.permissions:
                return PolicyDecision(False, f"missing_permission:{permission}")
            return PolicyDecision(True, None)
        if capability.mutating:
            return PolicyDecision(False, "missing_permission_declaration")
        if capability.public_read_only:
            return PolicyDecision(True, None)
        return PolicyDecision(False, "unscoped_capability_denied")


@dataclass(slots=True)
class Capability:
    """Transport-independent product capability descriptor."""

    name: str
    intent: str
    handler: Callable[..., Any]
    kind: CapabilityKind = "query"
    mutating: bool = False
    idempotency: Idempotency | None = None
    risk_class: RiskClass | None = None
    preconditions: list[str] = field(default_factory=list)
    side_effects: list[str] | None = None
    requires_confirmation: bool = False
    permission: str | None = None
    public_read_only: bool = False
    enabled: bool = True
    input_schema: dict[str, Any] | None = None
    output_schema: dict[str, Any] | None = None
    input_schema_ref: str | None = None
    aliases: list[str] = field(default_factory=list)
    docs_ref: str | None = None
    description: str | None = None
    required_flags: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not CAPABILITY_NAME_RE.match(self.name):
            raise ValueError(
                "Capability name must match ^[a-z][a-z0-9_]{1,47}$: " + repr(self.name)
            )
        self.intent = str(self.intent).strip()[:120]
        if not self.intent:
            raise ValueError(f"Capability {self.name!r} requires a non-empty intent")
        if self.kind not in KINDS:
            raise ValueError(f"Unsupported capability kind: {self.kind!r}")
        self.mutating = bool(self.mutating)
        self.public_read_only = bool(self.public_read_only)
        if self.public_read_only and self.mutating:
            raise ValueError(
                f"Mutating capability {self.name!r} cannot be marked public_read_only"
            )
        if self.idempotency is None:
            self.idempotency = "idempotent" if not self.mutating else "non_idempotent"
        if self.idempotency not in IDEMPOTENCY_VALUES:
            raise ValueError(f"Unsupported idempotency: {self.idempotency!r}")
        if self.risk_class is None:
            self.risk_class = "low" if not self.mutating else "medium"
        if self.risk_class not in RISK_CLASSES:
            raise ValueError(f"Unsupported risk_class: {self.risk_class!r}")
        effects: list[str]
        if self.side_effects is None:
            effects = ["none"] if not self.mutating else ["local_write"]
        else:
            effects = [str(item) for item in self.side_effects]
        if not effects:
            effects = ["none"] if not self.mutating else ["local_write"]
        for effect in effects:
            if effect not in SIDE_EFFECTS:
                raise ValueError(f"Unsupported side effect: {effect!r}")
        if not self.mutating and effects != ["none"]:
            raise ValueError("read_only capabilities must have side_effects == ['none']")
        if self.mutating and effects == ["none"]:
            raise ValueError("mutating capabilities must declare a concrete side effect")
        if "destructive" in effects:
            self.risk_class = "high"
            self.requires_confirmation = True
        self.side_effects = list(dict.fromkeys(effects))
        self.preconditions = [str(item)[:120] for item in dict.fromkeys(self.preconditions)][:8]
        if len(self.preconditions) != len(set(self.preconditions)):
            self.preconditions = list(dict.fromkeys(self.preconditions))
        cleaned_aliases: list[str] = []
        for alias in self.aliases:
            alias_str = str(alias)
            if not CAPABILITY_NAME_RE.match(alias_str):
                raise ValueError(f"Invalid capability alias: {alias_str!r}")
            if alias_str not in cleaned_aliases:
                cleaned_aliases.append(alias_str)
        self.aliases = cleaned_aliases[:4]
        if self.input_schema_ref is not None and not _INPUT_SCHEMA_REF_RE.match(self.input_schema_ref):
            raise ValueError(f"Invalid input_schema_ref: {self.input_schema_ref!r}")
        if self.docs_ref is not None and not _DOCS_REF_RE.match(self.docs_ref):
            self.docs_ref = None
        if self.input_schema is not None and not isinstance(self.input_schema, dict):
            raise TypeError("input_schema must be a JSON Schema object")
        if self.output_schema is not None and not isinstance(self.output_schema, dict):
            raise TypeError("output_schema must be a JSON Schema object")
        self.description = (self.description or self.intent).strip()[:300]
        self.required_flags = [str(flag) for flag in dict.fromkeys(self.required_flags)]

    @property
    def mutability(self) -> Mutability:
        return "mutating" if self.mutating else "read_only"

    def tool_input_schema(self) -> dict[str, Any]:
        if self.input_schema is None:
            return copy.deepcopy(EMPTY_INPUT_SCHEMA)
        return copy.deepcopy(self.input_schema)

    def to_annotations(self) -> dict[str, bool]:
        assert self.side_effects is not None
        return {
            "readOnlyHint": not self.mutating,
            "destructiveHint": "destructive" in self.side_effects,
            "idempotentHint": self.idempotency == "idempotent",
            "openWorldHint": False,
        }

    def to_capability_index_entry(self) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "name": self.name,
            "intent": self.intent,
            "mutability": self.mutability,
            "kind": self.kind,
        }
        if self.input_schema_ref is not None:
            entry["input_schema_ref"] = self.input_schema_ref
        if self.requires_confirmation:
            entry["requires_confirmation"] = True
        if self.aliases:
            entry["aliases"] = list(self.aliases)
        return entry

    def to_tool_metadata(self) -> dict[str, Any]:
        assert self.side_effects is not None
        assert self.idempotency is not None
        assert self.risk_class is not None
        data: dict[str, Any] = {
            "metadata_version": 1,
            "name": self.name,
            "intent": self.intent,
            "mutability": self.mutability,
            "idempotency": self.idempotency,
            "risk_class": self.risk_class,
            "preconditions": list(self.preconditions),
            "side_effects": list(self.side_effects),
            "requires_confirmation": bool(self.requires_confirmation),
        }
        if self.docs_ref is not None:
            data["docs_ref"] = self.docs_ref
        return data

    def to_tool_descriptor(self) -> dict[str, Any]:
        descriptor: dict[str, Any] = {
            "name": self.name,
            "description": self.description or self.intent,
            "inputSchema": self.tool_input_schema(),
            "annotations": self.to_annotations(),
        }
        if self.output_schema is not None:
            descriptor["outputSchema"] = copy.deepcopy(self.output_schema)
        return descriptor


class CapabilityRegistry:
    """Registry of product capabilities with deterministic metadata export."""

    def __init__(self) -> None:
        self._capabilities: dict[str, Capability] = {}
        self._aliases: dict[str, str] = {}

    def register(self, capability: Capability) -> Capability:
        if capability.name in self._capabilities:
            raise ValueError(f"Capability already registered: {capability.name!r}")
        for alias in capability.aliases:
            if alias in self._capabilities or alias in self._aliases:
                raise ValueError(f"Capability alias collision: {alias!r}")
        self._capabilities[capability.name] = capability
        for alias in capability.aliases:
            self._aliases[alias] = capability.name
        return capability

    def get(self, name: str) -> Capability | None:
        if name in self._capabilities:
            return self._capabilities[name]
        target = self._aliases.get(name)
        return self._capabilities.get(target) if target else None

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and self.get(name) is not None

    def all(self, *, include_disabled: bool = True) -> list[Capability]:
        items = sorted(self._capabilities.values(), key=lambda cap: cap.name)
        if include_disabled:
            return items
        return [cap for cap in items if cap.enabled]

    def names(self, *, include_disabled: bool = True) -> list[str]:
        return [cap.name for cap in self.all(include_disabled=include_disabled)]

    def build_capability_index(
        self,
        *,
        product: str,
        surface: str = "mcp",
        max_bytes: int = 2048,
        value: ProductValue | None = None,
        verification: ProductVerification | None = None,
    ) -> dict[str, Any]:
        if not PRODUCT_NAME_RE.match(product):
            raise ValueError(
                "Product name must match ^[a-z][a-z0-9-]{1,31}$: " + repr(product)
            )
        if surface not in {"cli", "mcp", "http", "library"}:
            raise ValueError(f"Unsupported surface: {surface!r}")
        entries = [
            cap.to_capability_index_entry() for cap in self.all(include_disabled=False)
        ]
        if not entries:
            raise ValueError("Cannot build a CapabilityIndex without enabled capabilities")
        total = len(entries)
        header: dict[str, Any] = {"version": 1, "product": product, "surface": surface}
        if value is not None or verification is not None:
            header["version"] = 2
            if value is not None:
                header["value"] = value.to_dict()
            if verification is not None:
                header["verification"] = verification.index_summary()
        selected: list[dict[str, Any]] = []
        truncated = False
        for entry in entries[:48]:
            candidate = selected + [entry]
            document = {
                **header,
                "capabilities": candidate,
                "truncated": False,
                "total": total,
            }
            if len(canonical_json_bytes(document)) <= max_bytes or (
                not selected and header["version"] == 1
            ):
                selected = candidate
            else:
                if not selected:
                    raise ValueError("Index budget cannot hold metadata and one capability")
                truncated = True
                break
        if total > 48:
            truncated = True
        if truncated and total < 2:
            truncated = False
        return {
            **header,
            "capabilities": selected,
            "truncated": truncated,
            "total": max(total, 1) if not truncated else total,
        }

    def tool_metadata(self, name: str) -> dict[str, Any]:
        capability = self.get(name)
        if capability is None:
            raise KeyError(name)
        return capability.to_tool_metadata()

    def tool_descriptors(self, *, include_disabled: bool = False) -> list[dict[str, Any]]:
        return [
            cap.to_tool_descriptor()
            for cap in self.all(include_disabled=include_disabled)
            if include_disabled or cap.enabled
        ]


def pointer_for_field(field_name: str) -> str:
    """Convenience JSON pointer for a single top-level field."""
    return json_pointer(field_name)
