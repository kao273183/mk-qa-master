"""Run-scoped evidence for local, synthetic Playwright tests."""

import json
import os
import sys
import zipfile
from pathlib import Path

import pytest

from mk_qa_master.runners import pytest_playwright as pw


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(pw, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(pw, "ARTIFACTS_DIR", tmp_path / "test-results")
    monkeypatch.setattr(pw, "REPORT_PATH", tmp_path / "report.json")
    monkeypatch.setattr(pw, "JUNIT_PATH", tmp_path / "junit.xml")
    monkeypatch.setattr(pw, "HISTORY_DIR", tmp_path / "test-results" / "history")
    monkeypatch.setattr(pw, "_HAS_RERUNFAILURES", False)
    return tmp_path


def test_evidence_directory_map_refuses_collisions_and_missing_final_attempt(tmp_path):
    output = tmp_path / "playwright"
    records = tmp_path / "evidence"
    records.mkdir()
    attempts = [
        ("a.py::test_login", 1, "collision"),
        ("b.py::test_login", 1, "collision"),
        ("c.py::test_login", 1, "older-attempt"),
        ("c.py::test_login", 2, None),
        ("d.py::test_login[value]", 1, "first-try"),
        ("d.py::test_login[value]", 2, "unique-retry"),
        ("e.py::test_login", 1, "../outside"),
    ]
    for index, (nodeid, attempt, dirname) in enumerate(attempts):
        path = str(output / dirname) if dirname else None
        (records / f"{index}.json").write_text(json.dumps(dict(nodeid=nodeid, attempt=attempt, path=path)))
    assert pw.PytestPlaywrightRunner._evidence_directories(records, output) == {
        "d.py::test_login[value]": "unique-retry"
    }


def test_legacy_report_does_not_attach_same_named_file(project):
    folder = pw.ARTIFACTS_DIR / "test-login"
    folder.mkdir(parents=True)
    (folder / "old.png").touch()
    pw.REPORT_PATH.write_text(json.dumps({"tests": [{"nodeid": "a.py::test_login", "outcome": "failed"}]}))
    details = pw.PytestPlaywrightRunner().get_failure_details()
    assert details[0]["screenshot"] is None


def test_missing_report_does_not_reuse_previous_results(project, monkeypatch):
    from subprocess import CompletedProcess

    pw.REPORT_PATH.write_text("{}")
    pw.JUNIT_PATH.write_text("<testsuites/>")
    monkeypatch.setattr(pw, "safe_run", lambda *a, **kw: CompletedProcess([], 4, "", "usage error"))
    result = pw.PytestPlaywrightRunner().run_tests()
    assert result["exit_code"] == 4
    assert not pw.REPORT_PATH.exists()
    assert not pw.JUNIT_PATH.exists()


def test_second_run_keeps_report_bound_to_its_own_artifacts(project, monkeypatch):
    from subprocess import CompletedProcess

    nodeid = "a.py::test_login"
    screenshots = iter(("run-one", None))

    def simulate(args, **kwargs):
        report = Path(next(a.split("=", 1)[1] for a in args if a.startswith("--json-report-file=")))
        output = Path(next(a.split("=", 1)[1] for a in args if a.startswith("--output=")))
        path = output / "real-artifact-layout"
        records = Path(kwargs["env"][pw._EVIDENCE_ENV])
        shot = next(screenshots)
        if shot:
            path.mkdir(parents=True)
            (path / "capture.png").write_text(shot)
        (records / "record.json").write_text(
            json.dumps({"nodeid": nodeid, "attempt": 1, "path": str(path) if shot else None})
        )
        report.write_text(json.dumps({"tests": [{"nodeid": nodeid, "outcome": "failed"}]}))
        return CompletedProcess(args, 1, "", "")

    monkeypatch.setattr(pw, "safe_run", simulate)
    runner = pw.PytestPlaywrightRunner()
    runner.run_tests()
    first_report = json.loads(pw.REPORT_PATH.read_text())
    first_screen = runner.get_failure_details()[0]["screenshot"]
    assert Path(first_screen).read_text() == "run-one"
    runner.run_failed()
    second_report = json.loads(pw.REPORT_PATH.read_text())
    assert second_report[pw._EVIDENCE_KEY]["run_id"] != first_report[pw._EVIDENCE_KEY]["run_id"]
    assert runner.get_failure_details()[0]["screenshot"] is None
    assert runner._find_artifacts(nodeid, first_report)["screenshot"] == first_screen


def test_pytest_subprocess_records_exact_nodeids(project, monkeypatch):
    pytest.importorskip("pytest_playwright")
    pytest.importorskip("pytest_jsonreport")
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"])
    (project / "conftest.py").write_text(
        "from pathlib import Path\n"
        "import pytest\n"
        "@pytest.fixture\n"
        "def output_path(pytestconfig, request):\n"
        "    # Deliberately cannot be inferred from a slug of the node ID.\n"
        "    name = 'right' if request.node.nodeid.startswith('test_a') else 'left'\n"
        "    folder = Path(pytestconfig.getoption('--output')) / name\n"
        "    folder.mkdir(parents=True, exist_ok=True)\n"
        "    (folder / 'screenshot.png').write_text(request.node.nodeid)\n"
        "    return str(folder)\n"
    )
    for suffix in ("a", "b"):
        (project / f"test_{suffix}.py").write_text("def test_login(output_path):\n    assert False\n")

    runner = pw.PytestPlaywrightRunner()
    result = runner.run_tests()
    assert result["exit_code"] == 1, result
    failures = runner.get_failure_details()
    assert {row["nodeid"] for row in failures} == {"test_a.py::test_login", "test_b.py::test_login"}
    for row in failures:
        assert Path(row["screenshot"]).read_text() == row["nodeid"]
    assert len({row["screenshot"] for row in failures}) == 2


@pytest.mark.skipif(
    os.environ.get("MK_QA_TEST_BROWSER") != "1",
    reason="set MK_QA_TEST_BROWSER=1 with Playwright Chromium installed",
)
def test_real_playwright_distinguishes_same_named_tests(project, monkeypatch):
    pytest.importorskip("pytest_playwright")
    pytest.importorskip("pytest_jsonreport")
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"])
    executable = os.environ.get("MK_QA_TEST_CHROMIUM_EXECUTABLE")
    if executable:
        (project / "conftest.py").write_text(
            "import pytest\n"
            "@pytest.fixture(scope='session')\n"
            "def browser_type_launch_args(browser_type_launch_args):\n"
            f"    return {{**browser_type_launch_args, 'executable_path': {executable!r}}}\n"
        )
    for suffix in ("a", "b"):
        (project / f"test_{suffix}.py").write_text(
            "def test_login(page):\n"
            f"    page.set_content('<h1>local-fixture-{suffix}</h1>')\n"
            "    assert False\n"
        )

    runner = pw.PytestPlaywrightRunner()
    result = runner.run_tests()
    assert result["exit_code"] == 1, result
    failures = {entry["nodeid"]: entry for entry in runner.get_failure_details()}
    shots = set()
    for suffix in ("a", "b"):
        row = failures[f"test_{suffix}.py::test_login[chromium]"]
        shots.add(row["screenshot"])
        assert Path(row["screenshot"]).read_bytes().startswith(b"\x89PNG")
        with zipfile.ZipFile(row["trace"]) as trace:
            events = b"\n".join(trace.read(p) for p in trace.namelist() if p.endswith(".trace"))
        assert f"local-fixture-{suffix}".encode() in events
    assert len(shots) == 2
    assert len({entry["trace"] for entry in failures.values()}) == 2
    result = runner.run_tests(filter="test_b")
    assert result["exit_code"] == 1, result
    details = runner.get_all_test_details()
    assert [t["nodeid"] for t in details] == ["test_b.py::test_login[chromium]"]
    assert details[0]["screenshot"] not in shots
