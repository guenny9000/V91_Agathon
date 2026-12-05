"""Optional Semgrep adapter; never claims a scan unless one was executed.

Issue #24 (point 7): Semgrep stays OPTIONAL. A missing tool must not
block core operation, and a scan counts as executed ONLY when a real
scan process ran and returned. This adapter is deliberately offline:
it requires a LOCAL rule file (--config) and disables Semgrep metrics;
it never fetches rules from any registry (no network, no daemon).

Honesty rules (fail-closed):
- NOT_AVAILABLE: no tool, no scan, no findings, no policy. This is an
  honest status, NOT an error: core operation continues without scan
  claims (a missing tool does not block the core).
- FAILED: a scan process ran but returned non-zero or unparsable
  output. scan_executed is True and findings_count is 0: a failed
  scan is NOT a clean result (FAILED != CLEAN, UNKNOWN != PASS).
- EXECUTED: returncode 0 and parsable JSON output. Findings are
  parsed as reported; a finding is a REPORTED match, not a verified
  vulnerability (FUND != VERIFIZIERTE_SCHWACHSTELLE).
- generate_policy() works ONLY on an EXECUTED result; every other
  input raises. A policy is a REPORT, never an enforcement mechanism
  (POLICY != ENFORCEMENT).
- SCAN != CLEAN: zero findings in one executed scan with one local
  rule file prove nothing about the rest of the codebase.
- The default runner is bounded (subprocess timeout); a timeout
  propagates as subprocess.TimeoutExpired instead of hanging forever.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
from typing import Any, Callable, Optional

STATUS_EXECUTED = "EXECUTED"
STATUS_NOT_AVAILABLE = "NOT_AVAILABLE"
STATUS_FAILED = "FAILED"

DEFAULT_SCAN_TIMEOUT_SECONDS = 120

# Honest limit line attached to every result (no invented guarantees).
_LIMITS_EXECUTED = (
    "SCAN != CLEAN, FUND != VERIFIZIERTE_SCHWACHSTELLE, "
    "POLICY != ENFORCEMENT, eine lokale Regeldatei deckt NICHT den "
    "ganzen Bestand ab"
)
_LIMITS_FAILED = "FAILED != CLEAN; kein Fund wurde behauptet"
_LIMITS_NOT_AVAILABLE = (
    "KEIN_WERKZEUG_KEIN_SCAN_KEINE_FUNDE; fehlendes Tool "
    "blockiert den Kernbetrieb nicht"
)

Runner = Callable[[list[str]], tuple[int, str]]


def _semgrep_available() -> bool:
    """Real presence check: importable package OR binary on PATH."""
    if importlib.util.find_spec("semgrep") is not None:
        return True
    return shutil.which("semgrep") is not None


def build_scan_command(config_path: str, targets: list[str]) -> list[str]:
    """Build the bounded, offline scan command (pure function).

    --config takes a LOCAL rule file only; --metrics off plus the
    SEMGREP_SEND_METRICS env (see run_scan_subprocess) keep the run
    telemetry-free; --json makes the output deterministic to parse.
    No registry URL is ever part of the command.
    """
    return [
        "semgrep",
        "scan",
        "--config",
        config_path,
        "--json",
        "--metrics",
        "off",
        *targets,
    ]


def run_scan_subprocess(command: list[str]) -> tuple[int, str]:
    """Default runner: ONE bounded subprocess call, no retry loop."""
    env = dict(os.environ)
    env["SEMGREP_SEND_METRICS"] = "off"
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=DEFAULT_SCAN_TIMEOUT_SECONDS,
        env=env,
        check=False,
    )
    return completed.returncode, completed.stdout


def _extract_findings(payload: Any) -> Optional[list[dict[str, Any]]]:
    """Strictly parse semgrep --json output; None means malformed.

    Every finding must carry check_id, path, integer start/end line,
    severity and message. One malformed finding invalidates the whole
    result (fail-closed, no partial acceptance).
    """
    if not isinstance(payload, dict):
        return None
    results = payload.get("results")
    if not isinstance(results, list):
        return None
    findings: list[dict[str, Any]] = []
    for item in results:
        if not isinstance(item, dict):
            return None
        check_id = item.get("check_id")
        path = item.get("path")
        start = item.get("start")
        end = item.get("end")
        extra = item.get("extra")
        if not isinstance(check_id, str) or not check_id.strip():
            return None
        if not isinstance(path, str) or not path.strip():
            return None
        if not isinstance(start, dict) or not isinstance(end, dict):
            return None
        start_line = start.get("line")
        end_line = end.get("line")
        if not isinstance(start_line, int) or not isinstance(end_line, int):
            return None
        if not isinstance(extra, dict):
            return None
        severity = extra.get("severity")
        message = extra.get("message")
        if not isinstance(severity, str) or not severity.strip():
            return None
        if not isinstance(message, str):
            return None
        findings.append(
            {
                "rule_id": check_id,
                "path": path,
                "start_line": start_line,
                "end_line": end_line,
                "severity": severity,
                "message": message,
            }
        )
    return findings


class SemgrepIntegrator:
    """Optional, offline Semgrep adapter with injectable execution.

    ``availability`` allows tests and callers to pin the presence
    check deterministically; the default performs the real check.
    """

    def __init__(
        self, availability: Optional[Callable[[], bool]] = None
    ) -> None:
        self._availability = availability

    def available(self) -> bool:
        """Report whether a Semgrep implementation is actually present.

        Checks the importable package OR a semgrep binary on PATH.
        Returns a plain bool and claims nothing else.
        """
        if self._availability is not None:
            return bool(self._availability())
        return _semgrep_available()

    def integrate(
        self,
        targets: Any,
        config_path: Any,
        runner: Optional[Runner] = None,
    ) -> dict[str, Any]:
        """Run ONE bounded, offline scan; return an honest result dict."""
        if isinstance(targets, (str, bytes)) or not isinstance(
            targets, (list, tuple)
        ):
            raise ValueError("targets must be a list or tuple of local paths.")
        if len(targets) == 0:
            raise ValueError("targets must not be empty.")
        for target in targets:
            if not isinstance(target, str) or not target.strip():
                raise ValueError("each target must be a non-empty path string.")
            if not os.path.exists(target):
                raise ValueError("target does not exist: " + target)
        if not isinstance(config_path, str) or not config_path.strip():
            raise ValueError(
                "config_path must be a non-empty path to a LOCAL rule file."
            )
        if not os.path.isfile(config_path):
            raise ValueError("config_path is not a local file: " + config_path)

        if runner is None and not self.available():
            return {
                "status": STATUS_NOT_AVAILABLE,
                "scan_executed": False,
                "command": None,
                "returncode": None,
                "findings_count": 0,
                "findings": [],
                "output_digest": None,
                "limits": _LIMITS_NOT_AVAILABLE,
            }

        command = build_scan_command(config_path, list(targets))
        execute = runner if runner is not None else run_scan_subprocess
        returncode, stdout = execute(command)
        digest = hashlib.sha256(
            stdout.encode("utf-8", errors="replace")
        ).hexdigest()
        if returncode != 0:
            return {
                "status": STATUS_FAILED,
                "scan_executed": True,
                "command": command,
                "returncode": returncode,
                "findings_count": 0,
                "findings": [],
                "output_digest": digest,
                "limits": _LIMITS_FAILED,
            }
        try:
            payload = json.loads(stdout)
        except json.JSONDecodeError:
            return {
                "status": STATUS_FAILED,
                "scan_executed": True,
                "command": command,
                "returncode": returncode,
                "findings_count": 0,
                "findings": [],
                "output_digest": digest,
                "limits": _LIMITS_FAILED + " (UNPARSABLE_OUTPUT)",
            }
        findings = _extract_findings(payload)
        if findings is None:
            return {
                "status": STATUS_FAILED,
                "scan_executed": True,
                "command": command,
                "returncode": returncode,
                "findings_count": 0,
                "findings": [],
                "output_digest": digest,
                "limits": _LIMITS_FAILED + " (MALFORMED_RESULT)",
            }
        return {
            "status": STATUS_EXECUTED,
            "scan_executed": True,
            "command": command,
            "returncode": returncode,
            "findings_count": len(findings),
            "findings": findings,
            "output_digest": digest,
            "limits": _LIMITS_EXECUTED,
        }

    def generate_policy(self, scan_result: Any) -> str:
        """Render a deterministic policy report from an EXECUTED scan.

        Every other input raises (no policy without a real scan).
        The report is documentation, never an enforcement mechanism
        (POLICY != ENFORCEMENT).
        """
        if (
            not isinstance(scan_result, dict)
            or scan_result.get("status") != STATUS_EXECUTED
            or scan_result.get("scan_executed") is not True
        ):
            raise ValueError(
                "policy generation requires an EXECUTED scan result; "
                "no policy was generated."
            )
        findings = scan_result.get("findings")
        if not isinstance(findings, list):
            raise ValueError(
                "EXECUTED scan result lacks a findings list; "
                "no policy was generated."
            )
        lines: list[str] = []
        lines.append("# V91 Agathon Semgrep Policy Report")
        lines.append("")
        lines.append("STATUS: EXECUTED (one real scan ran, returncode 0)")
        lines.append(
            "FINDINGS: " + str(scan_result.get("findings_count", len(findings)))
        )
        digest = scan_result.get("output_digest")
        if isinstance(digest, str) and digest:
            lines.append("OUTPUT_DIGEST_SHA256: " + digest)
        lines.append("")
        lines.append("Limits: SCAN != CLEAN, FUND != VERIFIZIERTE_SCHWACHSTELLE,")
        lines.append("POLICY != ENFORCEMENT. One scan with one local rule file")
        lines.append("proves nothing about the rest of the codebase.")
        lines.append("This report enforces nothing.")
        lines.append("")
        if findings:
            for finding in findings:
                if not isinstance(finding, dict):
                    raise ValueError(
                        "malformed finding in EXECUTED result; "
                        "no policy was generated."
                    )
                lines.append(
                    "- [" + str(finding.get("severity")) + "] "
                    + str(finding.get("rule_id"))
                    + " " + str(finding.get("path"))
                    + ":" + str(finding.get("start_line"))
                    + "-" + str(finding.get("end_line"))
                    + " - " + str(finding.get("message"))
                )
        else:
            lines.append(
                "- NO_FINDINGS_IN_THIS_SCAN (not a cleanliness claim)"
            )
        lines.append("")
        return "\n".join(lines)
