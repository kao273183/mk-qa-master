"""Exercise planned pytest verdicts with local fixtures only."""

import json
import os
import sys
from pathlib import Path

import pytest

from mk_qa_master import config
from mk_qa_master.runners import pytest_playwright
from mk_qa_master.tools import qa_plan, runner


@pytest.fixture
def project(tmp_path, monkeypatch):
    for mod in (config, pytest_playwright):
        for name, path in {
            "PROJECT_ROOT": tmp_path,
            "ARTIFACTS_DIR": tmp_path / "test-results",
            "REPORT_PATH": tmp_path / "report.json",
            "JUNIT_PATH": tmp_path / "junit.xml",
            "HISTORY_DIR": tmp_path / "test-results" / "history",
        }.items():
            monkeypatch.setattr(mod, name, path)
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("QA_PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(pytest_playwright, "_HAS_RERUNFAILURES", False)
    monkeypatch.setattr(runner, "get_runner", pytest_playwright.PytestPlaywrightRunner)
    qa_plan._reset_cache_for_tests()
    yield tmp_path
    qa_plan._reset_cache_for_tests()


def new_plan():
    return qa_plan.qa_plan_tool({
        "task": "Verify a local pytest fixture",
        "kind": "run",
        "critical_points": [{
            "description": "One or more tests ran and none failed",
            "criterion": "pytest_clean_run",
        }],
    })


@pytest.mark.parametrize(
    ("source", "exit_code", "status", "reason"),
    [
        ("def test_sample():\n    assert True\n", 0, "passed", "pytest_clean_run"),
        ("# intentionally empty suite\n", 5, "blocked", "no_executed_passes"),
        (
            "import pytest\n@pytest.mark.skip(reason='example')\ndef test_sample():\n    assert True\n",
            0, "blocked", "no_executed_passes",
        ),
        ("def test_sample():\n    assert False\n", 1, "failed", "pytest_failed"),
    ],
)
def test_actual_pytest_verdict(project, source, exit_code, status, reason):
    (project / "test_sample.py").write_text(source)
    plan_id = new_plan()["plan_id"]
    result = runner.run_tests(plan_id=plan_id)
    assert result["exit_code"] == exit_code, result
    assert "_verification_run_id" not in result
    for verified in (
        result["plan_verification"],
        qa_plan.verify_plan_tool({"plan_id": plan_id, "evidence": ["Everything passed"]}),
    ):
        assert verified["status"] == status, verified
        assert verified["checklist"][0]["verdict"]["reason"] == reason


def test_prior_plan_and_explicit_report_cannot_pass(project):
    (project / "test_sample.py").write_text("def test_sample():\n    assert True\n")
    first = new_plan()
    assert runner.run_tests(plan_id=first["plan_id"])["plan_verification"]["status"] == "passed"
    copy = project / "arbitrary.json"
    copy.write_bytes(config.REPORT_PATH.read_bytes())
    second = new_plan()
    verified = qa_plan.verify_plan_tool({
        "plan_id": second["plan_id"],
        "auto_discover": True,
        "report_path": str(copy),
        "evidence": ["1 passed, 0 failed"],
    })
    assert verified["status"] == "blocked"
    assert verified["checklist"][0]["verdict"]["reason"] == "report_not_for_plan"
    config.REPORT_PATH.unlink()
    verified = qa_plan.verify_plan_tool({"plan_id": second["plan_id"]})
    assert verified["status"] == "blocked"
    assert verified["checklist"][0]["verdict"]["reason"] == "report_missing"


def test_bound_run_and_plan_survive_cache_eviction(project):
    (project / "test_sample.py").write_text("def test_sample():\n    assert True\n")
    first = new_plan()
    result = runner.run_tests(plan_id=first["plan_id"])["plan_verification"]
    run_id = result["checklist"][0]["verdict"]["run_id"]
    assert first["persisted_to"]
    qa_plan._reset_cache_for_tests()
    second = new_plan()
    assert runner.run_tests(plan_id=second["plan_id"])["plan_verification"]["status"] == "passed"
    intact = qa_plan.verify_plan_tool({"plan_id": first["plan_id"]}, expected_pytest_run_id=run_id)
    assert intact["status"] == "passed"
    assert intact["plan_source"] == "disk"
    latest = qa_plan.verify_plan_tool({"plan_id": first["plan_id"]})
    assert latest["status"] == "blocked"


def test_same_plan_report_that_predates_plan_is_blocked(project):
    (project / "test_sample.py").write_text("def test_sample():\n    assert True\n")
    plan = new_plan()["plan_id"]
    assert runner.run_tests(plan_id=plan)["plan_verification"]["status"] == "passed"
    report = json.loads(config.REPORT_PATH.read_text())
    report["mk_qa_master_evidence"]["started_at"] = "2000-01-01T00:00:00+00:00"
    config.REPORT_PATH.write_text(json.dumps(report))
    result = qa_plan.verify_plan_tool({"plan_id": plan})
    assert result["status"] == "blocked"
    assert result["checklist"][0]["verdict"]["reason"] == "report_predates_plan"


def test_unknown_criterion_does_not_silently_fall_back(project):
    result = qa_plan.qa_plan_tool({
        "task": "pytest",
        "critical_points": [{"description": "nonempty", "criterion": "typo"}],
    })
    assert result["error"] == "bad_critical_points"
