# Integration paths

Start with a zero-patch audit. Trace a representative user outcome through the existing surface and record missing evidence. Apply [the standards](STANDARDS.md) before introducing dependencies. Categories A through D follow [the design](DESIGN.md).

## 1. Read-only GraphQL or MCP data service

The user needs a supported answer with explicit coverage. Keep the native schema, resolvers, pagination, authentication, query limits and client discovery in category A. Preserve each domain's definitions of unknown, excluded and unsupported data.

For category B, describe what can be queried, give one valid example and one boundary case, and expose typed arguments, field errors and provenance. Use coverage and exclusion counters so a partial result cannot be mistaken for an exhaustive answer. Keep unsupported values unknown. Apply read-only annotations and enforce permissions in the product.

Use category C for shared error ordering, JSON pointers or schema checks when several surfaces need the same behavior. Test a valid query, a missing field, an unsupported request and an unauthorized caller. A read-only service needs no mutation lifecycle.

## 2. Stateful LLM-first control plane

A caller needs to inspect current state, preview a change, apply it once and verify the resulting revision. Keep storage, locks, transaction boundaries, access control, secrets, scheduling and rollback logic inside the product.

Separate read operations from writes. Bind plans to the expected revision, document digest, expiry and idempotency key. Reject stale or altered plans before any effect. Return evidence for each phase and distinguish a successful request from a verified outcome. Check replay, conflict, expiration, budget exhaustion and recovery.

Shared helpers may enforce lifecycle invariants, canonical hashing, error formatting and local telemetry. If the client lacks lazy search, keep the compact UTF-8 capability index within 2048 bytes and load details on demand.

```json
{
  "version": 1,
  "product": "example-svc",
  "surface": "cli",
  "capabilities": [
    {
      "name": "query_state",
      "intent": "Read current control-plane state with revision and coverage.",
      "mutability": "read_only",
      "kind": "query",
      "input_schema_ref": "urn:agentx:schema:query-state:1"
    },
    {
      "name": "plan_change",
      "intent": "Produce a deterministic plan handle without mutating state.",
      "mutability": "mutating",
      "kind": "plan",
      "input_schema_ref": "urn:agentx:schema:plan-change:1",
      "requires_confirmation": true
    }
  ],
  "truncated": false,
  "total": 2
}
```

## 3. Zero-patch layer delivery and profile materialization

A materializer composes approved layers for a role and writes an inspectable profile. The host owns layer resolution, precedence, rendering, delivery, credential references and rollback. Preserve the existing repository and client configuration during the audit.

Record layer identity, order, provenance and canonical hashes. Keep stable prefixes separate from volatile input. Report missing or incompatible layers explicitly. Compare the manifest against the delivered artifact and verify that a repeated build from identical inputs produces the same digest. Test missing inputs, unauthorized roles and restoration of the previous profile.

```json
{
  "manifest_version": 1,
  "profile_id": "example-profile",
  "roles": [
    {
      "role": "system",
      "layer": "stable-prefix",
      "sha256": "0000000000000000000000000000000000000000000000000000000000000000"
    }
  ],
  "stable_prefix_sha256": "0000000000000000000000000000000000000000000000000000000000000000",
  "reload_semantics": "restart_required",
  "fail_closed": true
}
```

The manifest illustrates product-owned data. Shared code can validate a profile, compute hashes or describe a failure. It must leave the host's policy and delivery mechanism intact.

## Adoption checklist

1. Record the native baseline and the human acceptance criterion.
2. Publish supported scenarios, material preconditions, limitations and verification steps.
3. Exercise positive, negative and gated paths with deterministic checks.
4. Introduce optional helpers only for measurable residual gaps. Keep a standards-only fallback.
5. Compare coverage, false success, clarifications, latency and cost using the [benchmark protocol](MINIMAL-BENCHMARK.md).
