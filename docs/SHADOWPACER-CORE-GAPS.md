# Shadow Pacer component evidence and remaining gates

Eight repairs are implemented at the core component layer. The AgentX sandbox illustrates the expected behavior with synthetic data. Live cutover and [paired value verification](SHADOWPACER-VERIFICATION.md) remain **NOT_RUN**. Pacer sets weekly allocation, pacing and ARC strategy. Shadow Pacer enforces explicit limits as the single execution arbiter.

| ID | Component status | Evidence required before closure |
| --- | --- | --- |
| SP-CG-01 | Implemented · model provenance | Compare JSON and streaming response models against the approved identity. Flag substitution and keep omissions UNKNOWN. |
| SP-CG-02 | Implemented · upstream throttling | Inject 429 with a 60-second Retry-After. Verify persistent cooldown, immediate same-model failover and no premature retry after restart. |
| SP-CG-03 | Implemented · official probes and complete rollups | Compare 10,080 minute samples over 168 hours with the independent total. Check rolling, weekly and monthly reset continuity through a collector outage. |
| SP-CG-04 | Implemented · effort and attribution | Replay run metadata with at least 85% effort coverage and check role, priority and task class on at least 80% of pilot turns. Distinguish configured from observed effort. |
| SP-CG-05 | Implemented · cache-exclusive ARC | Reconcile 98% cached input, linked native and proxy attempts, failed calls and external verdicts. Incomplete numerators and zero acceptance must return null. |
| SP-CG-06 | Implemented · global and connection caps | Stress three connections under a global cap of four. Check each local cap and independently test noisy-thread fairness before claiming it. |
| SP-CG-07 | Open · live configuration replacement | Drain an active stream during apply and rollback. Verify immediate hash changes, no dropped requests and no restart. Disclose restart requirements until then. |
| SP-CG-08 | Implemented · collector states | Stop a probe for 20 minutes. Check stale alerts, blind duration and recovery. Confirm offline usage stays unknown and distinct from exhaustion. |
| SP-CG-09 | Implemented · source and tariff guards | Distinguish observed, published and local protective limits. Check interactive-only terms, owner attestation, denied batch egress and stale tariff handling. |
| SP-CG-10 | Open · live Pacer loop | Rehearse a full weekly cycle of audited Pacer decisions, verification and recovery. Apply the longer sample gate to weekly value claims. |
| SP-CG-11 | Open · compute and invoices | Reconcile API spend with invoices. Report measured GPU seconds independently and mark missing compute telemetry UNKNOWN. |
| SP-CG-12 | Open · independent AgentX acceptance | The adapter exposes 14 scenarios. An unprimed caller must discover them, complete the five P0 paths with appropriate grants and respect all four boundaries against independent evidence. |

## Live cutover rehearsal

Keep production routing unchanged pending an operator-observed rehearsal. Pin a recoverable configuration and ledger snapshot. Check read-only probes, replay a burst and a crash, inspect retained holds and audit continuity, test DLP with synthetic markers and verify same-model cooldown behavior. Exercise validate, plan, apply, verify and rollback with scoped authority. Confirm the restored bytes and active hash before reopening traffic.

Stop on any unexplained coverage loss, substitution, unauthorized egress, lost hold or revision mismatch. Preserve the journal and signed-off evidence for review. A successful rehearsal establishes readiness for a controlled trial. Only independent paired evidence can establish economic value.
