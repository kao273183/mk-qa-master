"""Release gate fixtures are local synthetic pytest projects."""

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from mk_qa_master import config
from mk_qa_master.tools import pytest_baseline, release_gate

NODE = "test_demo.py::test_release[card]"
RUN = "b" * 32
BASE = "a" * 32
PASSED = {"nodeid": NODE, "outcome": "passed", "call": {"outcome": "passed"}}


@pytest.fixture
def project(tmp_path, monkeypatch):
    artifacts = tmp_path / "test-results"
    history = artifacts / "history"
    history.mkdir(parents=True)
    monkeypatch.setattr(config, "ARTIFACTS_DIR", artifacts)
    monkeypatch.setattr(config, "HISTORY_DIR", history)
    monkeypatch.setattr(release_gate, "current_runner_name", lambda: "pytest")
    (history / "001.json").write_text(json.dumps({
        "tests": [PASSED],
        "exitcode": 0,
        "mk_qa_master_evidence": {"run_id": BASE},
    }))
    assert pytest_baseline.pin(history, "release-baseline")["status"] == "pinned"
    # No dependency on either the original baseline archive or a mutable latest report.
    (history / "001.json").unlink()
    return artifacts


def _candidate(artifacts, rows, code, actual=None, run_id=RUN, started_at="2100-01-01T00:00:00+00:00"):
    path = artifacts / "runs" / RUN / "report.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "tests": rows, "exitcode": code,
        "mk_qa_master_evidence": {
            "run_id": run_id, "exit_code": code if actual is None else actual, "started_at": started_at,
        },
    }))
    return path


@pytest.mark.parametrize(("rows", "exit_code", "status", "outcome"), [
    ([PASSED], 0, "PASS", "passed"),
    ([{"nodeid": NODE, "outcome": "failed"}], 1, "FAIL", "failed"),
    ([{"nodeid": NODE, "outcome": "error"}], 1, "FAIL", "error"),
    ([{"nodeid": NODE, "outcome": "skipped"}], 0, "BLOCKED", "skipped"),
    ([{"nodeid": NODE, "outcome": "xfailed"}], 0, "BLOCKED", "xfailed"),
    ([{"nodeid": NODE, "outcome": "xpassed"}], 0, "BLOCKED", "xpassed"),
    ([{"nodeid": NODE, "outcome": "passed"}], 0, "BLOCKED", "not_executed"),
    ([dict(PASSED, nodeid="test_demo.py::test_release[other]")], 0, "BLOCKED", "missing"),
    ([], 5, "BLOCKED", "missing"),
])
def test_required_terminal_outcomes(project, rows, exit_code, status, outcome):
    _candidate(project, rows, exit_code)
    result = release_gate.check("release-baseline", RUN, [NODE])
    assert result["status"] == status
    assert result["required_tests"] == [{"nodeid": NODE, "outcome": outcome}]
    assert result["regressions"] == ([NODE] if status == "FAIL" else [])


def test_unrelated_failure_blocks_release_and_missing_coverage_is_visible(project):
    _candidate(project, [{"nodeid": "test_demo.py::test_other", "outcome": "failed"}], 1)
    result = release_gate.check("release-baseline", RUN, [NODE])
    assert result["reason"] == "candidate_failures"
    assert result["status"] == "FAIL"
    assert result["required_tests"][0]["outcome"] == "missing"
    assert result["regression_count"] == 0


def test_invalid_or_stale_evidence_cannot_use_other_runs(project):
    _candidate(project, [PASSED], 0)
    gate = lambda run_id: release_gate.check("release-baseline", run_id, [NODE])
    assert gate("c" * 32)["reason"] == "run_report_not_found"
    assert gate(BASE)["reason"] == "run_must_start_after_pin"
    assert gate("../report")["reason"] == "explicit_run_id_needed"
    _candidate(project, [PASSED], 0, actual=2)
    assert gate(RUN)["reason"] == "incomplete_or_inconsistent_run"
    _candidate(project, [PASSED, PASSED], 0)
    assert gate(RUN)["reason"] == "incomplete_or_inconsistent_run"
    _candidate(project, [PASSED], 0, started_at="2000-01-01T00:00:00+00:00")
    assert gate(RUN)["reason"] == "run_must_start_after_pin"
    _candidate(project, [PASSED], 0, started_at="2100-01-01")
    assert gate(RUN)["reason"] == "runner_exit_or_start_missing"
    path = _candidate(project, [PASSED], 0, run_id="c" * 32)
    assert gate(RUN)["reason"] == "run_evidence_mismatch"
    path.write_text("{")
    assert gate(RUN)["reason"] == "run_report_invalid"
    path.unlink()
    path.symlink_to(project / "alternate.json")
    assert gate(RUN)["reason"] == "unsafe_run_report_path"


