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
