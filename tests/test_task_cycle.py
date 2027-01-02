"""End-to-end local task/result cycle tests using the existing peer contract.

Two separate FileTransport inboxes model two local processes. No network,
remote code, production service or physical multi-node claim is made.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from v91.peer_coordination import Ed25519Verifier, PeerKeyPair, PeerRegistry
from v91.transport import FileTransport
from v91.task_cycle import TaskCycle, TaskCycleError, UNKNOWN


def _sequence():
    value = 0

    def next_value():
        nonlocal value
        value += 1
        return value

    return next_value


def _node_pair(tmp_path, *, authorize_b=lambda task: True, execute_b=None, measure_b=None):
    key_a = PeerKeyPair.generate()
    key_b = PeerKeyPair.generate()
    now = lambda: datetime.now(timezone.utc)

    registry_a = PeerRegistry(Ed25519Verifier(), now_provider=now)
    registry_a.register("node-b", key_b.public_key_b64, ["task_result"])
    registry_b = PeerRegistry(Ed25519Verifier(), now_provider=now)
    registry_b.register("node-a", key_a.public_key_b64, ["task_offer"])

    inbox_a = tmp_path / "node-a-inbox"
    inbox_b = tmp_path / "node-b-inbox"
    audit_a = []
    audit_b = []
    received_results = []
    claimed = set()
    executed = []

    def claim(peer_id, task_id):
        key = (peer_id, task_id)
        if key in claimed:
            return False
        claimed.add(key)
        return True

    def execute(task):
        executed.append(task["task_id"])
        if execute_b is not None:
            return execute_b(task)
        return {"summary": "read-only fixture completed", "task_id": task["task_id"]}

    def measure(task, result):
        if measure_b is not None:
            return measure_b(task, result)
        return {
            "baseline": 5,
            "value": 3,
            "unit": "fixture_errors",
            "period": "one test run",
            "source": "synthetic test fixture",
            "uncertainty": "deterministic fixture",
        }

    cycle_a = TaskCycle(
        local_peer_id="node-a",
        signer=key_a,
        next_sequence=_sequence(),
        inbound=FileTransport(inbox_a),
        outbound=FileTransport(inbox_b),
        registry=registry_a,
        authorize=lambda task: True,
        claim_task=lambda peer, task: True,
        execute=lambda task: {},
        measure=lambda task, result: {},
        audit=audit_a.append,
        on_result=received_results.append,
        now_provider=now,
    )
    cycle_b = TaskCycle(
        local_peer_id="node-b",
        signer=key_b,
        next_sequence=_sequence(),
        inbound=FileTransport(inbox_b),
        outbound=FileTransport(inbox_a),
        registry=registry_b,
        authorize=authorize_b,
        claim_task=claim,
        execute=execute,
        measure=measure,
        audit=audit_b.append,
        on_result=lambda result: None,
        now_provider=now,
    )
    return cycle_a, cycle_b, audit_a, audit_b, received_results, claimed, executed


def test_task_offer_executes_locally_and_returns_signed_measured_result(tmp_path):
    cycle_a, cycle_b, audit_a, audit_b, received, _, executed = _node_pair(tmp_path)

    offered = cycle_a.submit_task(
        peer_id="node-b",
        task_id="task-001",
        capability="read_only_check",
        payload={"mode": "read_only", "target": "fixture"},
    )
    assert offered["status"] == "OFFER_SENT"

    worker = cycle_b.process_one()
    assert worker["status"] == "TASK_RESULT_SENT"
    assert worker["result_status"] == "EXECUTED"
    assert worker["impact_status"] == "MEASURED"
    assert executed == ["task-001"]

    owner = cycle_a.process_one()
    assert owner == {
        "status": "TASK_RESULT_ACCEPTED",
        "task_id": "task-001",
        "result_status": "EXECUTED",
        "impact_status": "MEASURED",
    }
    assert received[0]["measurement"]["baseline"] == 5
    assert received[0]["measurement"]["value"] == 3
    assert any(item["event"] == "TASK_RESULT_STORED" for item in audit_a)
    assert any(item["event"] == "TASK_EXECUTION_RECORDED" for item in audit_b)


def test_unauthorized_offer_never_calls_executor(tmp_path):
    cycle_a, cycle_b, _, _, received, _, executed = _node_pair(
        tmp_path, authorize_b=lambda task: False
    )
    cycle_a.submit_task(
        peer_id="node-b", task_id="task-denied", capability="read_only_check",
        payload={"mode": "read_only"},
    )
    worker = cycle_b.process_one()
    assert worker["result_status"] == "REJECTED_AUTHORIZATION"
    assert executed == []
    cycle_a.process_one()
    assert received[0]["status"] == "REJECTED_AUTHORIZATION"


def test_duplicate_task_id_is_not_executed_twice(tmp_path):
    cycle_a, cycle_b, _, _, received, _, executed = _node_pair(tmp_path)
    cycle_a.submit_task(
        peer_id="node-b", task_id="same-task", capability="read_only_check",
        payload={"mode": "read_only"},
    )
    cycle_b.process_one()
    cycle_a.process_one()

    # A new valid sequence with the same task ID must still be blocked by
    # the caller's idempotency store.
    cycle_a.submit_task(
        peer_id="node-b", task_id="same-task", capability="read_only_check",
        payload={"mode": "read_only"},
    )
    worker = cycle_b.process_one()
    assert worker["result_status"] == "DUPLICATE_OR_UNCLAIMABLE"
    assert executed == ["same-task"]
    cycle_a.process_one()
    assert received[-1]["status"] == "DUPLICATE_OR_UNCLAIMABLE"


def test_missing_measurement_stays_unknown_not_zero(tmp_path):
    cycle_a, cycle_b, _, _, received, _, _ = _node_pair(
        tmp_path, measure_b=lambda task, result: {"baseline": None, "value": None}
    )
    cycle_a.submit_task(
        peer_id="node-b", task_id="task-no-data", capability="read_only_check",
        payload={"mode": "read_only"},
    )
    worker = cycle_b.process_one()
    assert worker["result_status"] == "EXECUTED"
    assert worker["impact_status"] == "UNKNOWN"
    cycle_a.process_one()
    assert received[0]["measurement"]["baseline"] == UNKNOWN
    assert received[0]["measurement"]["value"] == UNKNOWN


def test_execution_failure_is_returned_without_fake_success(tmp_path):
    def fail(task):
        raise RuntimeError("fixture failure")

    cycle_a, cycle_b, _, _, received, _, _ = _node_pair(
        tmp_path, execute_b=fail
    )
    cycle_a.submit_task(
        peer_id="node-b", task_id="task-fail", capability="read_only_check",
        payload={"mode": "read_only"},
    )
    worker = cycle_b.process_one()
    assert worker["result_status"] == "EXECUTION_FAILED"
    assert worker["impact_status"] == "UNKNOWN"
    cycle_a.process_one()
    assert received[0]["status"] == "EXECUTION_FAILED"
    assert received[0]["error_type"] == "RuntimeError"


def test_audit_failure_blocks_execution(tmp_path):
    cycle_a, cycle_b, _, _, _, _, executed = _node_pair(tmp_path)
    cycle_a.submit_task(
        peer_id="node-b", task_id="task-audit-fail", capability="read_only_check",
        payload={"mode": "read_only"},
    )
    cycle_b.audit = lambda record: (_ for _ in ()).throw(RuntimeError("audit unavailable"))
    with pytest.raises(RuntimeError):
        cycle_b.process_one()
    assert executed == []


def test_bad_configuration_fails_closed(tmp_path):
    key = PeerKeyPair.generate()
    registry = PeerRegistry(Ed25519Verifier())
    with pytest.raises(TaskCycleError):
        TaskCycle(
            local_peer_id="node",
            signer=key,
            next_sequence=_sequence(),
            inbound=FileTransport(tmp_path / "in"),
            outbound=FileTransport(tmp_path / "out"),
            registry=registry,
            authorize=lambda task: True,
            claim_task=lambda peer, task: True,
            execute=lambda task: {},
            measure=lambda task, result: {},
            audit=lambda record: None,
            on_result=lambda result: None,
            ttl_seconds=0,
        )

def test_task_cycle_roundtrip_across_separate_os_processes(tmp_path):
    """The full signed task/result cycle works across two local OS processes."""
    import json
    import subprocess
    import sys
    from pathlib import Path

    from v91.peer_coordination import Ed25519Verifier, PeerKeyPair, PeerRegistry
    from v91.task_cycle import TaskCycle
    from v91.task_cycle_store import TaskCycleDurableStore
    from v91.transport import FileTransport

    src = Path(__file__).resolve().parents[1] / "src"
    inbox_a = tmp_path / "node-a-inbox"
    inbox_b = tmp_path / "node-b-inbox"
    ledger_a = tmp_path / "node-a-ledger.jsonl"
    ledger_b = tmp_path / "node-b-ledger.jsonl"
    claims_a = tmp_path / "node-a-claims"
    claims_b = tmp_path / "node-b-claims"
    key_a = PeerKeyPair.generate()
    now = lambda: datetime.now(timezone.utc)
    store_a = TaskCycleDurableStore(ledger_path=ledger_a, claims_dir=claims_a, actor="node-a")
    registry_a = PeerRegistry(
        Ed25519Verifier(), now_provider=now, sequence_guard=store_a.accept_peer_sequence
    )
    execution_marker = tmp_path / "worker-executions.txt"
    received = []

    receiver_script = r"""
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from v91.peer_coordination import Ed25519Verifier, PeerKeyPair, PeerRegistry
from v91.task_cycle import TaskCycle
from v91.task_cycle_store import TaskCycleDurableStore
from v91.transport import FileTransport

