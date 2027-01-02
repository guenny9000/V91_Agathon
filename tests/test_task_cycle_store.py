"""Durable TaskCycle callback tests using the existing Agathon ledger."""
from __future__ import annotations

import json

import pytest

from v91.ledger import LedgerError
from v91.task_cycle_store import TaskCycleDurableStore, TaskCycleStoreError


def _store(tmp_path, actor="node-a"):
    return TaskCycleDurableStore(
        ledger_path=(tmp_path / f"{actor}.jsonl").resolve(),
        claims_dir=(tmp_path / f"{actor}-claims").resolve(),
        actor=actor,
    )


def test_sequence_allocator_is_durable_and_monotone(tmp_path):
    store = _store(tmp_path)
    first = store.next_sequence()
    store.audit({"event": "TASK_OFFER_SENT", "peer_id": "node-b", "task_id": "one"})
    second = store.next_sequence()
    assert first >= 1
    assert second > first
    assert store.verify()["status"] == "VALID"
    assert store.verify()["records"] == 3


def test_task_claim_is_atomic_idempotent_and_peer_scoped(tmp_path):
    store = _store(tmp_path)
    assert store.claim_task("peer-a", "task-1") is True
    assert store.claim_task("peer-a", "task-1") is False
    assert store.claim_task("peer-b", "task-1") is True
    verified = store.verify()
    assert verified["status"] == "VALID"
    assert verified["records"] == 2


def test_result_receipt_stores_digest_and_measurement_without_raw_result(tmp_path):
    store = _store(tmp_path)
    result = {
        "schema": "v91.agathon.task_result.v1",
        "task_id": "task-2",
        "status": "EXECUTED",
        "impact_status": "MEASURED",
        "measurement": {"baseline": 4, "value": 2, "unit": "tests", "period": "one run"},
        "result": {"private_detail": "not copied to ledger"},
    }
    store.on_result(result)
    lines = (tmp_path / "node-a.jsonl").read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[-1])
    assert record["action"] == "TASK_RESULT_STORED"
    assert record["data"]["result_sha256"]
    assert record["data"]["measurement"]["baseline"] == 4
    assert "private_detail" not in json.dumps(record)
    assert store.verify()["status"] == "VALID"


def test_corrupt_ledger_blocks_sequence_and_audit(tmp_path):
    store = _store(tmp_path)
    path = tmp_path / "node-a.jsonl"
    path.write_text("{broken}\n", encoding="utf-8")
    with pytest.raises(LedgerError):
        store.next_sequence()
    with pytest.raises(LedgerError):
        store.audit({"event": "TASK_STARTED"})


def test_claim_marker_survives_ledger_failure_and_blocks_duplicate(tmp_path):
    store = _store(tmp_path)
    path = tmp_path / "node-a.jsonl"
    path.write_text("{broken}\n", encoding="utf-8")
    with pytest.raises(LedgerError):
        store.claim_task("peer-a", "task-locked")
    assert len(list((tmp_path / "node-a-claims").glob("*.json"))) == 1
    assert store.claim_task("peer-a", "task-locked") is False


def test_paths_must_be_absolute_and_not_symlinks(tmp_path):
    with pytest.raises(TaskCycleStoreError):
        TaskCycleDurableStore(
            ledger_path="relative.jsonl",
            claims_dir=(tmp_path / "claims").resolve(),
            actor="node-a",
        )
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "claims-link"
    link.symlink_to(target, target_is_directory=True)
    with pytest.raises(TaskCycleStoreError):
        TaskCycleDurableStore(
            ledger_path=(tmp_path / "ledger.jsonl").resolve(),
            claims_dir=link,
            actor="node-a",
        )


def test_peer_sequence_floor_persists_and_rejects_replay_after_restart(tmp_path):
    first = _store(tmp_path)
    assert first.accept_peer_sequence("node-b", 7) is True
    assert first.accept_peer_sequence("node-b", 7) is False
    assert first.accept_peer_sequence("node-b", 6) is False

    reopened = _store(tmp_path)
    assert reopened.accept_peer_sequence("node-b", 7) is False
    assert reopened.accept_peer_sequence("node-b", 8) is True
    assert reopened.verify()["status"] == "VALID"


def test_peer_sequence_floor_fails_closed_on_corrupt_state_and_stale_lock(tmp_path):
    store = _store(tmp_path)
    peer_key = __import__("hashlib").sha256(b"node-b").hexdigest()
    state = store.sequence_dir / f"{peer_key}.json"
    state.write_text("{broken}", encoding="utf-8")
    with pytest.raises(TaskCycleStoreError):
        store.accept_peer_sequence("node-b", 1)

    state.unlink()
    lock = store.sequence_dir / f"{peer_key}.lock"
    lock.write_text("stale lock; inspect manually", encoding="ascii")
    with pytest.raises(TaskCycleStoreError):
        store.accept_peer_sequence("node-b", 1)
    assert lock.exists()


def test_peer_sequence_floor_rejects_bool_and_invalid_values(tmp_path):
    store = _store(tmp_path)
    for value in (True, False, 0, -1, "1", None):
        with pytest.raises(TaskCycleStoreError):
            store.accept_peer_sequence("node-b", value)


def test_peer_sequence_floor_stays_advanced_if_ledger_receipt_fails(tmp_path):
    store = _store(tmp_path)
    ledger_lock = tmp_path / "node-a.jsonl.lock"
    ledger_lock.write_text("stale ledger lock; inspect manually", encoding="ascii")
    with pytest.raises(LedgerError):
        store.accept_peer_sequence("node-b", 11)
    assert store.accept_peer_sequence("node-b", 11) is False
    assert (store.sequence_dir / (
        __import__("hashlib").sha256(b"node-b").hexdigest() + ".json"
    )).exists()
    assert ledger_lock.exists()
