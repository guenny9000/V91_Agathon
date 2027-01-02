# Agathon local task-cycle bridge

## Purpose

`src/v91/task_cycle.py` composes the existing signed peer-envelope,
`PeerRegistry`, and `PeerTransport` contracts into one caller-driven
task-offer → authorization → idempotency claim → local execution →
measurement → signed result → result-storage cycle.

It reuses the existing transport and peer-security modules. It adds no
second identity registry, message transport, evidence ledger, or policy
engine.

## Safety and boundaries

- A valid signed envelope is not authorization and is not execution.
- A task payload is data. It is never evaluated or executed as code.
- The local executor is injected by the operator and runs only after
  `authorize(task) is True` and an atomic `claim_task(peer_id, task_id)`
  returns True.
- The caller supplies durable sequence allocation, idempotency storage,
  audit storage, and result storage. A memory-only callback is suitable
  for tests, not restart-safe production.
- Missing measurements remain `UNKNOWN`; an executed task is not
  automatically a measured impact.
- Processing is one message per explicit `process_one()` call. No daemon,
  background worker, network socket, discovery, or production actuator is
  started.
- FileTransport can connect separate processes on one host. It does not
  prove physical multi-node or production operation.

## Minimal integration

Create one TaskCycle per local node. Give each node its own inbound and
outbound transport directories, signing key, peer registry and durable
sequence allocator. Register only the peer public keys and minimum scopes
needed for `task_offer` and `task_result`. The caller must implement
`claim_task` as an atomic durable reservation and `audit` / `on_result`
against the existing local ledger or evidence store.

## Evidence status

The tests use temporary directories, generated test keys, synthetic task
payloads and deterministic measurement fixtures. One full task/result
round-trip runs across two separate OS processes on one host using the
existing hash-chain ledger and persistent claim markers. This proves local
process-level composition and restart-safe idempotency callbacks, not real
hardware, real-world resource savings, physical multi-node operation, or
continuous production service.
