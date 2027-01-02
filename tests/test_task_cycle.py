"""Tests for the bounded signed task handoff cycle."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from v91.peer_coordination import (
    Ed25519Verifier,
    InMemoryTransport,
    PeerCoordinationError,
    PeerKeyPair,
    PeerRegistry,
    build_envelope,
    sign_envelope,
)
from v91.task_cycle import TaskAgent, TaskCycleError


NOW = datetime(2027, 1, 2, 18, 0, tzinfo=timezone.utc)


def make_pair(*, authorize=True, handler=None, on_result=None):
    key_a = PeerKeyPair.generate()
    key_b = PeerKeyPair.generate()
    registry_a = PeerRegistry(Ed25519Verifier(), now_provider=lambda: NOW)
    registry_b = PeerRegistry(Ed25519Verifier(), now_provider=lambda: NOW)
    registry_a.register("agent-b", key_b.public_key_b64, ["task_result"])
    registry_b.register("agent-a", key_a.public_key_b64, ["task_offer"])
    inbox_a = InMemoryTransport()
    inbox_b = InMemoryTransport()
    counters = {}

    def sequence(peer_id, message_type):
        key = (peer_id, message_type)
        counters[key] = counters.get(key, 0) + 1
        return counters[key]

    def outbound_a(peer_id, envelope):
        assert peer_id == "agent-b"
        return inbox_b.deliver(envelope)

    def outbound_b(peer_id, envelope):
        assert peer_id == "agent-a"
        return inbox_a.deliver(envelope)

    events = []
    agent_a = TaskAgent(
        agent_id="agent-a", keypair=key_a, registry=registry_a,
        inbox=inbox_a, outbound=outbound_a, sequence_provider=sequence,
        authorize_task=lambda peer, capability, payload: True,
        handlers={}, audit=events.append, now_provider=lambda: NOW,
        on_result=on_result,
    )
    handler_map = {"summarize": handler or (lambda payload: {"summary": payload["text"]})}
    agent_b = TaskAgent(
        agent_id="agent-b", keypair=key_b, registry=registry_b,
        inbox=inbox_b, outbound=outbound_b, sequence_provider=sequence,
        authorize_task=lambda peer, capability, payload: authorize,
        handlers=handler_map, audit=events.append, now_provider=lambda: NOW,
    )
    return agent_a, agent_b, inbox_a, inbox_b, key_a, key_b, events


def test_signed_task_offer_executes_registered_handler_and_returns_result():
    observed = []
    agent_a, agent_b, *_rest = make_pair(
        on_result=lambda result: observed.append(result)
    )
    receipt = agent_a.offer_task(
        "agent-b", task_id="task-1", capability="summarize",
        payload={"text": "repair the existing module"},
    )
    assert receipt
    worker_result = agent_b.run_once()
    assert worker_result["status"] == "COMPLETED"
    coordinator_result = agent_a.run_once()
    assert coordinator_result == {
        "status": "RESULT_RECORDED", "task_id": "task-1",
        "result_status": "COMPLETED",
    }
    assert agent_a.results["task-1"]["result"] == {
        "summary": "repair the existing module"
    }
    assert observed[0]["peer_id"] == "agent-b"


def test_unauthorized_task_never_calls_handler():
    calls = []
    agent_a, agent_b, *_ = make_pair(
        authorize=False,
        handler=lambda payload: calls.append(payload) or {"done": True},
    )
    agent_a.offer_task(
        "agent-b", task_id="task-2", capability="summarize",
        payload={"text": "must not execute"},
    )
    result = agent_b.run_once()
    assert result["status"] == "REJECTED_AUTHORIZATION"
    assert calls == []
    agent_a.run_once()
    assert agent_a.results["task-2"]["status"] == "REJECTED_AUTHORIZATION"


def test_unknown_capability_never_executes_remote_code():
    agent_a, agent_b, *_ = make_pair()
    agent_a.offer_task(
        "agent-b", task_id="task-3", capability="remote_shell",
        payload={"command": "not executable"},
    )
    result = agent_b.run_once()
    assert result["status"] == "REJECTED_CAPABILITY"
    agent_a.run_once()
    assert agent_a.results["task-3"]["result"] == {}


def test_handler_failure_is_returned_as_data_not_hidden():
    agent_a, agent_b, *_ = make_pair(
        handler=lambda payload: (_ for _ in ()).throw(RuntimeError("private detail"))
    )
    agent_a.offer_task(
        "agent-b", task_id="task-4", capability="summarize",
        payload={"text": "fail"},
    )
    result = agent_b.run_once()
    assert result["status"] == "FAILED"
    agent_a.run_once()
    received = agent_a.results["task-4"]
    assert received["status"] == "FAILED"
    assert received["error_code"] == "RuntimeError"
    assert "private detail" not in str(received)


def test_result_from_wrong_peer_is_not_accepted():
    agent_a, agent_b, inbox_a, *_ = make_pair()
    envelope = build_envelope(
        type="task_result", peer_id="agent-b", seq=1,
        issued_at=NOW.isoformat(),
        expires_at="2027-01-02T18:05:00+00:00",
        scopes=["task_result"],
        body='{"result":{},"status":"COMPLETED","task_id":"not-pending"}',
    )
    key_b = _[1] if False else None
    # A valid registered peer may still not complete an unrequested task.
    _, _, _, _, _, key_b, _events = make_pair()
    signed = sign_envelope(envelope, key_b.sign)
    inbox_a.deliver(signed)
    result = agent_a.run_once()
    assert result["status"] == "REJECTED_UNMATCHED_RESULT"
    assert agent_a.results == {}


def test_non_json_payload_and_duplicate_task_are_rejected():
    agent_a, *_ = make_pair()
    with pytest.raises(TaskCycleError):
        agent_a.offer_task(
            "agent-b", task_id="bad", capability="summarize",
            payload={"value": float("nan")},
        )
    agent_a.offer_task(
        "agent-b", task_id="duplicate", capability="summarize",
        payload={"text": "one"},
    )
    with pytest.raises(TaskCycleError, match="already pending"):
        agent_a.offer_task(
            "agent-b", task_id="duplicate", capability="summarize",
            payload={"text": "two"},
        )


def test_missing_inbox_message_is_not_fabricated():
    agent_a, *_ = make_pair()
    with pytest.raises(PeerCoordinationError, match="no envelope"):
        agent_a.run_once()