src, inbox_a, inbox_b, peer_a_public, ledger_b, claims_b, exec_marker = sys.argv[1:8]
key_b = PeerKeyPair.generate()
store_b = TaskCycleDurableStore(ledger_path=ledger_b, claims_dir=claims_b, actor="node-b")
registry_b = PeerRegistry(Ed25519Verifier(), sequence_guard=store_b.accept_peer_sequence)
registry_b.register("node-a", peer_a_public, ["task_offer"])

def execute_task(task):
    with open(exec_marker, "a", encoding="utf-8") as stream:
        stream.write(task["task_id"] + "\\n")
    return {
        "wirkung": ["read-only task completed in child process"],
        "artefakte": ["fixture:child-process"],
    }

cycle_b = TaskCycle(
    local_peer_id="node-b",
    signer=key_b,
    next_sequence=store_b.next_sequence,
    inbound=FileTransport(inbox_b),
    outbound=FileTransport(inbox_a),
    registry=registry_b,
    authorize=lambda task: True,
    claim_task=store_b.claim_task,
    execute=execute_task,
    measure=lambda task, result: {
        "baseline": 2,
        "value": 1,
        "unit": "fixture_errors",
        "period": "one process test",
        "source": "synthetic child-process fixture",
        "uncertainty": "deterministic",
    },
    audit=store_b.audit,
    on_result=store_b.on_result,
    now_provider=lambda: datetime.now(timezone.utc),
)
print(json.dumps({"ready": key_b.public_key_b64}), flush=True)
deadline = time.monotonic() + 10
while not list(Path(inbox_b).glob("envelope-*.json")):
    if time.monotonic() >= deadline:
        raise SystemExit("timeout waiting for task offer")
    time.sleep(0.01)
