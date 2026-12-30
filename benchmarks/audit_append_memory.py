"""Measure HashChainAuditLogger.log() time and peak traced memory.

Synthetic local data only. Run from the repository root after installation:
    python -m pip install -e .
    python benchmarks/audit_append_memory.py --records 20000 --repeats 7
Alternatively set PYTHONPATH=src. No network, hardware, or production ledger is used.
"""
from __future__ import annotations

import argparse
import gc
import json
import statistics
import tempfile
import time
import tracemalloc
from datetime import datetime, timezone
from pathlib import Path

from v91.audit import HashChainAuditLogger


def make_ledger(path: Path, count: int) -> str:
    previous = HashChainAuditLogger.ZERO_HASH
    timestamp = datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for sequence in range(count):
            record = {
                "seq": sequence,
                "timestamp_utc": timestamp,
                "action": "BENCHMARK_SYNTHETIC",
                "user": "local-benchmark",
                "additional_info": {"index": sequence, "payload": "x" * 32},
                "prev_hash": previous,
            }
            record["hash"] = HashChainAuditLogger._hash_record(record)
            stream.write(HashChainAuditLogger._canonical(record).decode("utf-8") + "\n")
            previous = record["hash"]
    return previous


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", type=int, default=20000)
    parser.add_argument("--repeats", type=int, default=7)
    parser.add_argument("--output", help="Optional JSON report path")
    args = parser.parse_args()
    if args.records < 1 or args.repeats < 1:
        parser.error("--records and --repeats must be positive")

    samples = []
    with tempfile.TemporaryDirectory(prefix="v91-audit-benchmark-") as temporary:
        root = Path(temporary)
        for repeat in range(args.repeats):
            path = root / f"ledger-{repeat}.jsonl"
            expected_previous = make_ledger(path, args.records)
            logger = HashChainAuditLogger(path)  # Initial verification is outside the measurement.
            gc.collect()
            tracemalloc.start()
            started = time.perf_counter()
            appended = logger.log("BENCHMARK_APPEND", "local-benchmark", {"synthetic": True})
            elapsed = time.perf_counter() - started
            current, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            assert appended["seq"] == args.records
            assert appended["prev_hash"] == expected_previous
            verified = logger.verify_chain()
            assert len(verified) == args.records + 1
            assert verified[-1]["hash"] == appended["hash"]
            samples.append({"seconds": elapsed, "peak_bytes": peak, "current_bytes": current})
            del verified

    report = {
        "synthetic": True,
        "records_before_append": args.records,
        "repeats": args.repeats,
        "samples": samples,
        "median_seconds": statistics.median(sample["seconds"] for sample in samples),
        "median_peak_bytes": statistics.median(sample["peak_bytes"] for sample in samples),
        "min_peak_bytes": min(sample["peak_bytes"] for sample in samples),
        "max_peak_bytes": max(sample["peak_bytes"] for sample in samples),
    }
    encoded = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        Path(args.output).write_text(encoded + "\n", encoding="utf-8")
    print(encoded)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
