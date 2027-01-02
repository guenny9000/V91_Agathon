"""Durable TaskCycle callbacks backed by Agathon's existing local ledger.

This is an adapter, not a second ledger. Sequence allocations, audit events
and result receipts use v91.ledger. Atomic task-id markers provide
restart-safe idempotency; markers are intentionally never auto-deleted.
A failed append after a marker is created leaves the task blocked for
manual inspection rather than risking duplicate execution.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .ledger import append_ledger_record, canonical_bytes, verify_ledger


CLAIM_SCHEMA = "v91.agathon.task_claim.v1"
PEER_SEQUENCE_SCHEMA = "v91.agathon.peer_sequence_floor.v1"


class TaskCycleStoreError(ValueError):
    """Invalid durable TaskCycle store configuration or record."""


class TaskCycleDurableStore:
    """Provide durable sequence, idempotency, audit and result callbacks.

    Use one store per local node identity. The ledger path must be local and
    writable by that node only. The claims directory must be protected by
    filesystem permissions and shared by every process for that node.
    """

    def __init__(
        self,
        *,
        ledger_path: str | os.PathLike[str],
        claims_dir: str | os.PathLike[str],
        actor: str,
    ) -> None:
        self.ledger_path = Path(ledger_path)
        self.claims_dir = Path(claims_dir)
        if not self.ledger_path.is_absolute() or not self.claims_dir.is_absolute():
            raise TaskCycleStoreError("ledger_path and claims_dir must be absolute")
        if self.ledger_path.is_symlink() or self.claims_dir.is_symlink():
            raise TaskCycleStoreError("ledger and claims paths must not be symlinks")
        if not isinstance(actor, str) or not actor.strip():
            raise TaskCycleStoreError("actor must be non-empty")
        self.actor = actor.strip()
        self.claims_dir.mkdir(parents=True, exist_ok=True)
        if self.claims_dir.is_symlink() or not self.claims_dir.is_dir():
            raise TaskCycleStoreError("claims_dir must be a regular directory")
        self.sequence_dir = self.claims_dir / "peer-sequences"
        self.sequence_dir.mkdir(exist_ok=True)
        if self.sequence_dir.is_symlink() or not self.sequence_dir.is_dir():
            raise TaskCycleStoreError("peer sequence directory must be a regular directory")

    def verify(self) -> dict[str, Any]:
        """Verify the existing ledger read-only."""
        return verify_ledger(self.ledger_path)

    def next_sequence(self) -> int:
        """Allocate a durable, strictly increasing local outgoing sequence.

        The sequence is derived from the ledger's atomic append index. Other
        audit events may create gaps; PeerRegistry requires monotonicity,
        not contiguous numbering.
        """
        record = append_ledger_record(
            self.ledger_path,
            "PEER_SEQUENCE_ALLOCATED",
            self.actor,
            {"peer_id": self.actor},
        )
        return int(record["sequence"]) + 1

    def audit(self, record: Mapping[str, Any]) -> None:
        if not isinstance(record, Mapping):
            raise TaskCycleStoreError("audit record must be a mapping")
        event = record.get("event")
        if not isinstance(event, str) or not event.strip():
            raise TaskCycleStoreError("audit event missing")
        data = dict(record)
        append_ledger_record(
            self.ledger_path,
            event.strip(),
            self.actor,
            data,
        )

    def claim_task(self, peer_id: str, task_id: str) -> bool:
        """Atomically claim (peer_id, task_id); duplicates fail closed."""
        if not isinstance(peer_id, str) or not peer_id.strip():
            raise TaskCycleStoreError("peer_id missing")
        if not isinstance(task_id, str) or not task_id.strip():
            raise TaskCycleStoreError("task_id missing")
        peer_id = peer_id.strip()
        task_id = task_id.strip()
        claim_key = hashlib.sha256(f"{peer_id}\0{task_id}".encode("utf-8")).hexdigest()
        marker_path = self.claims_dir / f"{claim_key}.json"
        marker = {
            "schema": CLAIM_SCHEMA,
            "peer_id": peer_id,
            "task_id": task_id,
            "claimed_by": self.actor,
            "claimed_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        }
        encoded = canonical_bytes(marker) + b"\n"
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            fd = os.open(str(marker_path), flags, 0o600)
        except FileExistsError:
            return False
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
        except Exception:
            # Leave any partial marker in place: fail closed; never auto-delete.
            raise
        # If the ledger append fails, the durable marker still blocks replay.
        append_ledger_record(
            self.ledger_path,
            "TASK_IDEMPOTENCY_CLAIMED",
            self.actor,
            marker,
        )
        return True


    def accept_peer_sequence(self, peer_id: str, sequence: int) -> bool:
        """Atomically persist a peer high-water mark; duplicates fail closed.

        The sequence floor is written before its ledger receipt. If the
        receipt append fails, the floor remains advanced, preventing replay.
        A stale lock is never removed automatically and requires inspection.
        """
        if not isinstance(peer_id, str) or not peer_id.strip():
            raise TaskCycleStoreError("peer_id missing")
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
            raise TaskCycleStoreError("sequence must be an integer >= 1")
        peer_id = peer_id.strip()
        self.verify()
        peer_key = hashlib.sha256(peer_id.encode("utf-8")).hexdigest()
        state_path = self.sequence_dir / f"{peer_key}.json"
        lock_path = self.sequence_dir / f"{peer_key}.lock"
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            lock_fd = os.open(str(lock_path), flags, 0o600)
        except FileExistsError as exc:
            raise TaskCycleStoreError("peer sequence lock exists; inspect it, do not delete blindly") from exc
        try:
            os.write(lock_fd, f"pid={os.getpid()} peer={peer_key}\n".encode("ascii"))
            os.fsync(lock_fd)
            last_sequence = 0
            if state_path.exists() or state_path.is_symlink():
                if state_path.is_symlink() or not state_path.is_file():
                    raise TaskCycleStoreError("peer sequence state is not a regular file")
                try:
                    current = json.loads(state_path.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise TaskCycleStoreError("peer sequence state is unreadable") from exc
                if not isinstance(current, dict):
                    raise TaskCycleStoreError("peer sequence state is malformed")
                payload = {
                    "schema": current.get("schema"),
                    "peer_id": current.get("peer_id"),
                    "last_sequence": current.get("last_sequence"),
                }
                expected_digest = hashlib.sha256(canonical_bytes(payload)).hexdigest()
                if (
                    payload["schema"] != PEER_SEQUENCE_SCHEMA
                    or payload["peer_id"] != peer_id
                    or isinstance(payload["last_sequence"], bool)
                    or not isinstance(payload["last_sequence"], int)
                    or payload["last_sequence"] < 1
                    or current.get("state_sha256") != expected_digest
                ):
                    raise TaskCycleStoreError("peer sequence state integrity check failed")
                last_sequence = payload["last_sequence"]
            if sequence <= last_sequence:
                return False
            payload = {
                "schema": PEER_SEQUENCE_SCHEMA,
                "peer_id": peer_id,
                "last_sequence": sequence,
            }
            state = {
                **payload,
                "state_sha256": hashlib.sha256(canonical_bytes(payload)).hexdigest(),
            }
            handle = tempfile.NamedTemporaryFile(
                "wb", dir=self.sequence_dir, prefix=".sequence-", delete=False
            )
            try:
                handle.write(canonical_bytes(state) + b"\n")
                handle.flush()
                os.fsync(handle.fileno())
            finally:
                handle.close()
            os.replace(handle.name, state_path)
            append_ledger_record(
                self.ledger_path,
                "PEER_SEQUENCE_ACCEPTED",
                self.actor,
                {"peer_id": peer_id, "sequence": sequence, "state_sha256": state["state_sha256"]},
            )
            return True
        finally:
            os.close(lock_fd)
            try:
                lock_path.unlink()
            except FileNotFoundError:
                pass

    def on_result(self, result: Mapping[str, Any]) -> None:
        """Store a privacy-conscious result receipt and digest, not raw output."""
        if not isinstance(result, Mapping):
            raise TaskCycleStoreError("result must be a mapping")
        task_id = result.get("task_id")
        status = result.get("status")
        if not isinstance(task_id, str) or not task_id.strip():
            raise TaskCycleStoreError("result task_id missing")
        if not isinstance(status, str) or not status.strip():
            raise TaskCycleStoreError("result status missing")
        measurement = result.get("measurement")
        if not isinstance(measurement, Mapping):
            measurement = {"status": "UNKNOWN"}
        digest = hashlib.sha256(canonical_bytes(dict(result))).hexdigest()
        data = {
            "schema": result.get("schema", "UNKNOWN"),
            "task_id": task_id,
            "status": status,
            "impact_status": result.get("impact_status", "UNKNOWN"),
            "measurement": dict(measurement),
            "result_sha256": digest,
        }
        append_ledger_record(
            self.ledger_path,
            "TASK_RESULT_STORED",
            self.actor,
            data,
        )


__all__ = ["CLAIM_SCHEMA", "PEER_SEQUENCE_SCHEMA", "TaskCycleDurableStore", "TaskCycleStoreError"]
