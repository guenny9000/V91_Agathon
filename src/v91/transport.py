"""File-based exchange adapter for separated processes (issue #24 stage 2).

Second, interchangeable implementation of the PeerTransport contract from
src/v91/peer_coordination.py. InMemoryTransport proves the contract inside
one process; FileTransport proves real exchange BETWEEN separated
processes on one host: a sender process writes a signed envelope to a
caller-provided directory, a receiver process reads it. No network, no
discovery, no remote code.

Honest limits (binding):
- FILE != VERBINDUNG: a delivered file proves nothing about a remote peer;
  the receiver still verifies signature, expiry, replay and scope through
  the PeerRegistry (SIGNATURE != WAHRHEIT, ACCEPTED != EXECUTED).
- HOST != MULTI-NODE: exchange between processes on one host is not
  operation across physical nodes; that remains NICHT_GEPRUEFT until
  measured on real hardware.
- VERZEICHNIS != SICHER: file permissions, other writers, and tampering
  outside this adapter are the caller's responsibility; this adapter only
  refuses to execute or interpret anything it reads.
- Fail-closed: an empty or unreadable inbox is an error, never a
  fabricated envelope. A corrupt file is isolated in a quarantine
  subdirectory (ISOLATE_NOT_DESTROY), never silently deleted.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .peer_coordination import PeerCoordinationError

RECEIPT_PREFIX = "envelope"
MAX_ENVELOPE_BYTES = 16 * 1024
_FILE_RE = re.compile(r"^envelope-(\d{14})-(\d{8})-([0-9a-f]{16})\.json$")


class FileTransport:
    """Queue-backed file adapter; the core opens no network.

    Satisfies the PeerTransport protocol (deliver/receive) so callers can
    swap InMemoryTransport and FileTransport without touching the core.
    Writes are atomic (temp file + os.replace) so a receiver never reads a
    half-written envelope. receive() moves the oldest file out of the
    inbox before returning it, so two consumers cannot double-read.
    """

    def __init__(self, inbox_dir: str | os.PathLike[str]) -> None:
        path = Path(inbox_dir)
        if not path.is_absolute():
            raise PeerCoordinationError("inbox_dir must be an absolute path.")
        path.mkdir(parents=True, exist_ok=True)
        self._inbox = path
        self._done = path / "consumed"
        self._quarantine = path / "corrupt"
        self._done.mkdir(exist_ok=True)
        self._quarantine.mkdir(exist_ok=True)
        self._counter = 0

    def deliver(self, envelope: dict[str, Any]) -> str:
        """Atomically write one envelope; returns a receipt id."""
        if not isinstance(envelope, dict):
            raise PeerCoordinationError("envelope must be a dict")
        payload = json.dumps(envelope, sort_keys=True, separators=(",", ":"))
        if len(payload.encode("utf-8")) > MAX_ENVELOPE_BYTES:
            raise PeerCoordinationError(
                f"envelope exceeds {MAX_ENVELOPE_BYTES} bytes"
            )
        self._counter += 1
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        token = os.urandom(8).hex()
        receipt = f"{RECEIPT_PREFIX}-{stamp}-{self._counter:08d}-{token}"
        target = self._inbox / f"{receipt}.json"
        # Atomic write: a concurrent receiver sees the file only complete.
        handle = tempfile.NamedTemporaryFile(
            "w", dir=self._inbox, prefix=".tmp-", delete=False, encoding="utf-8"
        )
        try:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        finally:
            handle.close()
        os.replace(handle.name, target)
        return receipt

    def _candidate_files(self) -> list[Path]:
        return sorted(
            (
                entry
                for entry in self._inbox.iterdir()
                if entry.is_file() and _FILE_RE.match(entry.name)
            ),
            key=lambda entry: entry.name,
        )

    def _claim(self, source: Path, destination_dir: Path) -> Path:
        destination = destination_dir / source.name
        os.replace(source, destination)
        return destination

    def receive(self) -> dict[str, Any]:
        """Claim and return the oldest envelope; fail closed when none.

        Corrupt or oversized files are moved to the quarantine directory
        (isolated, not deleted) and the next intact file is read instead;
        corruption of one file never blocks the queue.
        """
        for source in self._candidate_files():
            claimed = self._claim(source, self._done)
            try:
                raw = claimed.read_bytes()
                if len(raw) > MAX_ENVELOPE_BYTES:
                    raise ValueError("oversized envelope file")
                envelope = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
                self._claim(claimed, self._quarantine)  # isolate, not delete
                continue
            if not isinstance(envelope, dict):
                self._claim(claimed, self._quarantine)
                continue
            return envelope
        raise PeerCoordinationError("no envelope available")


__all__ = [
    "FileTransport",
    "MAX_ENVELOPE_BYTES",
    "RECEIPT_PREFIX",
]
