"""Process-level integration test for the file transport adapter.

The existing adapter tests use separate instances in one process. This test
starts a fresh Python interpreter as the receiver, so process isolation is
actually exercised while all I/O remains inside pytest's temporary directory.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def test_file_transport_exchange_across_os_processes(tmp_path: Path) -> None:
    src = Path(__file__).resolve().parents[1] / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))

    from v91.transport import FileTransport

    inbox = tmp_path / "inbox"
    sender = FileTransport(inbox)
    envelope = {
        "schema": "v91.agathon.peer_message.v1",
        "peer_id": "process-sender",
        "type": "hello",
        "seq": 1,
        "issued_at": "2026-11-30T06:00:00+00:00",
        "expires_at": "2026-11-30T07:00:00+00:00",
        "scopes": ["hello"],
        "body": "process-level-roundtrip",
        "signature": "test-fixture-signature",
    }
    sender.deliver(envelope)

    receiver_script = (
        "import json, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from v91.transport import FileTransport\n"
        "received = FileTransport(sys.argv[2]).receive()\n"
        "print(json.dumps(received, sort_keys=True))\n"
    )
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            receiver_script,
            str(src),
            str(inbox),
        ],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == envelope
    assert len(list((inbox / "consumed").glob("*.json"))) == 1
