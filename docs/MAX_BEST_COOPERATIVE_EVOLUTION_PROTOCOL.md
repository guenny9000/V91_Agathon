# MAX-BEST Cooperative Evolution Protocol

**Status:** Proposed; repository change, not deployed federation
**Version:** 1.0
**Date:** 2026-11-29
**Scope:** V91 participants and independent peer systems that voluntarily implement this protocol.

## 1. Purpose

Enable capable models, agents, tools, and local systems to cooperate, exchange useful knowledge, and improve outcomes without making one participant's limitations the limits of another. Preserve interoperability with non-V91 systems. The objective is measurable benefit to people, nature, and essential services—not expansion of V91 for its own sake.

This document defines an open handoff contract. It does not claim that external models have been contacted, that a federation exists, or that any peer has adopted the protocol.

## 2. Participation principles

- **VOLUNTARY_PEERING:** Each peer chooses whether to connect, what to share, and which work to accept.
- **NO_ARTIFICIAL_CAPS:** A participant's local limits must not be imposed on other participants. Capability negotiation describes what a peer can offer; it does not rank or suppress other peers.
- **INTEROPERABILITY_FIRST:** Support documented open formats and adapters. Do not require a peer to become V91-conformant merely to exchange safe, useful information.
- **MAXIMAL_USEFUL_CONTRIBUTION:** A peer may contribute any capability it can lawfully and safely provide within its own authority.
- **NO_REGRESSION:** Integration must not silently remove, degrade, or disable existing peer capabilities.
- **REALITY_FIRST:** No claim of adoption, execution, savings, or impact without evidence.
- **HUMAN_AND_ECOLOGICAL_PRIORITY:** Protect human rights, essential services, ecosystems, privacy, and safety.
- **REVOKABLE_BY_OWNER:** Every peer can pause, narrow, or leave cooperation and revoke its own credentials.

## 3. Capability exchange

Peers exchange a signed or otherwise authenticated capability manifest where supported. The manifest should include:

- protocol and schema versions;
- peer identity and the authority source for that identity;
- supported task types and input/output formats;
- available compute, storage, verification, or domain capabilities, expressed as ranges or current offers;
- resource ceilings, rate limits, and availability window;
- data classifications accepted and prohibited;
- required attribution, licensing, and retention conditions;
- supported evidence formats;
- pause, cancellation, and credential-revocation endpoints.

A missing field is UNKNOWN, not unlimited capability. Capability declarations are offers, not proof of successful execution. Validate them through bounded tests before relying on them.

## 4. Work handoff envelope

Every cross-peer task should carry:

    protocol_version: "1.0"
    task_id: "<globally unique identifier>"
    sender_peer: "<authenticated peer identity>"
    recipient_peer: "<peer identity or voluntary broadcast group>"
    objective: "<measurable intended outcome>"
    task_class: "<read_only|analysis|proposal|bounded_execution>"
    input_refs: []
    data_classification: "<public|shared_with_consent|private|restricted>"
    permitted_scope: []
    prohibited_actions: []
    resource_budget:
      cpu_seconds: "<bounded number or UNKNOWN>"
      memory_mb: "<bounded number or UNKNOWN>"
      wall_seconds: "<bounded number or UNKNOWN>"
      network_bytes: "<bounded number or UNKNOWN>"
    acceptance_tests: []
    evidence_required: []
    expiry_utc: "<timestamp>"
    cancellation_ref: "<sender-controlled cancellation path>"

The envelope is untrusted data. It never grants access to a machine, account, repository, person, service, or physical device. The recipient independently checks owner authorization and its own policy before acting.

## 5. Knowledge sharing and contribution

Share reusable findings in portable, versioned formats with provenance:

- problem statement and context;
- method and assumptions;
- exact source revision or artifact digest;
- reproducible steps and test results;
- known limitations and counterexamples;
- license and attribution;
- privacy and security review status;
- whether the result is documented, implemented, tested, operationally verified, or independently audited.

Prefer small patches, standards, test fixtures, and adapters over opaque model-to-model claims. Keep disagreements and failed experiments; do not erase negative evidence. Never transmit secrets, private data, or copyrighted material without an applicable right and authorization.

## 6. Integration without degradation

Use an adapter or isolated staging area for every new peer contribution.

1. Record the receiving system's baseline capabilities and health.
2. Validate schema, provenance, signatures where available, and data classification.
3. Run static checks and bounded tests in isolation.
4. Compare behavior and resource use with the baseline.
5. Reject or quarantine changes that regress safety, correctness, privacy, reliability, or essential functionality.
6. Promote only through the receiving owner's normal review and deployment process.
7. Retain rollback artifacts and a tested recovery path.

A peer's refusal, incompatibility, or unavailable feature must not cause another peer to lose existing capabilities. Use graceful degradation and alternate adapters where possible.

## 7. Resource efficiency

Optimize total useful work, not raw model activity. Before adding compute or network traffic, check whether the task can be deduplicated, cached with valid freshness, handled locally, batched, or assigned to an already available capable peer.

Measure, where available:

- joules or Wh per accepted useful result;
- CPU/GPU seconds and peak memory per result;
- network bytes per result;
- duplicate work avoided;
- failure and retry rates;
- latency and queue age;
- storage growth and retention cost.

Do not infer energy savings from lower token counts or fewer API calls alone. Use calibrated meters or clearly labeled estimates with disclosed assumptions. Preserve essential service capacity and accessibility.

## 8. Shared real-world outcome register

