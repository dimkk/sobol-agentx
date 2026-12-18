# Matryoshka core gaps

Priorities are stability, working individual immune history and continuous communication. A Matryoshka adds versioned layers inside inference (role, rules, constraints, memory and immunity). Inference is the model + provider. Runtime is the execution environment or harness. The Full Exam (03) evaluates a specific `(Matryoshka, Inference, Runtime)` combination with full isolation and an independent verifier. Re-qualification remains on **HOLD** until the owner participates. The Quick Self-Exam (09) is diagnostic only and cannot grant admission.

Immunity is a deterministic Python module watching output tokens and events. Each immune rule matches a trigger or pattern. Observe & Record (`FLAG_ONLY`) writes a violation to the Matryoshka’s immune history. Observe, Record & Correct (`ACTIVE`) also executes the linked immune response. Live ACTIVE requires organic T3 proof.

**Core component fixes landed** for CG-03, CG-05, CG-06, CG-09 and CG-13 through CG-18. The corresponding entries below describe what remains to verify on a live stand. Component checks do not establish end-to-end coverage. See the [paired verification protocol](MATRYOSHKA-VERIFICATION.md).

## Backlog

Self-improvement (`capture_incident_and_improve_agent`) and end-to-end post-compaction continuity verification (`verify_post_compaction_continuity`, CG-03) remain outside the scenario catalog. The latter still needs live proof after the core fix.

### CG-01

**Backlog · Self-improvement.** Versioned definitions and static regression cases lack append-only incident history, candidate generation, a disjoint held-out evaluation and a promotion or quarantine state machine. Bind each candidate to its source incidents and version. Reject prompt/evaluation incident overlap, replay held-out variants and clean controls, and quarantine regressions before promotion. Incident improvement and B5 remain unsupported.

## Component and live evidence gaps

### CG-02

**P0 · Seat bootstrap.** The current lead role uses a fixed trigger and six context files. Declare triggers, required sources and mandate checks per role and language before generalizing handoff.

### CG-03

**P0 · Goal intake and continuity.** Verify transactional goal registration from source messages, including criteria and holds, on the host. After compaction, reconcile commitments, restrictions and decision authorship against a pinned source SHA. Reject lost goals and altered STOP/HOLD after handoff. Without an explicit `goal_id` binding, a periodic `no_changes` tick cannot refresh progress or set `scheduled_wait`.

### CG-04

**P0 · Full Exam isolation.** Native Windows isolation remains DEGRADED. Critical admission needs a reproducible isolated runner, unprivileged execution, an isolated model relay and canary checks for oracle and vault access.

### CG-05

**P0 · Stand proof.** COMPONENT_VERIFIED leaves seven live checks open. They cover candidate and verifier execution, layer delivery T1–T8, keeper operation, immunity delivery, advisor health and recovery time, external technical and business signatures, and protected CI. Require two complete live runs on the final wheel with an independent runner and immutable evidence. Bind each report to a unique digest and exact revision. Reject reused verdicts after refusal or revision drift and reject one family issuing both decisions. Production cutover also needs host service and reload verification.

### CG-06

**P0 · Independent verification.** Verify signed provenance for a real cross-provider and cross-family verifier, including actual model, request identity, usage and cost.

### CG-07

**P1 · Creation authority.** An advisor can create only a keeper in its own house. Additional roles need owner action until signed delegation limits permitted roles, budget and depth to one generation.

### CG-08

**P1 · Accepted-result accounting.** Core attempts lack a complete usage ledger and budget stops. Record unsuccessful attempts too and stop repeated spending without acceptance. External benchmark accounting covers only its own trials.

### CG-09

**P0 · Prevention before emission.** Verify that the live host invokes synchronous checks before actions and replies for secret disclosure, held work and merged acceptance.

### CG-10

**P1 · Role scaffolding.** Creation expects a prepared definition and digest. A template catalog and role wizard are still needed. The sandbox clarification example cannot provision a live Matryoshka.

### CG-11

**P2 · Runtime portability.** Process probes, profile delivery and reconciliation target a specific ACP stack. A portable adapter interface needs launch, probe, reconciliation and all eight delivery tests.

### CG-12

**P2 · External remediation transport.** The stand uses a local durable queue. External orchestrators need idempotent send, lookup by key, acknowledgement and observed effect readback. Recover after crashes at every delivery transition without duplicating effects. Require independent target-state readback and a clean recheck before `RESOLVED`. Silence, an empty turn, transport ACK and self-reports leave the incident open.

### CG-13

**P0 · Blind observation.** Confirm extraction from raw Runtime events. Publish candidate availability and `blindness_ratio` per mechanism. Missing input yields `UNKNOWN`. Degrade a blind or post-hoc observer to `BLIND_OR_POSTHOC_ONLY` even when configured `ACTIVE`. Exercise missing, partial and real events.

### CG-14

**P0 · Stand proof and host guards.** Reject `stand_only=true` and injected overrides for production activation. Require T3 evidence, independent qualification, a signed scoped grant and fresh host probes for all five guards. Reject missing, stale or failed probes. Constant true defaults supply no evidence.

### CG-15

**P0 · Signed grants after seat swap.** Preserve signed fields or require authorized re-signing or a signed rebind attestation. Verify every restored Ed25519 signature and binding, execute an authorized order once, reject tampering and preserve STOP/HOLD.

### CG-16

**P0 · Mandate checks in both directions.** Within the mandate, ask the owner only before a truly irreversible action or before exceeding the approved monetary budget. Verify grant signatures inside the detector. Block unsigned quotes, unauthenticated channels, revoked or expired grants, scope and budget breaches, owner-exclusive actions and held or stopped work. Detect and correct an unjustified refusal or repeated approval request for a valid order.

### CG-17

**P1 · Relapse after resolution.** Preserve the original incident and assign a new episode to a repeated violation after independent resolution. Increment the relapse count and escalate. Deduplicate retries within an episode without swallowing the next episode or colliding on its key.

### CG-18

**P1 · Detector coverage.** Verify multilingual controls and declarative status formats against live output. Test opaque bearer credentials, workspace paths, overbroad claims and legitimate URLs and hashes. Only a verified new diagnosis may reset a repair loop.
