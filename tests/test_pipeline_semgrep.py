"""Tests for the optional, offline Semgrep adapter (Issue #24 point 7).

SYNTHETIC_TEST_DATA: every scan here runs against an injected fake
runner; no real semgrep process, no network, no registry fetch.
"""
import hashlib
import json
import subprocess
import types

import pytest

import v91.pipeline as pipeline_module
from v91.pipeline import (
    DEFAULT_SCAN_TIMEOUT_SECONDS,
    STATUS_EXECUTED,
    STATUS_FAILED,
    STATUS_NOT_AVAILABLE,
    SemgrepIntegrator,
    build_scan_command,
    run_scan_subprocess,
)


def _fake_runner(returncode, stdout):
    calls = []

    def run(command):
        calls.append(list(command))
        return returncode, stdout

    run.calls = calls
    return run


def _semgrep_stdout(finding_count=2):
    results = []
    for index in range(finding_count):
        results.append(
            {
                "check_id": "rule-" + str(index),
                "path": "src/file" + str(index) + ".py",
                "start": {"line": 10 + index, "col": 1},
                "end": {"line": 11 + index, "col": 2},
                "extra": {
                    "severity": "WARNING",
                    "message": "finding " + str(index),
                },
            }
        )
    return json.dumps({"results": results, "errors": []})


def _workspace(tmp_path):
    config = tmp_path / "rules.yaml"
    config.write_text("rules: []\n", encoding="utf-8")
    target = tmp_path / "code.py"
    target.write_text("x = 1\n", encoding="utf-8")
    return str(config), str(target)


def test_not_available_is_honest_and_blocks_nothing(tmp_path):
    integrator = SemgrepIntegrator(availability=lambda: False)
    assert integrator.available() is False
    config, target = _workspace(tmp_path)

    result = integrator.integrate([target], config)

    assert result["status"] == STATUS_NOT_AVAILABLE
    assert result["scan_executed"] is False
    assert result["findings_count"] == 0
    assert result["findings"] == []
    assert result["command"] is None
    assert result["returncode"] is None
    assert result["output_digest"] is None
    assert "KEIN_SCAN" in result["limits"]
    with pytest.raises(ValueError, match="no policy was generated"):
        integrator.generate_policy(result)


def test_executed_scan_parses_findings_and_digest(tmp_path):
    integrator = SemgrepIntegrator(availability=lambda: True)
    config, target = _workspace(tmp_path)
    stdout = _semgrep_stdout(2)
    runner = _fake_runner(0, stdout)

    result = integrator.integrate([target], config, runner=runner)

    assert result["status"] == STATUS_EXECUTED
    assert result["scan_executed"] is True
    assert result["returncode"] == 0
    assert result["findings_count"] == 2
    assert result["findings"][0]["rule_id"] == "rule-0"
    assert result["findings"][0]["path"] == "src/file0.py"
    assert result["findings"][0]["start_line"] == 10
    assert result["findings"][0]["end_line"] == 11
    assert result["findings"][0]["severity"] == "WARNING"
    assert result["findings"][0]["message"] == "finding 0"
    assert result["output_digest"] == hashlib.sha256(
        stdout.encode("utf-8")
    ).hexdigest()
    assert len(runner.calls) == 1


def test_failed_returncode_makes_no_finding_claim(tmp_path):
    integrator = SemgrepIntegrator(availability=lambda: True)
    config, target = _workspace(tmp_path)

    result = integrator.integrate(
        [target], config, runner=_fake_runner(2, "scan error")
    )

    assert result["status"] == STATUS_FAILED
    assert result["scan_executed"] is True
    assert result["returncode"] == 2
    assert result["findings_count"] == 0
    assert result["findings"] == []
    assert result["output_digest"] == hashlib.sha256(
        b"scan error"
    ).hexdigest()
    assert "FAILED != CLEAN" in result["limits"]


def test_zero_exit_with_unparsable_output_fails_closed(tmp_path):
    integrator = SemgrepIntegrator(availability=lambda: True)
    config, target = _workspace(tmp_path)

    for stdout in ("not json", '{"no_results_key": []}'):
        result = integrator.integrate(
            [target], config, runner=_fake_runner(0, stdout)
        )
        assert result["status"] == STATUS_FAILED
        assert result["findings_count"] == 0