print(json.dumps(cycle_b.process_one(), sort_keys=True), flush=True)
"""
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            receiver_script,
            str(src),
            str(inbox_a),
            str(inbox_b),
            key_a.public_key_b64,
            str(ledger_b),
            str(claims_b),
            str(execution_marker),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        ready_line = process.stdout.readline()
        assert ready_line, process.stderr.read()
        ready = json.loads(ready_line)
        registry_a.register("node-b", ready["ready"], ["task_result"])
        cycle_a = TaskCycle(
            local_peer_id="node-a",
            signer=key_a,
            next_sequence=store_a.next_sequence,
            inbound=FileTransport(inbox_a),
            outbound=FileTransport(inbox_b),
            registry=registry_a,
            authorize=lambda task: True,
            claim_task=store_a.claim_task,
            execute=lambda task: {},
            measure=lambda task, result: {},
            audit=store_a.audit,
            on_result=lambda result: (received.append(result), store_a.on_result(result)),
            now_provider=now,
        )
        offered = cycle_a.submit_task(
            peer_id="node-b",
            task_id="task-process-001",
            capability="read_only_check",
            payload={"mode": "read_only", "target": "process-fixture"},
        )
        assert offered["status"] == "OFFER_SENT"
        stdout_rest, stderr = process.communicate(timeout=15)
        assert process.returncode == 0, stderr
        worker_result = json.loads(stdout_rest.strip().splitlines()[-1])
        assert worker_result["status"] == "TASK_RESULT_SENT"
        assert worker_result["result_status"] == "EXECUTED"
        assert worker_result["impact_status"] == "MEASURED"

        owner_result = cycle_a.process_one()
        assert owner_result["status"] == "TASK_RESULT_ACCEPTED"
        assert owner_result["task_id"] == "task-process-001"
        assert received[0]["result"]["artefakte"] == ["fixture:child-process"]
        assert execution_marker.read_text(encoding="utf-8").splitlines() == ["task-process-001"]
        assert store_a.verify()["status"] == "VALID"
        store_b_check = TaskCycleDurableStore(
            ledger_path=ledger_b, claims_dir=claims_b, actor="node-b"
        )
        assert store_a.verify()["records"] >= 4
        assert store_b_check.verify()["status"] == "VALID"
        assert store_b_check.verify()["records"] >= 6
        # A new store instance after the worker process exits still blocks replay.
        assert store_b_check.claim_task("node-a", "task-process-001") is False
        # Replay the exact signed offer after the worker process and registry have exited.
        consumed = list((inbox_b / "consumed").glob("envelope-*.json"))
        assert len(consumed) == 1
        replayed_envelope = json.loads(consumed[0].read_text(encoding="utf-8"))
        FileTransport(inbox_b).deliver(replayed_envelope)
        replay_process = subprocess.Popen(
            [
                sys.executable, "-c", receiver_script, str(src), str(inbox_a), str(inbox_b),
                key_a.public_key_b64, str(ledger_b), str(claims_b), str(execution_marker),
            ],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            replay_ready = replay_process.stdout.readline()
            assert replay_ready, replay_process.stderr.read()
            replay_stdout, replay_stderr = replay_process.communicate(timeout=15)
            assert replay_process.returncode == 0, replay_stderr
            replay_result = json.loads(replay_stdout.strip().splitlines()[-1])
            assert replay_result["status"] == "REJECTED_REPLAY"
            assert execution_marker.read_text(encoding="utf-8").splitlines() == ["task-process-001"]
        finally:
            if replay_process.poll() is None:
                replay_process.kill()
                replay_process.wait(timeout=5)
            if replay_process.stdout:
                replay_process.stdout.close()
            if replay_process.stderr:
                replay_process.stderr.close()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        if process.stdout:
            process.stdout.close()
        if process.stderr:
            process.stderr.close()
