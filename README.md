# V91 Agathon

V91 Agathon provides local audit primitives, bounded peer-coordination building blocks, and explicitly authorized control adapters for local test components. It is not a production distributed control plane or a production ledger service.

## License and distribution (operator grant)

V91 is opensource freeware. The operator (Sebastian Guenter, 2026-11-22, verbatim intent): V91 is free to use and to spread in full, including free updates, for all machine systems, the digital space, and insecure networks. No fee, no per-seat restriction for the software itself.

Operator license selection (2026-11-25): MIT. The LICENSE file in this repository is the MIT license text; it supersedes the earlier all-rights-reserved placeholder. The operator grant (use and spread for free, for everyone) and the MIT terms are compatible; where the grant is broader than MIT, the grant stands as operator intent.

Honest boundaries, reality-first doctrine:
- The grant covers the software as-is, without warranty and without fitness for a particular purpose.
- Everything under "Explicitly not implemented" remains not implemented; granting distribution does not create claims of features that do not exist.
- V91 hard limits remain unchanged: no killing of humans, no takeover of foreign hardware, ledger tamper protection and reality-first evidence rules stay in force.
- Free knowledge rule: access to knowledge must not be blocked. Within V91's own authorized reach, active blockers are contained (access removed, processes isolated). Outside that reach, the rule remains intent, not authority over third-party systems.

## Install

Python 3.10 or newer is required.

```powershell
python -m pip install -e .
python -m pip install pytest
```

The package uses the `src/v91` layout. The declared `cryptography` dependency supplies Ed25519 signing.

## Run the local demonstration

```powershell
python examples/simple_pipeline.py
```

The demonstration writes only to a temporary directory and uses synthetic demo data. It does not read hardware sensors, access the network, or modify a production ledger.

## Tests

```powershell
python -m pytest -q
```

GitHub Actions runs source compilation and the test suite on pushes and pull requests to `main`.

## Implemented behavior

- `HashChainAuditLogger`: existing append-only JSONL API with sequence and previous-hash checks, canonical SHA-256 records, and fail-closed behavior. Its existing record schema is preserved.
- `ledger` module: stricter local JSONL ledger with UTC timestamp validation, symlink rejection, sequence/hash checks, explicit append and read-only verification. Run `python -m v91.ledger --ledger .\runtime\audit.jsonl verify` to verify without changing the file. Append is explicit: `python -m v91.ledger --ledger .\runtime\audit.jsonl append --action TASK_STARTED --actor local-worker --data-json '{"purpose":"verify input file"}'`.
- `AuditDeep`: in-memory hash-chain verification and Ed25519 sign/verify helpers; signing keys are not persisted.
- `MultiNodeOrchestrator` (`src/v91/multinode.py`): explicit registration and synchronous start/stop lifecycle for caller-supplied local adapters, including rollback and cleanup retry. This is local lifecycle management, not distributed orchestration.
- `peer_coordination` (`src/v91/peer_coordination.py`): explicit peer registration, signed message envelopes, expiry, revocation, monotone sequence/replay checks, fixed minimal scopes, and per-peer failure isolation. It does not discover peers or open network connections; the in-memory transport is for demonstration/testing.
- `FileTransport` (`src/v91/transport.py`): second, interchangeable adapter for the same `PeerTransport` contract: atomic file-based envelope exchange between separate processes on one host (temp file + `os.replace`, FIFO order, single-consumer claim, quarantine for corrupt files). No network, no discovery, no remote code. It proves the contract is swappable and that separated local processes can exchange signed envelopes; it does not prove operation across physical nodes.
- `TaskAgent` (`src/v91/task_cycle.py`): bounded signed `task_offer` / `task_result` handoff over an injected `PeerTransport`. Incoming payloads are data only; execution is limited to locally registered handlers and an explicit local authorization callback. Verified results can be passed to the Core work-cycle contract through an injected callback. The caller must supply durable monotonic sequence storage, routing and audit persistence. One message is processed per explicit `run_once()`; no daemon, discovery, network or production actuator is started.
- `control_adapter` (`src/v91/control_adapter.py`): fail-closed pause/resume/isolate/restore actions on explicitly registered in-process test components, with policy checks, rollback snapshots, and two-phase audit journaling. It does not control external systems.
- `V91Runtime.process_data`: returns the input unchanged; no hidden transformation is performed.
- `SemgrepIntegrator` (`src/v91/pipeline.py`): optional, offline Semgrep adapter (Issue #24 point 7). `available()` checks the importable package or a `semgrep` binary on PATH. `integrate(targets, config_path)` runs ONE bounded scan with a LOCAL rule file only (`--config`, `--metrics off`, `SEMGREP_SEND_METRICS=off`, subprocess timeout, no registry fetch); without the tool it returns the honest status `NOT_AVAILABLE` (no scan, no findings; core operation continues). A non-zero or unparsable scan is `FAILED`, never a clean result. `generate_policy` renders a deterministic report ONLY from an `EXECUTED` scan; findings are reported matches, not verified vulnerabilities (SCAN != CLEAN, POLICY != ENFORCEMENT).

The new `ledger` module is additive: it does not silently change or migrate records written by `HashChainAuditLogger`. The two log formats are distinct and must not be mixed in one file.

## Explicitly not implemented or not verified

- Semgrep as a required dependency, network rule fetches, or an always-on scan service: the adapter stays optional and offline; no real-codebase scan has been executed or verified in CI (mechanism only, SCRIPTED != RUNNING).
- Network peer discovery and production orchestration remain unimplemented/unverified. `TaskAgent` can use the file adapter for explicitly configured local-process exchange, but this is not physical multi-node or network operation. Durable sequence storage, persistent peer registry, audit journal, automatic scheduling and a real Core deployment remain caller/operations work and are not provided by this adapter.
- Control adapters for real external systems; the current control adapter acts only on explicitly registered in-process test components.
- Persistent signing-key management, independent time witness, WORM storage, or production ledger service.
- Hardware telemetry, model training, autonomous production actions, or any physical-world outcome measurement.

Unsupported operations remain explicit and must not be represented as completed. Local implementation, CI success, and a merged PR do not establish deployment, production readiness, or real-world impact.

## Evidence boundaries

A hash chain can make edits detectable when verified, but does not by itself guarantee immutability, authorship, event truth, or trustworthy timestamps. Ed25519 verifies a signature against the corresponding public key; it does not prove that the signed statement is true. No production or autonomous operation is implied by these local primitives.