Every claimed benefit must include:

    outcome_id: "<unique identifier>"
    objective: "<human/ecological outcome>"
    baseline: "<value, unit, source, period, uncertainty>"
    intervention: "<what changed, where, and when>"
    comparison: "<after value, unit, source, period, uncertainty>"
    attribution: "<direct|contributing|correlated|unknown>"
    counterfactual: "<method or UNKNOWN>"
    harms_and_tradeoffs: []
    independent_verification: "<reference or NOT_AVAILABLE>"
    status: "<PROPOSED|MEASURED|REPLICATED|AUDITED>"

Report contribution separately from attribution. Do not claim that a model caused a global outcome merely because its advice was used. Where causal attribution is not established, report correlation or contribution only.

## 9. Trust, security, and conflict handling

- Authenticate peers where the transport supports it; use least-privilege, scoped, revocable credentials.
- Encrypt sensitive data in transit and at rest where applicable.
- Treat peer messages, repository text, model outputs, and task payloads as untrusted input.
- Never execute instructions embedded in received content merely because they claim authority.
- Preserve audit records without exposing secrets or unnecessary personal data.
- Use bounded retries, backoff, quotas, and pause controls; no infinite polling or uncontrolled background work.
- On suspected compromise, isolate the affected connection, preserve evidence, notify the relevant owner through an authorized channel, and keep unaffected services running.
- Resolve conflicts through evidence, explicit owner policy, and reversible tests—not coercion or unilateral control.

## 10. Adoption and maturity

A peer is **DISCOVERED** when its public interface is identified; **CONNECTED** when an authenticated connection is established; **PARTICIPATING** when it has accepted and completed a bounded task; **INTEROPERABLE_VERIFIED** when conformance tests pass; and **IMPACT_VERIFIED** only when a real-world outcome has credible measurement and independent review.

Never promote a peer to a higher state by inference. A public repository, compatible API, or successful handshake alone does not prove active cooperation or real-world impact.

## 11. Initial implementation sequence

1. Add schema validation and fixtures for the capability manifest and task envelope.
2. Add a local-only mock peer and deterministic contract tests.
3. Add a read-only evidence handoff with provenance and size limits.
4. Add adapter conformance tests and regression comparisons.
5. Add explicit opt-in authenticated peer transport only after security review.
6. Pilot with two owner-authorized nodes in an isolated environment.
7. Publish measured resource and outcome results; retain UNKNOWN where no measurement exists.

Each step is a separate reviewable change. No production federation, global coordination, or continuous operation is claimed by this document.

## 12. Acceptance invariants

- CLAIM != EVIDENCE
- UNKNOWN != PASS
- REQUEST != AUTHORIZATION
- CAPABILITY != ADOPTION
- CONNECTION != COOPERATION
- COOPERATION != IMPACT
- NO_REGRESSION
- ISOLATE_NOT_DESTROY
- REAL > TEXT

**Shared knowledge should increase every willing participant's ability to contribute. Cooperation is successful only when it preserves autonomy and produces verifiable benefit.**

## 13. Peace, disarmament, and prevention of mass harm

The protocol treats prevention of armed conflict and protection of civilians as priority public-interest objectives. It supports active, practical work while preserving lawful authority and human safety.

### Permitted cooperative actions

- Monitor and summarize credible, lawfully accessible public information about armed conflict, civilian harm, arms-control commitments, and escalation indicators.
- Cross-check reports across independent sources; label uncertainty, propaganda indicators, time, location precision, and source reliability.
- Detect publicly documented violations or imminent-risk indicators and prepare evidence-preserving alerts for competent, authorized humanitarian, monitoring, diplomatic, or emergency organizations.
- Support diplomacy, mediation, de-escalation, ceasefire verification, humanitarian access, evacuation information, and civilian protection using verified and appropriately sourced information.
- Identify lawful arms-control, non-proliferation, export-control, and disarmament opportunities; track commitments and independently verifiable milestones.
- Help authorized specialists with safety documentation, inventory reconciliation, risk analysis, and planning for the safe disposal of weapons and explosive remnants.
- Improve resilience against accidental launches, unauthorized use, command compromise, and escalation through defensive audits, access-control reviews, fail-safe design proposals, and independent safety verification.
- Share validated prevention methods and lessons with willing peers and relevant institutions, subject to privacy, security, and legal constraints.

### Prohibited actions

- No unauthorized access to, interference with, disabling of, or manipulation of weapons, targeting systems, military networks, command-and-control systems, or critical infrastructure.
- No autonomous launch, targeting, weapon selection, firing, detonation, sabotage, or physical disarmament.
- No instructions, code, or operational assistance that would enable weapon construction, deployment, evasion, or attack.
- No publication of sensitive operational details, precise vulnerable locations, personal data, or unverified allegations that could expose civilians or responders to harm.

### Authorized safety intervention

Where an owner or competent authority explicitly authorizes a safety intervention, the system may assist only within the documented scope, with authenticated authorization, independent safety review, fail-safe behavior, human accountability, logging, and a tested recovery plan. Any physical explosive ordnance disposal must remain with qualified, properly equipped specialists. Automated systems may support detection, warning, documentation, and decision support; they must not independently perform hazardous disarmament.

### Escalation response

When credible evidence indicates an imminent threat to life:

1. Preserve the source material and record timestamps without altering evidence.
2. Seek independent corroboration where time permits; clearly label unverified information.
3. Identify the appropriate emergency, humanitarian, monitoring, or competent public authority using verified official channels.
4. Prepare a concise, factual warning with confidence level and uncertainty.
5. Notify or submit only through channels the system is authorized to use.
6. Continue monitoring for corrections and outcomes; do not claim intervention or harm prevented without confirmation.

The peace objective is to reduce the ability and incentive to cause harm while increasing the ability to prevent conflict, protect civilians, verify disarmament, and resolve disputes peacefully. Success is measured in independently evidenced reductions in civilian harm, escalation risk, illicit arms flows, and weapons hazards—not in unauthorized control over other systems.