def test_malformed_finding_invalidates_whole_result(tmp_path):
    integrator = SemgrepIntegrator(availability=lambda: True)
    config, target = _workspace(tmp_path)
    payload = {
        "results": [
            {
                "check_id": "rule-ok",
                "path": "src/ok.py",
                "start": {"line": 1},
                "end": {"line": 2},
                "extra": {"severity": "INFO", "message": "fine"},
            },
            {"check_id": "", "path": "src/broken.py"},
        ]
    }

    result = integrator.integrate(
        [target], config, runner=_fake_runner(0, json.dumps(payload))
    )

    assert result["status"] == STATUS_FAILED
    assert result["findings_count"] == 0
    assert "MALFORMED_RESULT" in result["limits"]


def test_command_is_offline_local_and_bounded(tmp_path):
    config, target = _workspace(tmp_path)

    command = build_scan_command(config, [target])

    assert command[0] == "semgrep"
    assert command[1] == "scan"
    assert "--config" in command
    assert config in command
    assert "--json" in command
    metrics_index = command.index("--metrics")
    assert command[metrics_index + 1] == "off"
    assert command[-1] == target
    for part in command:
        assert "http://" not in part
        assert "https://" not in part


def test_default_runner_is_bounded_and_telemetry_free(monkeypatch):
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = list(command)
        captured["timeout"] = kwargs.get("timeout")
        captured["env"] = dict(kwargs.get("env") or {})
        captured["check"] = kwargs.get("check")
        return types.SimpleNamespace(returncode=0, stdout="{}")

    monkeypatch.setattr(pipeline_module.subprocess, "run", fake_run)

    returncode, stdout = run_scan_subprocess(["semgrep", "scan"])

    assert returncode == 0
    assert stdout == "{}"
    assert captured["timeout"] == DEFAULT_SCAN_TIMEOUT_SECONDS
    assert DEFAULT_SCAN_TIMEOUT_SECONDS > 0
    assert captured["env"]["SEMGREP_SEND_METRICS"] == "off"
    assert captured["check"] is False


def test_input_validation_fails_closed(tmp_path):
    integrator = SemgrepIntegrator(availability=lambda: True)
    config, target = _workspace(tmp_path)
    missing = str(tmp_path / "missing.yaml")
    missing_target = str(tmp_path / "missing.py")

    with pytest.raises(ValueError, match="list or tuple"):
        integrator.integrate(target, config)
    with pytest.raises(ValueError, match="must not be empty"):
        integrator.integrate([], config)
    with pytest.raises(ValueError, match="does not exist"):
        integrator.integrate([missing_target], config)
    with pytest.raises(ValueError, match="LOCAL rule file"):
        integrator.integrate([target], "")
    with pytest.raises(ValueError, match="not a local file"):
        integrator.integrate([target], missing)


def test_generate_policy_is_deterministic_and_labeled(tmp_path):
    integrator = SemgrepIntegrator(availability=lambda: True)
    config, target = _workspace(tmp_path)
    result = integrator.integrate(
        [target], config, runner=_fake_runner(0, _semgrep_stdout(2))
    )

    policy = integrator.generate_policy(result)
    policy_again = integrator.generate_policy(result)

    assert policy == policy_again
    assert "POLICY != ENFORCEMENT" in policy
    assert "SCAN != CLEAN" in policy
    assert "rule-0" in policy
    assert "WARNING" in policy
    assert result["output_digest"] in policy
    assert "VERIFIED" not in policy


def test_generate_policy_on_zero_findings_makes_no_cleanliness_claim(
    tmp_path,
):
    integrator = SemgrepIntegrator(availability=lambda: True)
    config, target = _workspace(tmp_path)
    result = integrator.integrate(
        [target], config, runner=_fake_runner(0, _semgrep_stdout(0))
    )

    policy = integrator.generate_policy(result)

    assert result["findings_count"] == 0
    assert "NO_FINDINGS_IN_THIS_SCAN" in policy
    assert "not a cleanliness claim" in policy


def test_generate_policy_rejects_non_executed_inputs(tmp_path):
    integrator = SemgrepIntegrator(availability=lambda: False)
    config, target = _workspace(tmp_path)
    not_available = integrator.integrate([target], config)
    failed = SemgrepIntegrator(availability=lambda: True).integrate(
        [target], config, runner=_fake_runner(1, "broken")
    )

    for bad_input in (not_available, failed, None, {"status": "EXECUTED"}):
        with pytest.raises(ValueError, match="no policy was generated"):
            integrator.generate_policy(bad_input)


def test_available_returns_pure_bool():
    assert SemgrepIntegrator(availability=lambda: True).available() is True
    assert isinstance(SemgrepIntegrator().available(), bool)
