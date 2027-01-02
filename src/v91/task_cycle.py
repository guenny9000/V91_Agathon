"""Bounded signed task handoff for autonomous, locally governed agents.

This module closes one narrow gap between the existing peer transport and
registered local work handlers. It reuses PeerRegistry, PeerKeyPair and the
PeerTransport contract; it creates no second identity, ledger or policy
system.

A received task is data, never code. It is executed only by a handler that
the receiving operator registered locally and only when the injected local
authorization policy explicitly allows that capability. No network,
discovery, daemon, remote shell or production actuator is provided.

The caller supplies a sequence provider backed by its chosen durable store.
The caller also supplies the audit writer and may bridge verified results
into the Core work-cycle contract through on_result. Missing dependencies
fail closed; this module does not invent persistence or authority.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping

from .peer_coordination import (
    MAX_BODY_CHARS,
    PeerCoordinationError,
    PeerKeyPair,
    PeerRegistry,
    PeerTransport,
    build_envelope,
    sign_envelope,
)

TASK_OFFER = "task_offer"
TASK_RESULT = "task_result"
RESULT_STATUSES = frozenset(
    {"COMPLETED", "FAILED", "REJECTED_AUTHORIZATION", "REJECTED_CAPABILITY"}
)


class TaskCycleError(RuntimeError):
    """Invalid task-cycle configuration or malformed task data."""


def _json_body(value: dict[str, Any]) -> str:
    try:
        body = json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise TaskCycleError("task payload must be finite JSON data") from exc
    if len(body) > MAX_BODY_CHARS:
        raise TaskCycleError(f"task body exceeds {MAX_BODY_CHARS} characters")
    return body


def _parse_body(envelope: Mapping[str, Any]) -> dict[str, Any]:
    try:
        value = json.loads(envelope["body"])
    except (KeyError, TypeError, ValueError) as exc:
        raise TaskCycleError("message body is not valid JSON") from exc
    if not isinstance(value, dict):
        raise TaskCycleError("message body must be a JSON object")
    return value


class TaskAgent:
    """One explicitly configured task endpoint.

    outbound(peer_id, envelope) must route the unchanged signed envelope to
    that peer's transport. sequence_provider(peer_id, message_type) must
    return a strictly increasing positive integer from durable local state.
    Neither callback is implemented by this class, so persistence and
    routing remain owned by their existing adapters.
    """

    def __init__(
        self,
        *,
        agent_id: str,
        keypair: PeerKeyPair,
        registry: PeerRegistry,
        inbox: PeerTransport,
        outbound: Callable[[str, dict[str, Any]], str],
        sequence_provider: Callable[[str, str], int],
        authorize_task: Callable[[str, str, dict[str, Any]], bool],
        handlers: Mapping[str, Callable[[dict[str, Any]], dict[str, Any]]],
        audit: Callable[[dict[str, Any]], None],
        on_result: Callable[[dict[str, Any]], None] | None = None,
        now_provider: Callable[[], datetime] | None = None,
        ttl_seconds: int = 300,
    ) -> None:
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise TaskCycleError("agent_id must be non-empty")
        if not isinstance(keypair, PeerKeyPair):
            raise TaskCycleError("an Ed25519 PeerKeyPair is required")
        if not isinstance(registry, PeerRegistry):
            raise TaskCycleError("a PeerRegistry is required")
        for name, callback in (
            ("outbound", outbound),
            ("sequence_provider", sequence_provider),
            ("authorize_task", authorize_task),
            ("audit", audit),
        ):
            if not callable(callback):
                raise TaskCycleError(f"{name} callback is required")
        if not isinstance(handlers, Mapping):
            raise TaskCycleError("handlers must be a capability mapping")
        for capability, handler in handlers.items():
            if not isinstance(capability, str) or not capability.strip() or not callable(handler):
                raise TaskCycleError("each handler needs a non-empty capability and callable")
        if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 3600:
            raise TaskCycleError("ttl_seconds must be an integer from 1 to 3600")
        self.agent_id = agent_id.strip()
        self._keypair = keypair
        self._registry = registry
        self._inbox = inbox
        self._outbound = outbound
        self._sequence = sequence_provider
        self._authorize = authorize_task
        self._handlers = dict(handlers)
        self._audit = audit
        self._on_result = on_result
        self._now = now_provider or (lambda: datetime.now(timezone.utc))
        self._ttl = ttl_seconds
        self._pending: dict[str, str] = {}
        self.results: dict[str, dict[str, Any]] = {}

    def _send(self, peer_id: str, message_type: str, body: dict[str, Any]) -> str:
        if not isinstance(peer_id, str) or not peer_id.strip():
            raise TaskCycleError("peer_id must be non-empty")
        now = self._now()
        if not isinstance(now, datetime) or now.tzinfo is None:
            raise TaskCycleError("now_provider must return a timezone-aware datetime")
        now = now.astimezone(timezone.utc)
        seq = self._sequence(peer_id, message_type)
        if type(seq) is not int or seq < 1:
            raise TaskCycleError("sequence_provider must return a positive integer")
        envelope = build_envelope(
            type=message_type,
            peer_id=self.agent_id,
            seq=seq,
            issued_at=now.isoformat(),
            expires_at=(now + timedelta(seconds=self._ttl)).isoformat(),
            scopes=[message_type],
            body=_json_body(body),
        )
        signed = sign_envelope(envelope, self._keypair.sign)
        receipt = self._outbound(peer_id, signed)
        if not isinstance(receipt, str) or not receipt:
            raise TaskCycleError("outbound transport returned no receipt")
        return receipt

    def offer_task(
        self, peer_id: str, *, task_id: str, capability: str,
        payload: dict[str, Any],
    ) -> str:
        """Offer data to a peer; no remote code or authority is transmitted."""
        if not isinstance(task_id, str) or not task_id.strip() or len(task_id) > 128:
            raise TaskCycleError("task_id must be non-empty and at most 128 characters")
        if not isinstance(capability, str) or not capability.strip() or len(capability) > 64:
            raise TaskCycleError("capability must be non-empty and at most 64 characters")
        if not isinstance(payload, dict):
            raise TaskCycleError("payload must be a JSON object")
        if task_id in self._pending:
            raise TaskCycleError("task_id is already pending")
        body = {"task_id": task_id, "capability": capability, "payload": payload}
        _json_body(body)
        self._audit({
            "event": "TASK_OFFERED", "agent_id": self.agent_id,
            "peer_id": peer_id, "task_id": task_id, "capability": capability,
        })
        self._pending[task_id] = peer_id
        try:
            return self._send(peer_id, TASK_OFFER, body)
        except Exception:
            self._pending.pop(task_id, None)
            raise

    def run_once(self) -> dict[str, Any]:
        """Receive and process at most one message; caller controls scheduling."""
        envelope = self._inbox.receive()
        verdict = self._registry.verify(envelope)
        if not verdict.accepted:
            outcome = {
                "status": "REJECTED_MESSAGE", "peer_id": verdict.peer_id,
                "reason": verdict.reason, "message_status": verdict.status,
            }
            self._audit({"event": "TASK_MESSAGE_REJECTED", **outcome})
            return outcome
        message_type = envelope.get("type")
        if message_type == TASK_OFFER:
            return self._handle_offer(envelope)
        if message_type == TASK_RESULT:
            return self._handle_result(envelope)
        outcome = {"status": "IGNORED_TYPE", "peer_id": envelope.get("peer_id")}
        self._audit({"event": "TASK_MESSAGE_IGNORED", **outcome})
        return outcome

    def _handle_offer(self, envelope: dict[str, Any]) -> dict[str, Any]:
        peer_id = envelope["peer_id"]
        body = _parse_body(envelope)
        if set(body) != {"task_id", "capability", "payload"}:
            raise TaskCycleError("task_offer fields do not match the contract")
        task_id, capability, payload = (
            body["task_id"], body["capability"], body["payload"]
        )
        if (
            not isinstance(task_id, str) or not task_id.strip() or len(task_id) > 128
            or not isinstance(capability, str) or not capability.strip()
            or not isinstance(payload, dict)
        ):
            raise TaskCycleError("task_offer contains invalid fields")
        self._audit({
            "event": "TASK_OFFER_RECEIVED", "agent_id": self.agent_id,
            "peer_id": peer_id, "task_id": task_id, "capability": capability,
        })
        status = "COMPLETED"
        result: dict[str, Any] = {}
        error_code = None
        handler = self._handlers.get(capability)
        if handler is None:
            status = "REJECTED_CAPABILITY"
        else:
            try:
                authorized = self._authorize(peer_id, capability, payload)
            except Exception as exc:
                authorized = False
                status = "REJECTED_AUTHORIZATION"
                error_code = type(exc).__name__
            if status == "COMPLETED" and authorized is not True:
                status = "REJECTED_AUTHORIZATION"
            if status == "COMPLETED":
                try:
                    value = handler(dict(payload))
                    if not isinstance(value, dict):
                        raise TaskCycleError("handler result must be a JSON object")
                    _json_body(value)
                    result = value
                except Exception as exc:
                    status = "FAILED"
                    error_code = type(exc).__name__
        response = {"task_id": task_id, "status": status, "result": result}
        if error_code:
            response["error_code"] = error_code
        self._audit({
            "event": "TASK_EXECUTION_FINISHED", "agent_id": self.agent_id,
            "peer_id": peer_id, "task_id": task_id, "status": status,
        })
        receipt = self._send(peer_id, TASK_RESULT, response)
        return {"status": status, "task_id": task_id, "receipt": receipt}

    def _handle_result(self, envelope: dict[str, Any]) -> dict[str, Any]:
        peer_id = envelope["peer_id"]
        body = _parse_body(envelope)
        allowed = {"task_id", "status", "result"}
        if set(body) not in (allowed, allowed | {"error_code"}):
            raise TaskCycleError("task_result fields do not match the contract")
        task_id, status, result = body["task_id"], body["status"], body["result"]
        if (
            not isinstance(task_id, str) or not isinstance(status, str) or status not in RESULT_STATUSES
            or not isinstance(result, dict)
            or self._pending.get(task_id) != peer_id
        ):
            outcome = {"status": "REJECTED_UNMATCHED_RESULT", "peer_id": peer_id}
            self._audit({"event": "TASK_RESULT_REJECTED", **outcome})
            return outcome
        accepted = dict(body)
        accepted["peer_id"] = peer_id
        self._audit({
            "event": "TASK_RESULT_RECEIVED", "agent_id": self.agent_id,
            "peer_id": peer_id, "task_id": task_id, "status": status,
        })
        if self._on_result is not None:
            self._on_result(accepted)
        self.results[task_id] = accepted
        self._pending.pop(task_id, None)
        return {"status": "RESULT_RECORDED", "task_id": task_id, "result_status": status}


__all__ = ["TaskAgent", "TaskCycleError", "TASK_OFFER", "TASK_RESULT"]
