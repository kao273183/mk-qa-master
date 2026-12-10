"""Smoke-test release artifacts in clean environments. Never uploads anything."""

import argparse
import asyncio
from importlib.metadata import version
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import venv


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def bins(environment):
    return environment / ("Scripts" if os.name == "nt" else "bin")


async def probe(expected, snapshot, project):
    import mk_qa_master
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    require(version("mk-qa-master") == mk_qa_master.__version__ == expected, "distribution version mismatch")
    require(Path(mk_qa_master.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()), "not installed in test environment")
    entry = Path(sys.executable).parent / ("mk-qa-master.exe" if os.name == "nt" else "mk-qa-master")
    env = dict(os.environ, QA_PROJECT_ROOT=str(project), QA_RUNNER="pytest", MK_QA_PLUGINS="0",
               PYTHONDONTWRITEBYTECODE="1", PATH=str(entry.parent) + os.pathsep + os.environ["PATH"])
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTEST_ADDOPTS"):
        env.pop(key, None)

    def cli(*args):
        result = subprocess.run([str(entry), *args], cwd=project, env=env, text=True,
                                capture_output=True, timeout=90, check=True)
        return json.loads(result.stdout), result.stderr

    doctor, _ = cli("doctor", "--json")
    require(doctor["version"] == expected and doctor["summary"]["fail"] == 0, "doctor failed")
    source = project / "test_release_smoke.py"
    source.write_text("def test_value():\n    assert 2 + 2 == 4\n", encoding="utf-8")
    node = "test_release_smoke.py::test_value"
    params = StdioServerParameters(command=str(entry), args=[], cwd=project, env=env)
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        init = await session.initialize()
        require(init.serverInfo.version == expected, "MCP handshake version mismatch")
        tools = (await session.list_tools()).tools
        require([{"name": t.name, "inputSchema": t.inputSchema} for t in tools] == json.loads(snapshot.read_text()),
                "MCP tool surface does not match the committed snapshot")

        async def call(tool, args):
            response = await asyncio.wait_for(session.call_tool(tool, args), timeout=90)
            require(not response.isError, f"MCP call failed: {tool}")
            return json.loads(response.content[0].text)

        seed = await call("run_tests", {"release_gate_evidence": True})
        require(seed["exit_code"] == 0, "synthetic pytest seed failed")
        pin, _ = cli("baseline", "pin", "release-smoke", "--run-id", seed["run_id"])
        require(pin["run_id"] == seed["run_id"], "baseline did not pin the selected run")

        verdict, msg = cli("release-gate", "run", "--baseline", "release-smoke", "--require", node, "--export")
        require(verdict["status"] == "PASS", "synthetic CLI gate did not pass")
        bundle = Path(next(line.removeprefix("Acceptance report: ") for line in msg.splitlines()
                           if line.startswith("Acceptance report: ")))
        require(bundle.is_relative_to(project / "test-results" / "acceptance"), "unexpected acceptance bundle path")
        require(json.loads((bundle / "acceptance.json").read_text())["verdict"] == verdict, "JSON export verdict differs")
        require("**PASS**" in (bundle / "acceptance.md").read_text(), "Markdown export verdict differs")

        async def gate(run):
            return await call("get_test_history", {"release_gate": True, "baseline": "release-smoke",
                                                   "run_id": run["run_id"], "required_tests": [node]})

        require(await gate(verdict) == verdict, "CLI/MCP gate mismatch")
        source.write_text("def test_value():\n    assert 2 + 2 == 5\n", encoding="utf-8")
        failed = await gate(await call("run_tests", {"release_gate_evidence": True}))
        require(failed["status"] == "FAIL" and failed["regressions"] == [node], "regression did not fail")
        source.write_text("import pytest\ndef test_value():\n    pytest.skip('release smoke')\n", encoding="utf-8")
        skipped = await gate(await call("run_tests", {"release_gate_evidence": True}))
        require(skipped["status"] == "BLOCKED" and skipped["required_tests"][0]["outcome"] == "skipped",
                "skipped required test did not block")
    print(f"{expected}: CLI, MCP, frozen schemas, gate outcomes and reports passed")


def verify(dist, expected, snapshot):
    files = sorted(dist.iterdir())
    require(len(files) == 2 and all(p.is_file() and not p.is_symlink() for p in files), "expected exactly two artifact files")
    wheels = [p for p in files if p.suffix == ".whl"]
    sources = [p for p in files if p.name.endswith(".tar.gz")]
    require(len(wheels) == len(sources) == 1, "expected one wheel and one sdist")
    with tempfile.TemporaryDirectory(prefix="mkqa-release-verify-") as tmp:
        root = Path(tmp).resolve()
        for package in (*wheels, *sources):
            print(f"Testing {package.name}", flush=True)
            env = root / package.name
            venv.create(env, with_pip=True)
            python = bins(env) / ("python.exe" if os.name == "nt" else "python")
            project = env / "synthetic"
            project.mkdir()
            subprocess.run([str(python), "-I", "-m", "pip", "install", str(package)], cwd=project, check=True, timeout=240)
            subprocess.run([str(python), "-I", "-m", "pip", "check"], cwd=project, check=True, timeout=30)
            subprocess.run([str(python), "-I", str(Path(__file__).resolve()), "probe", expected, str(snapshot), str(project)],
                           cwd=project, check=True, timeout=420)


def main():
    if len(sys.argv) == 5 and sys.argv[1] == "probe":
        asyncio.run(probe(sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])))
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--snapshot", type=Path, required=True)
    args = parser.parse_args()
    verify(args.dist.resolve(), args.version, args.snapshot.resolve())


if __name__ == "__main__":
    main()
