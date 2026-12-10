"""Comparison regression tests for local, synthetic pytest suites."""

import json
import os
import sys
from pathlib import Path

from mk_qa_master.runners import pytest_playwright
from mk_qa_master.tools import pytest_history, reporter


def _row(name, outcome, call=True):
    row = {"nodeid": name, "outcome": outcome}
    if call:
        row["call"] = {"outcome": outcome}
    return row


def _report(directory, name, run_id, tests, code):
    directory.mkdir(exist_ok=True)
    data = {"exitcode": code, "tests": tests}
    if run_id:
        data["mk_qa_master_evidence"] = {"run_id": run_id}
    (directory / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")


def test_exact_ids_and_evidence_sides(tmp_path):
    history = tmp_path / "history"
    a = "a.py::test_login[chromium]"
    b = "b.py::test_login[chromium]"
    persistent = "b.py::test_persistent"
    absent = "b.py::test_absent"
    skipped = "b.py::test_skipped"
    fresh = "b.py::test_fresh"
    setup = "b.py::test_setup_only"
    _report(history, "010", "a" * 32, [
        _row(a, "passed"), _row(b, "failed"), _row(persistent, "failed"),
        _row(absent, "failed"), _row(skipped, "failed"), _row(setup, "failed"),
    ], 1)
    _report(history, "020", "b" * 32, [
        _row(a, "failed"), _row(b, "rerun"), _row(b, "passed"), _row(persistent, "failed"),
        _row(skipped, "skipped", False), _row(fresh, "failed"), _row(setup, "passed", False),
    ], 1)
    _report(history, "030", None, [_row(a, "passed")], 0)

    def artifacts(nodeid, report):
        return {"trace": f"{report['mk_qa_master_evidence']['run_id']}:{nodeid}"}

    result = pytest_history.compare_latest(history, artifacts)
    assert result["status"] == "compared"
    assert result["counts"] == {
        "new_failures": 1, "fixed": 1, "still_failing": 1, "not_run": 3,
        "failures_without_baseline": 1, "not_comparable": 0,
    }
    assert result["new_failures"][0]["current_evidence"]["trace"] == f"{'b' * 32}:{a}"
    assert result["fixed"][0]["baseline_evidence"]["trace"] == f"{'a' * 32}:{b}"
    assert {item["nodeid"] for item in result["not_run"]} == {absent, skipped, setup}
    assert result["failures_without_baseline"][0]["nodeid"] == fresh


def test_missing_and_incomplete_archives_block(tmp_path):
    history = tmp_path / "history"
    _report(history, "010", "a" * 32, [], 5)
    before = pytest_history.compare_latest(history, lambda *args: {})
    assert before == {"status": "blocked", "reason": "need_two_archived_pytest_runs", "available": 1}
    repeated = [_row("a.py::test_login", "passed"), _row("a.py::test_login", "passed")]
    _report(history, "020", "b" * 32, repeated, 0)
    after = pytest_history.compare_latest(history, lambda *args: {})
    assert after["status"] == "blocked"
    assert after["reason"] == "incomplete_or_ambiguous_pytest_report"
    assert after["unusable"] == ["current"]


def test_no_tests_in_current_run_does_not_resolve_failures(tmp_path):
    history = tmp_path / "history"
    _report(history, "010", "a" * 32, [_row("a.py::test_login", "failed")], 1)
    _report(history, "020", "b" * 32, [], 5)
    result = pytest_history.compare_latest(history, lambda *args: {})
    assert result["status"] == "compared"
    assert result["counts"]["fixed"] == 0
    assert result["not_run"] == [{
        "nodeid": "a.py::test_login", "baseline_outcome": "failed", "current_outcome": None,
    }]


def test_other_runners_do_not_use_the_pytest_comparison(monkeypatch):
    monkeypatch.setattr(reporter, "get_runner", lambda: object())
    assert reporter.compare_latest_runs() == {"status": "blocked", "reason": "pytest_runner_required"}


def test_real_pytest_reports_and_unchanged_history(tmp_path, monkeypatch):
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
    runner = pytest_playwright.PytestPlaywrightRunner()
    monkeypatch.setattr(reporter, "get_runner", lambda: runner)
    source = tmp_path / "test_suite.py"
    source.write_text(
        "def test_regression():\n    assert True\n"
        "def test_fixed():\n    assert False\n"
        "def test_persistent():\n    assert False\n"
        "def test_filtered():\n    assert False\n"
        "def test_skipped():\n    assert False\n"
    )
    assert runner.run_tests()["exit_code"] == 1
    source.write_text(
        "import pytest\n"
        "def test_regression():\n    assert False\n"
        "def test_fixed():\n    assert True\n"
        "def test_persistent():\n    assert False\n"
        "def test_filtered():\n    assert True\n"
        "@pytest.mark.skip(reason='synthetic')\n"
        "def test_skipped():\n    assert True\n"
        "def test_added():\n    assert False\n"
    )
    assert runner.run_tests(filter="not test_filtered")["exit_code"] == 1
    result = reporter.compare_latest_runs()
    assert result["status"] == "compared", result
    assert result["new_failures"][0]["nodeid"] == "test_suite.py::test_regression"
    assert result["fixed"][0]["nodeid"] == "test_suite.py::test_fixed"
    assert result["still_failing"][0]["nodeid"] == "test_suite.py::test_persistent"
    assert result["failures_without_baseline"][0]["nodeid"] == "test_suite.py::test_added"
    assert {row["nodeid"] for row in result["not_run"]} == {
        "test_suite.py::test_filtered", "test_suite.py::test_skipped",
    }
    assert result["baseline"]["run_id"] != result["current"]["run_id"]
    assert len(reporter.get_history(2)) == 2
