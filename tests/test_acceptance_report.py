"""Both acceptance formats reflect the same gate evidence."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from mk_qa_master import config
from mk_qa_master.runners import pytest_playwright
from mk_qa_master.tools import acceptance_report

BASE = "a" * 32
RUN = "b" * 32
NODE = "test_demo.py::test_checkout"


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    artifacts = tmp_path / "test-results"
    monkeypatch.setattr(config, "ARTIFACTS_DIR", artifacts)
    monkeypatch.setattr(pytest_playwright, "ARTIFACTS_DIR", artifacts)
    return artifacts


def _bundle(verdict, code, evidence=None):
    path = acceptance_report.export(verdict, code, "release-baseline", RUN, [NODE], evidence or {})
    return path, json.loads((path / "acceptance.json").read_text()), (path / "acceptance.md").read_text()


def test_blocked_unknown_is_not_zero(project):
    verdict = {"status": "BLOCKED", "reason": "run_report_not_found"}
    _, data, md = _bundle(verdict, 2)
    assert data["verdict"] == verdict
    assert data["schema"] == "mk-qa-master.acceptance-report.v1"
    assert data["gate_exit_code"] == 2
    assert data["request"]["run_id"] == RUN
    assert data["required_passed"] is None
    assert data["detail_counts"]["failures"] == {"total": None, "listed": None, "truncated": None}
    assert "Not evaluated (1 required)" in md
    assert "0 total" not in md


def test_truncation_and_markdown_escaping(project):
    odd = NODE + "[`[click](https://invalid.example)<img>\n‮]"
    detail = [f"test_demo.py::test_failure_{i}" for i in range(50)]
    verdict = {
        "status": "FAIL", "reason": "new_regressions", "run_id": RUN, "baseline_run_id": BASE,
        "required_tests": [{"nodeid": odd, "outcome": "xpassed"}],
        "failure_count": 60, "failed_tests": detail, "regression_count": 55, "regressions": detail,
    }
    _, data, md = _bundle(verdict, 1)
    assert data["verdict"] == verdict
    assert data["detail_counts"]["failures"] == {"total": 60, "listed": 50, "truncated": True}
    assert data["detail_counts"]["regressions"]["total"] == 55
    assert "60 total; showing 50." in md and "55 total; showing 50." in md
    assert "**xpassed**" in md
    assert "`` " in md and r"\n\u202e" in md and "‮" not in md


def test_exact_candidate_artifacts_are_linked_not_copied(project):
    wanted = project / "runs" / RUN / "playwright" / "evidence card"
    wanted.mkdir(parents=True)
    (wanted / "trace.zip").write_bytes(b"private-original-bytes")
    (wanted / "video.webm").symlink_to(wanted / "trace.zip")
    stale = project / "runs" / BASE / "playwright" / "evidence card"
    stale.mkdir(parents=True)
    (stale / "stale.png").write_bytes(b"stale")
    verdict = {
        "status": "PASS", "reason": "required_tests_passed", "run_id": RUN, "baseline_run_id": BASE,
        "required_tests": [{"nodeid": NODE, "outcome": "passed"}],
        "failure_count": 0, "failed_tests": [], "regression_count": 0, "regressions": [],
    }
    path, data, md = _bundle(verdict, 0, {"run_id": RUN, "directories": {NODE: "evidence card"}})
    assert data["artifact_refs"] == {NODE: {"trace": f"test-results/runs/{RUN}/playwright/evidence card/trace.zip"}}
    assert f"[trace](../../runs/{RUN}/playwright/evidence%20card/trace.zip)" in md
    assert {p.name for p in path.iterdir()} == {"acceptance.md", "acceptance.json"}
    assert "private-original-bytes" not in md and "stale.png" not in md


def test_export_failure_removes_partial_bundle(project, monkeypatch):
    original = Path.write_text

    def fail_md(self, *args, **kwargs):
        if self.name == "acceptance.md":
            raise OSError("no space")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_md)
    with pytest.raises(OSError):
        _bundle({"status": "BLOCKED", "reason": "run_report_not_found"}, 2)
    assert list((project / "acceptance").iterdir()) == []


def test_real_cli_exports_an_exact_run_and_preserves_verdict(tmp_path):
    env = {
        **os.environ,
        "QA_PROJECT_ROOT": str(tmp_path),
        "QA_RUNNER": "pytest",
        "MK_QA_PLUGINS": "0",
        "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"],
    }
    cmd = [sys.executable, "-m", "mk_qa_master.server"]
    req = ["--baseline", "release-baseline", "--require", NODE]

    def cli(*args):
        return subprocess.run([*cmd, *args], env=env, cwd=tmp_path, capture_output=True, text=True, timeout=30)

    def exported(r):
        line = next(l for l in r.stderr.splitlines() if l.startswith("Acceptance report: "))
        path = Path(line.removeprefix("Acceptance report: "))
        data = json.loads((path / "acceptance.json").read_text())
        assert json.loads(r.stdout) == data["verdict"]
        return path, data, (path / "acceptance.md").read_text()

    source = tmp_path / "test_demo.py"
    source.write_text("import pytest\ndef test_checkout():\n    assert True\ndef test_optional():\n    pytest.skip('not required')\n")
    seed = subprocess.run(
        [sys.executable, "-c",
         "from mk_qa_master.tools.runner import run_tests; raise SystemExit(run_tests()['exit_code'])"],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30,
    )
    assert seed.returncode == 0, (seed.stdout, seed.stderr)
    assert cli("baseline", "pin", "release-baseline", "--latest").returncode == 0
    r = cli("release-gate", "run", *req, "--export")
    assert r.returncode == 0, r.stderr
    first, passed, md = exported(r)
    assert "**PASS**: All required tests passed" in md
    assert "All tests passed" not in md
    assert passed["detail_counts"]["failures"]["total"] == 0
    source.write_text("def test_checkout():\n    assert False, 'private failure log'\n")
    r = cli("release-gate", "run", *req, "--export")
    assert r.returncode == 1, r.stderr
    second, failed, _ = exported(r)
    assert first != second
    assert failed["verdict"]["status"] == "FAIL"
    assert "private failure log" not in (second / "acceptance.json").read_text()

    original_id = passed["verdict"]["run_id"]
    before = list((tmp_path / "test-results" / "runs").iterdir())
    r = cli("release-gate", "check", *req, "--run-id", original_id, "--export")
    assert r.returncode == 0, r.stderr
    _, checked, _ = exported(r)
    assert checked["verdict"] == passed["verdict"]
    assert before == list((tmp_path / "test-results" / "runs").iterdir())

    r = cli("release-gate", "check", *req, "--run-id", "c" * 32, "--export")
    assert r.returncode == 2, r.stderr
    _, blocked, _ = exported(r)
    assert blocked["verdict"]["reason"] == "run_report_not_found"

    (tmp_path / "test-results" / "acceptance").rename(tmp_path / "original")
    (tmp_path / "test-results" / "acceptance").symlink_to(tmp_path / "original", target_is_directory=True)
    r = cli("release-gate", "check", *req, "--run-id", original_id, "--export")
    assert r.returncode == 3
    assert json.loads(r.stdout) == passed["verdict"]
    assert "export failed" in r.stderr
    assert len(list((tmp_path / "original").iterdir())) == 4
