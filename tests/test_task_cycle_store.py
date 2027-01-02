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
