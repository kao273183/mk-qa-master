"""Pinned comparisons from local pytest runs only."""

import json
import os
import subprocess
import sys
from pathlib import Path

from mk_qa_master.runners import pytest_playwright
from mk_qa_master.tools import pytest_baseline


def _put_run(history, archive, run_id, rows, exit_code):
    history.mkdir(exist_ok=True, parents=True)
    (history / f"{archive}.json").write_text(json.dumps({
        "exitcode": exit_code,
        "tests": rows,
        "mk_qa_master_evidence": {"run_id": run_id, "directories": {"test_a.py::test_ok": "private-dir"}},
    }), encoding="utf-8")


def test_pin_is_local_redacted_and_requires_explicit_replace(tmp_path):
    history = tmp_path / "test-results" / "history"
    a = "a" * 32
    b = "b" * 32
    rows = [{"nodeid": "test_a.py::test_ok", "outcome": "passed",
             "call": {"outcome": "passed", "stdout": "private-test-log"}}]
    _put_run(history, "010", a, rows, 0)
    first = pytest_baseline.pin(history, "release-baseline")
    target = history.parent / "baselines" / "release-baseline.json"
    assert first["run_id"] == a
    before = target.read_text()
    assert "private-test-log" not in before
    _put_run(history, "020", b, rows, 0)
    assert pytest_baseline.pin(history, "release-baseline")["reason"] == "baseline_exists"
    assert target.read_text() == before
    assert pytest_baseline.pin(history, "release-baseline", run_id=b, replace=True)["run_id"] == b
    result = pytest_baseline.compare_to_baseline(history, "release-baseline", lambda *a: {})
    assert result["reason"] == "no_run_after_baseline"


def test_invalid_name_empty_run_and_older_current_fail_closed(tmp_path):
    history = tmp_path / "test-results" / "history"
    assert pytest_baseline.pin(history, "../bad")["reason"] == "invalid_baseline_name"
    assert pytest_baseline.pin(history, "release-baseline", run_id="x")["reason"] == "invalid_run_id"
    _put_run(history, "030", "a" * 32, [], 5)
    assert pytest_baseline.pin(history, "release-baseline")["reason"] == "no_usable_executed_tests"
    current = [{"nodeid": "test_a.py::test_ok", "outcome": "passed", "call": {"outcome": "passed"}}]
    _put_run(history, "040", "b" * 32, current, 0)
    assert pytest_baseline.pin(history, "release-baseline")["status"] == "pinned"
    (history / "040.json").unlink()
    compare = pytest_baseline.compare_to_baseline(history, "release-baseline", lambda *a: {})
    assert compare["reason"] == "no_run_after_baseline"


def test_real_pytest_three_runs_pinned_vs_rolling_and_pruned_history(tmp_path, monkeypatch):
    history = tmp_path / "test-results" / "history"
    for name, path in {
        "PROJECT_ROOT": tmp_path,
        "ARTIFACTS_DIR": tmp_path / "test-results",
        "REPORT_PATH": tmp_path / "report.json",
        "JUNIT_PATH": tmp_path / "junit.xml",
        "HISTORY_DIR": history,
    }.items():
        monkeypatch.setattr(pytest_playwright, name, path)
    monkeypatch.setattr(pytest_playwright, "_HAS_RERUNFAILURES", False)
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    source = tmp_path / "test_demo.py"
    source.write_text("def test_regression():\n    assert True\n")
    runner = pytest_playwright.PytestPlaywrightRunner()
    assert runner.run_tests()["exit_code"] == 0
    command = [sys.executable, "-m", "mk_qa_master.server", "baseline", "pin", "release-baseline", "--latest"]
    env = {
        **os.environ,
        "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        "QA_PROJECT_ROOT": str(tmp_path),
    }
    result = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    pinned = json.loads(result.stdout)
    assert pinned["status"] == "pinned"

    source.write_text("def test_regression():\n    assert False, 'intentionally broken'\n")
    assert runner.run_tests()["exit_code"] == 1
    assert runner.run_tests()["exit_code"] == 1
    (history / pinned["report"]).unlink()

    named = runner.compare_latest_runs("release-baseline")
    rolling = runner.compare_latest_runs()
    assert named["status"] == "compared", named
    assert named["baseline"]["run_id"] == pinned["run_id"]
    assert named["new_failures"][0]["nodeid"] == "test_demo.py::test_regression"
    assert rolling["counts"]["new_failures"] == 0
    assert rolling["counts"]["still_failing"] == 1
