# Standards for LLM-facing surfaces

These requirements apply to CLI, HTTP, MCP and library integrations. MUST indicates a requirement, SHOULD a recommendation and MAY an option. The [Python package](OPTIONAL-PACKAGE-SPEC.md) is optional.

## S1. Typed arguments and strict schemas

Define inputs and outputs with JSON Schema Draft 2020-12. Close object records with `additionalProperties: false`. Use flat, typed tool arguments and bounded strings, numbers, arrays and enums. Avoid opaque JSON strings. Validate schemas with `Draft202012Validator.check_schema` and test valid and invalid fixtures. Give read operations and mutations separate tools.

## S2. Names and intent

Use stable, descriptive names and state the human purpose, prerequisites, effects and limitations of each operation. Document units, ranges, defaults and required permissions. Keep discovery summaries compact and provide full details on demand. Prefer native MCP discovery and annotations.

## S3. Fail-closed errors

Failures MUST have a stable code and a safe message. Identify the affected field with an RFC 6901 pointer. Order errors by field path and code, using the message to break ties. Report the original total and truncation flag when limiting the response to 20 items. Give an actionable recovery hint and retry guidance. Suggested patches MUST be bounded and safe to disclose. Never return credentials, traces or private paths.

```json
{
  "version": 1,
  "code": "E_VALIDATION_FAILED",
  "message": "Request contains invalid fields.",
  "retryable": false,
  "errors": [
    {
      "code": "E_FIELD_RANGE",
      "field_path": "/filter/limit",
      "message": "Expected an integer within the allowed range.",
      "retryable": false,
      "recovery_hint": "Pass an integer between 1 and 100.",
      "next_step": "correct_input",
      "suggested_patch": [
        {
          "op": "replace",
          "path": "/filter/limit",
          "value": 50
        }
      ],
      "docs_ref": "urn:agentx:docs:standards/limits"
    }
  ],
  "truncated": false,
  "total": 1
}
```

## S4. Mutation lifecycle

Validate before planning. Bind the plan to its ID, expected revision, document SHA-256, expiry and idempotency key. Apply only a valid plan for an authorized caller and reject stale revisions or inconsistent replays before changing state. Repeating an identical committed request must preserve its outcome. Expose recovery through rollback where supported and document irreversible effects.

Verification checks the resulting state. Diagnostics explain failures. Report individual checks, evidence and skipped work. A successful verification requires executed checks and no failed checks. An unavailable check remains `NOT_RUN` with an unevaluated result.

## S5. Structural exclusion of secrets

Use `credential_ref` references and resolve them in the trusted authentication layer. Exclude credentials, environment values, cookies and private URLs from schemas, manifests, prompts, logs, feedback and error details. Reject untrusted identity claims. Authorize each operation against the authenticated caller.

## S6. Coverage and provenance

Distinguish covered, unsupported, gated and unknown data. Preserve source, scope, freshness, issues and exclusion counts. Explain why a result is partial or unavailable. Use null for unknown quantities. Never infer zero, successful execution or verified coverage from missing evidence.

## S7. Finite budgets

Enforce finite `max_steps`, `max_retries` and `wall_time_s` outside the model. Record usage. On exhaustion stop, return `aborted_budget` with the exhausted limit and explain any remaining work. Avoid unbounded recovery loops.

## S8. Bounded clarification

Ask only for a material decision that available evidence cannot resolve. State why it matters and provide valid options where possible. Prefer native elicitation. Other surfaces may use the elicitation-request schema. Respect cancellation, missing answers and budget limits. Never solicit credentials through a free-text field.

## S9. Verification and observability

Use deterministic assertions on actual requests, responses and state. Record run status separately from quality. `NOT_RUN` implies `NOT_EVALUATED` and absent measurements remain null. Record requested and actual reasoning effort, supported settings, elapsed time, token use, retries, cost and human interventions. Keep telemetry local and opt-in.

## S10. Versions and compatibility

Version contracts explicitly. Treat incompatible changes to names, types, required fields and semantics as breaking changes. Document migrations, deprecation windows and aliases. Test old and new consumers during transitions. Conflicting aliases must fail validation.

## S11. Value-first profile

Describe audience, outcome, reasons, non-goals, scenarios, preconditions, boundaries and verification. Recompute availability when flags, caller permissions or versions change. Distinguish supported scenarios from gated and unsupported ones. Preserve free tool use and prefer native instructions, resources and prompts. Require first-use evidence before introducing a separate catalog. Recheck model changes across LOW, MID and HIGH grades.

## Acceptance checklist

| ID | Evidence required |
|---|---|
| B-1 | All bundled schemas pass Draft 2020-12 validation. |
| B-2 | Object records reject unknown fields. |
| B-3 | Tool arguments have explicit types and limits. |
| B-4 | Errors are ordered, bounded, redacted and actionable. |
| B-5 | Mutations check revision, idempotency, digest and recovery. |
| B-6 | Credentials stay inside the trusted layer. |
| B-7 | Coverage, exclusions and provenance survive transport. |
| B-8 | All three budgets stop execution when exhausted. |
| B-9 | Missing runs remain unevaluated and effort is recorded accurately. |
| B-10 | Native discovery, annotations and elicitation remain available. |
| B-11 | Scenario promises match actual permissions, boundaries and evidence. |
