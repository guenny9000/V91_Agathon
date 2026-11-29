"""Tests for the file-based transport adapter (issue #24 stage 2).

Exchange between separated processes is simulated as two independent
FileTransport instances on the same inbox directory; two instances have
no shared Python state, exactly like two processes on one host.
"""
from __future__ import annotations



import sys
import inspect
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from v91.peer_coordination import InMemoryTransport, PeerCoordinationError
from v91.transport import FileTransport, MAX_ENVELOPE_BYTES


def _envelope(seq: int, body: str = "ping") -> dict:
    return {
        "schema": "v91.agathon.peer_message.v1",
        "peer_id": "node-a",
        "type": "hello",
        "seq": seq,
        "body": body,
        "issued_at": "2026-11-29T11:00:00+00:00",
        "expires_at": "2026-11-29T12:00:00+00:00",
        "signature": "ignored-for-payload",
    }


def test_file_transport_roundtrip_between_separate_consumers(tmp_path):
    inbox = tmp_path / "inbox"
    sender = FileTransport(inbox)
    receiver = FileTransport(inbox)  # separate instance: no shared state
    receipt = sender.deliver(_envelope(1))
    assert receipt.startswith("envelope-")
    received = receiver.receive()
    assert received["seq"] == 1
    # The claimed file is out of the inbox; a second consumer cannot replay it.
    try:
        receiver.receive()
        raised = False
    except PeerCoordinationError:
        raised = True
    assert raised
    assert (inbox / "consumed" / (receipt + ".json")).is_file()


def test_file_transport_fifo_order_and_fail_closed(tmp_path):
    transport = FileTransport(tmp_path / "inbox")
    try:
        transport.receive()
        raised = False
    except PeerCoordinationError:
        raised = True
    assert raised
    transport.deliver(_envelope(1, "first"))
    transport.deliver(_envelope(2, "second"))
    assert transport.receive()["body"] == "first"
    assert transport.receive()["body"] == "second"


def test_file_transport_rejects_non_dict_and_oversized(tmp_path):
    transport = FileTransport(tmp_path / "inbox")
    try:
        transport.deliver(["not", "a", "dict"])
        raised = False
    except PeerCoordinationError:
        raised = True
    assert raised
    big = _envelope(1)
    big["body"] = "x" * (MAX_ENVELOPE_BYTES + 1024)
    try:
        transport.deliver(big)
        raised = False
    except PeerCoordinationError:
        raised = True
    assert raised


def test_file_transport_quarantines_corrupt_file_without_blocking(tmp_path):
    inbox = tmp_path / "inbox"
    transport = FileTransport(inbox)
    transport.deliver(_envelope(1, "intact"))
    corrupt = inbox / "envelope-20261129120000-00000000-deadbeefdeadbeef.json"
    corrupt.write_text("{not-json", encoding="utf-8")
    received = transport.receive()
    assert received["body"] == "intact"
    quarantined = list((inbox / "corrupt").glob("*.json"))
    assert len(quarantined) == 1  # isolated, not deleted
    try:
        transport.receive()
        raised = False
    except PeerCoordinationError:
        raised = True
    assert raised


def test_file_transport_ignores_foreign_files_in_inbox(tmp_path):
    inbox = tmp_path / "inbox"
    transport = FileTransport(inbox)
    (inbox / "notes.txt").write_text("foreign", encoding="utf-8")
    (inbox / "envelope-notmatching.json").write_text("{}", encoding="utf-8")
    try:
        transport.receive()
        raised = False
    except PeerCoordinationError:
        raised = True
    assert raised
    transport.deliver(_envelope(1))
    assert transport.receive()["seq"] == 1
    assert (inbox / "notes.txt").is_file()  # untouched


def test_file_transport_requires_absolute_path(tmp_path):
    try:
        FileTransport("relative/path")
        raised = False
    except PeerCoordinationError:
        raised = True
    assert raised


def test_file_transport_is_interchangeable_with_in_memory_contract(tmp_path):
    """Both adapters satisfy the same deliver/receive contract."""
    inbox_transport = FileTransport(tmp_path / "inbox")
    memory_transport = InMemoryTransport()
    for adapter in (inbox_transport, memory_transport):
        receipt = adapter.deliver(_envelope(5, "contract"))
        assert isinstance(receipt, str) and receipt
        assert adapter.receive() == _envelope(5, "contract")


def test_file_transport_leaves_no_temp_files_behind(tmp_path):
    inbox = tmp_path / "inbox"
    transport = FileTransport(inbox)
    transport.deliver(_envelope(1))
    leftovers = [p.name for p in inbox.iterdir() if p.name.startswith(".tmp-")]
    assert leftovers == []
    files = [p.name for p in inbox.iterdir() if p.suffix == ".json"]
    assert len(files) == 1


def test_module_contains_no_network_or_code_execution_primitives():
    import v91.transport as tr

    source = inspect.getsource(tr)
    for forbidden in (
        "import socket",
        "import subprocess",
        "urllib",
        "requests",
        "eval(",
        "exec(",
        "__import__",
    ):
        assert forbidden not in source, f"forbidden primitive in module: {forbidden}"
