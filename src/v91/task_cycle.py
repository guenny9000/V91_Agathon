"""Caller-driven local task/result cycle over the existing peer contract.

This module composes the existing PeerRegistry, signed envelopes and
PeerTransport adapters. It does not open sockets, discover peers, run a
daemon, or execute code supplied by a message. Work can only be performed
by a locally injected callback after an explicit authorization callback
and an atomic idempotency claim.

Honest limits:
- ACCEPTED != AUTHORIZED != EXECUTED != MEASURED.
- The task payload is data only; the local executor decides what it means.
- The caller supplies durable sequence allocation, task-id claims, audit
  storage and result storage. This module does not invent persistence.
- FileTransport can join separate processes on one host; it does not prove
  physical multi-node or production operation.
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

TASK_OFFER_SCHEMA = "v91.agathon.task_offer.v1"
TASK_RESULT_SCHEMA = "v91.agathon.task_result.v1"
UNKNOWN = "UNKNOWN"
MEASUREMENT_FIELDS = ("baseline", "value", "unit", "period", "source", "uncertainty")


class TaskCycleError(ValueError):
    """Invalid local task-cycle configuration or message."""


def _json_body(value: Mapping[str, Any]) -> str:
    try:
        body = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise TaskCycleError("task message is not finite JSON data") from exc
    if len(body) > MAX_BODY_CHARS:
        raise TaskCycleError(f"task message exceeds {MAX_BODY_CHARS} characters")
    return body


def _is_unknown(value: Any) -> bool:
    return value is None or value == UNKNOWN or value == ""


def _normalise_measurement(value: Any) -> tuple[dict[str, Any], str]:
    if not isinstance(value, Mapping):
        value = {}
    measurement = {
        field: UNKNOWN if _is_unknown(value.get(field, UNKNOWN)) else value[field]
        for field in MEASUREMENT_FIELDS
    }
    status = "UNKNOWN" if any(_is_unknown(measurement[field]) for field in MEASUREMENT_FIELDS) else "MEASURED"
    return measurement, status


class TaskCycle:
    """One explicitly configured local worker/return endpoint.

    Each node gets its own inbound and outbound PeerTransport, registry,
    signing key and durable sequence allocator. The receiver verifies the
    peer envelope before any callback is considered.
    """

    def __init__(
        self,
        *,
        local_peer_id: str,
        signer: PeerKeyPair,
        next_sequence: Callable[[], int],
        inbound: PeerTransport,
        outbound: PeerTransport,
        registry: PeerRegistry,
        authorize: Callable[[Mapping[str, Any]], bool],
        claim_task: Callable[[str, str], bool],
        execute: Callable[[Mapping[str, Any]], Mapping[str, Any]],
        measure: Callable[[Mapping[str, Any], Mapping[str, Any]], Mapping[str, Any]],
        audit: Callable[[Mapping[str, Any]], None],
        on_result: Callable[[Mapping[str, Any]], None],
        now_provider: Callable[[], datetime] | None = None,
        ttl_seconds: int = 300,
    ) -> None:
        if not isinstance(local_peer_id, str) or not local_peer_id.strip():
            raise TaskCycleError("local_peer_id must be non-empty")
        if not isinstance(signer, PeerKeyPair):
            raise TaskCycleError("signer must be a PeerKeyPair")
        for name, callback in (
            ("next_sequence", next_sequence),
            ("authorize", authorize),
            ("claim_task", claim_task),
            ("execute", execute),
            ("measure", measure),
            ("audit", audit),
            ("on_result", on_result),
        ):
            if not callable(callback):
                raise TaskCycleError(f"{name} callback is required")
        if not isinstance(ttl_seconds, int) or isinstance(ttl_seconds, bool) or not 1 <= ttl_seconds <= 3600:
            raise TaskCycleError("ttl_seconds must be an integer from 1 to 3600")
        self.local_peer_id = local_peer_id.strip()
        self.signer = signer
        self.next_sequence = next_sequence
        self.inbound = inbound
        self.outbound = outbound
        self.registry = registry
        self.authorize = authorize
        self.claim_task = claim_task
        self.execute = execute
        self.measure = measure
        self.audit = audit
        self.on_result = on_result
        self.now_provider = now_provider or (lambda: datetime.now(timezone.utc))
        self.ttl_seconds = ttl_seconds

    def _now(self) -> datetime:
        value = self.now_provider()
        if not isinstance(value, datetime) or value.tzinfo is None:
            raise TaskCycleError("clock must return a timezone-aware datetime")
        return value.astimezone(timezone.utc)

    def _next_seq(self) -> int:
        value = self.next_sequence()
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise TaskCycleError("sequence allocator must return an integer >= 1")
        return value

    def _signed_envelope(self, message_type: str, scope: str, body: Mapping[str, Any]) -> dict[str, Any]:
        now = self._now()
        envelope = build_envelope(
            type=message_type,
            peer_id=self.local_peer_id,
            seq=self._next_seq(),
            issued_at=now.isoformat(),
            expires_at=(now + timedelta(seconds=self.ttl_seconds)).isoformat(),
            scopes=[scope],
            body=_json_body(body),
        )
        return sign_envelope(envelope, self.signer.sign)

    def _audit(self, event: str, *, peer_id: str, task_id: str, **fields: Any) -> None:
        record = {
            "event": event,
            "peer_id": peer_id,
            "task_id": task_id,
            "at": self._now().isoformat(),
            **fields,
        }
        # A broken audit sink blocks the next side effect.
        self.audit(record)

    def submit_task(
        self,
        *,
        peer_id: str,
        task_id: str,
        capability: str,
        payload: Mapping[str, Any],
    ) -> dict[str, str]:
        """Send a bounded task offer. Sending an offer grants no authority."""
        for name, value in (("peer_id", peer_id), ("task_id", task_id), ("capability", capability)):
            if not isinstance(value, str) or not value.strip():
                raise TaskCycleError(f"{name} must be non-empty")
        if not isinstance(payload, Mapping):
            raise TaskCycleError("payload must be a mapping")
        body = {
            "schema": TASK_OFFER_SCHEMA,
            "recipient_peer_id": peer_id.strip(),
            "task_id": task_id.strip(),
            "capability": capability.strip(),
            "payload": dict(payload),
        }
        envelope = self._signed_envelope("task_offer", "task_offer", body)
        self._audit("TASK_OFFER_PREPARED", peer_id=peer_id.strip(), task_id=task_id.strip())
        receipt = self.outbound.deliver(envelope)
        self._audit("TASK_OFFER_SENT", peer_id=peer_id.strip(), task_id=task_id.strip(), receipt=receipt)
        return {"status": "OFFER_SENT", "receipt": receipt, "task_id": task_id.strip()}

    def process_one(self) -> dict[str, Any]:
        """Process one verified message; no background loop is started."""
        envelope = self.inbound.receive()
        verdict = self.registry.verify(envelope)
        peer_id = envelope.get("peer_id", "") if isinstance(envelope, dict) else ""
        if not verdict.accepted:
            self._audit(
                "MESSAGE_REJECTED",
                peer_id=peer_id,
                task_id="",
                verdict=verdict.status,
                reason=verdict.reason,
            )
            return {"status": verdict.status, "peer_id": peer_id, "reason": verdict.reason}

        try:
            body = json.loads(envelope["body"])
        except (KeyError, TypeError, ValueError):
            self._audit("MESSAGE_BODY_REJECTED", peer_id=peer_id, task_id="", reason="invalid JSON")
            return {"status": "REJECTED_BODY"}

        if not isinstance(body, dict):
            self._audit("MESSAGE_BODY_REJECTED", peer_id=peer_id, task_id="", reason="body is not an object")
            return {"status": "REJECTED_BODY"}

        if envelope["type"] == "task_offer":
            return self._handle_offer(peer_id, body)
        if envelope["type"] == "task_result":
            return self._handle_result(peer_id, body)

        self._audit("MESSAGE_UNSUPPORTED", peer_id=peer_id, task_id="", message_type=envelope["type"])
        return {"status": "UNSUPPORTED_MESSAGE", "message_type": envelope["type"]}

    def _handle_offer(self, peer_id: str, body: dict[str, Any]) -> dict[str, Any]:
        task_id = body.get("task_id", "")
        if (
            body.get("schema") != TASK_OFFER_SCHEMA
            or body.get("recipient_peer_id") != self.local_peer_id
            or not isinstance(task_id, str)
            or not task_id.strip()
            or not isinstance(body.get("capability"), str)
            or not body["capability"].strip()
            or not isinstance(body.get("payload"), dict)
        ):
            self._audit("TASK_OFFER_REJECTED", peer_id=peer_id, task_id=str(task_id), reason="schema")
            return {"status": "REJECTED_TASK_SCHEMA"}

        task = {
            "peer_id": peer_id,
            "task_id": task_id,
            "capability": body["capability"],
            "payload": body["payload"],
        }
        try:
            authorized = self.authorize(task) is True
        except Exception as exc:  # authorization errors fail closed
            authorized = False
            authorization_error = type(exc).__name__
        else:
            authorization_error = ""

        if not authorized:
            result = self._result_body(
                task_id=task_id,
                status="REJECTED_AUTHORIZATION",
                result={},
                measurement=None,
                error_type=authorization_error or "AuthorizationDenied",
            )
            return self._send_result(peer_id, task_id, result)

        # The idempotency claim must be durable/atomic in the caller's store.
        self._audit("TASK_AUTHORIZED", peer_id=peer_id, task_id=task_id, capability=body["capability"])
        try:
            claimed = self.claim_task(peer_id, task_id) is True
        except Exception as exc:
            claimed = False
            claim_error = type(exc).__name__
        else:
            claim_error = ""
        if not claimed:
            result = self._result_body(
                task_id=task_id,
                status="DUPLICATE_OR_UNCLAIMABLE",
                result={},
                measurement=None,
                error_type=claim_error or "TaskAlreadyClaimed",
            )
            return self._send_result(peer_id, task_id, result)

        self._audit("TASK_STARTED", peer_id=peer_id, task_id=task_id)
        try:
            output = self.execute(task)
            if not isinstance(output, Mapping):
                raise TaskCycleError("executor must return a mapping")
            # Enforce JSON-safe data before it can enter a signed result.
            output = json.loads(json.dumps(dict(output), allow_nan=False))
            status = "EXECUTED"
            error_type = ""
        except Exception as exc:
            output = {}
            status = "EXECUTION_FAILED"
            error_type = type(exc).__name__

        measurement = None
        if status == "EXECUTED":
            try:
                measurement = self.measure(task, output)
            except Exception:
                measurement = None
        result = self._result_body(
            task_id=task_id,
            status=status,
            result=output,
            measurement=measurement,
            error_type=error_type,
        )
        self._audit(
            "TASK_EXECUTION_RECORDED",
            peer_id=peer_id,
            task_id=task_id,
            status=status,
            impact_status=result["impact_status"],
        )
        return self._send_result(peer_id, task_id, result)

    @staticmethod
    def _result_body(
        *,
        task_id: str,
        status: str,
        result: Mapping[str, Any],
        measurement: Any,
        error_type: str,
    ) -> dict[str, Any]:
        normalized, impact_status = _normalise_measurement(measurement)
        body = {
            "schema": TASK_RESULT_SCHEMA,
            "task_id": task_id,
            "status": status,
            "result": dict(result),
            "measurement": normalized,
            "impact_status": impact_status,
        }
        if error_type:
            body["error_type"] = error_type
        try:
            _json_body(body)
            return body
        except TaskCycleError:
            # Preserve a small, honest failure result instead of truncating evidence.
            return {
                "schema": TASK_RESULT_SCHEMA,
                "task_id": task_id,
                "status": "RESULT_TOO_LARGE",
                "result": {},
                "measurement": {field: UNKNOWN for field in MEASUREMENT_FIELDS},
                "impact_status": "UNKNOWN",
                "error_type": "ResultExceedsMessageLimit",
            }

    def _send_result(self, peer_id: str, task_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        try:
            addressed_body = dict(body)
            addressed_body["recipient_peer_id"] = peer_id
            envelope = self._signed_envelope("task_result", "task_result", addressed_body)
            receipt = self.outbound.deliver(envelope)
        except Exception as exc:
            self._audit(
                "TASK_RESULT_DELIVERY_FAILED",
                peer_id=peer_id,
                task_id=task_id,
                error_type=type(exc).__name__,
                result_status=body.get("status", "UNKNOWN"),
            )
            return {"status": "RESULT_DELIVERY_FAILED", "task_id": task_id}
        self._audit(
            "TASK_RESULT_SENT",
            peer_id=peer_id,
            task_id=task_id,
            receipt=receipt,
            result_status=body.get("status", "UNKNOWN"),
            impact_status=body.get("impact_status", "UNKNOWN"),
        )
        return {
            "status": "TASK_RESULT_SENT",
            "task_id": task_id,
            "result_status": body.get("status", "UNKNOWN"),
            "impact_status": body.get("impact_status", "UNKNOWN"),
            "receipt": receipt,
        }

    def _handle_result(self, peer_id: str, body: dict[str, Any]) -> dict[str, Any]:
        task_id = body.get("task_id", "")
        if (
            body.get("schema") != TASK_RESULT_SCHEMA
            or body.get("recipient_peer_id") != self.local_peer_id
            or not isinstance(task_id, str)
            or not task_id.strip()
            or not isinstance(body.get("status"), str)
            or not isinstance(body.get("measurement"), dict)
        ):
            self._audit("TASK_RESULT_REJECTED", peer_id=peer_id, task_id=str(task_id), reason="schema")
            return {"status": "REJECTED_RESULT_SCHEMA"}
        self._audit(
            "TASK_RESULT_ACCEPTED",
            peer_id=peer_id,
            task_id=task_id,
            result_status=body["status"],
            impact_status=body.get("impact_status", "UNKNOWN"),
        )
        try:
            self.on_result(body)
        except Exception as exc:
            self._audit(
                "TASK_RESULT_STORE_FAILED",
                peer_id=peer_id,
                task_id=task_id,
                error_type=type(exc).__name__,
            )
            return {"status": "RESULT_STORE_FAILED", "task_id": task_id}
        self._audit("TASK_RESULT_STORED", peer_id=peer_id, task_id=task_id)
        return {
            "status": "TASK_RESULT_ACCEPTED",
            "task_id": task_id,
            "result_status": body["status"],
            "impact_status": body.get("impact_status", "UNKNOWN"),
        }


__all__ = [
    "MEASUREMENT_FIELDS",
    "TASK_OFFER_SCHEMA",
    "TASK_RESULT_SCHEMA",
    "TaskCycle",
    "TaskCycleError",
    "UNKNOWN",
]