def test_bad_gate_configuration(project, monkeypatch):
    for bad in ([], "foo", [NODE, NODE], ["-k filter"], [123], ["::"]):
        assert release_gate.check("release-baseline", RUN, bad)["reason"] == "explicit_unique_required_node_ids_needed"
    assert release_gate.check("unknown", RUN, [NODE])["reason"] == "baseline_not_found"
    path = project / "baselines" / "release-baseline.json"
    pinned = json.loads(path.read_text())
    pinned["report"]["tests"] = [{"nodeid": NODE, "outcome": "failed"}]
    pinned["report"]["exitcode"] = 1
    path.write_text(json.dumps(pinned))
    assert release_gate.check("release-baseline", RUN, [NODE])["reason"] == "baseline_not_passing"
    monkeypatch.setattr(release_gate, "current_runner_name", lambda: "jest")
    assert release_gate.check("release-baseline", RUN, [NODE])["reason"] == "pytest_runner_required"


def test_real_cli_and_mcp_gate_agree(tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = {
        **os.environ,
        "QA_PROJECT_ROOT": str(tmp_path),
        "QA_RUNNER": "pytest",
        "MK_QA_PLUGINS": "0",
        "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"],
    }
    base_cmd = [sys.executable, "-m", "mk_qa_master.server"]
    required = ["--baseline", "release-baseline", "--require", NODE]

    def cli(*args):
        result = subprocess.run([*base_cmd, *args], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
        return result.returncode, json.loads(result.stdout)

    async def smoke():
        params = StdioServerParameters(command=base_cmd[0], args=base_cmd[1:], cwd=tmp_path, env=env)
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()

            async def call(tool, args):
                r = await session.call_tool(tool, args)
                assert not r.isError, r
                return json.loads(r.content[0].text)

            source = tmp_path / "test_demo.py"
            prefix = "import pytest\n@pytest.mark.parametrize('kind', ['card'])\n"
            source.write_text(prefix + "def test_release(kind):\n    assert kind == 'card'\n")
            original = await call("run_tests", {})
            assert original["exit_code"] == 0 and "run_id" not in original
            assert cli("baseline", "pin", "release-baseline", "--latest")[0] == 0
            code, passed = cli("release-gate", "run", *required)
            assert code == 0 and passed["status"] == "PASS"

            async def via_mcp(run_id):
                return await call("get_test_history", {
                    "release_gate": True, "baseline": "release-baseline",
                    "required_tests": [NODE], "run_id": run_id,
                })

            assert await via_mcp(passed["run_id"]) == passed
            for body, code, status in (
                ("    assert False\n", 1, "FAIL"),
                ("    pytest.skip('intentional')\n", 2, "BLOCKED"),
                ("    pytest.xfail('intentional')\n", 2, "BLOCKED"),
            ):
                source.write_text(prefix + "def test_release(kind):\n" + body)
                run = await call("run_tests", {"release_gate_evidence": True})
                verdict = await via_mcp(run["run_id"])
                assert verdict["status"] == status, verdict
                assert cli("release-gate", "check", "--run-id", run["run_id"], *required) == (code, verdict)
            # A non-strict XPASS exits 0, but does not satisfy the required test.
            source.write_text(prefix.replace("@pytest.mark.parametrize", "@pytest.mark.xfail\n@pytest.mark.parametrize") +
                              "def test_release(kind):\n    pass\n")
            run = await call("run_tests", {"release_gate_evidence": True})
            assert run["exit_code"] == 0
            assert (await via_mcp(run["run_id"]))["status"] == "BLOCKED"

    asyncio.run(smoke())
