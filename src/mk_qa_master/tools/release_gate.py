"""Read-only verdict for one exact local pytest run and a pinned baseline."""

import argparse
import json
import sys
from datetime import datetime
from typing import Any, Callable

from .. import config
from ..runners import BUILTIN_REGISTRY, current_runner_name
from ..runners.pytest_playwright import PytestPlaywrightRunner
from .pytest_baseline import _RUN_ID, load_baseline
from .pytest_history import _outcomes

_EXIT_CODES = {"PASS": 0, "FAIL": 1, "BLOCKED": 2}
_FAILURES = {"failed", "error"}


def _blocked(reason: str, **details: Any) -> dict:
    return {"status": "BLOCKED", "reason": reason, **details}


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else None


def _policy(baseline: Any, required_tests: Any) -> tuple[dict, dict | None]:
    if BUILTIN_REGISTRY.get(current_runner_name()) is not PytestPlaywrightRunner:
        return _blocked("pytest_runner_required"), None
    if (
        not isinstance(required_tests, list)
        or not 1 <= len(required_tests) <= 500
        or any(
            not isinstance(nodeid, str)
            or "::" not in nodeid
            or not all(nodeid.split("::", 1))
            for nodeid in required_tests
        )
        or len(set(required_tests)) != len(required_tests)
    ):
        return _blocked("explicit_unique_required_node_ids_needed"), None

    pinned = load_baseline(config.HISTORY_DIR, baseline)
    if pinned.get("status") == "blocked":
        return _blocked(pinned["reason"]), None
    previous = _outcomes(pinned["report"])
    if _timestamp(pinned.get("pinned_at")) is None:
        return _blocked("baseline_invalid"), None
    if pinned["report"]["exitcode"] != 0 or not previous or "passed" not in previous.values():
        return _blocked("baseline_not_passing"), None
    return pinned, previous


def check(
    baseline: Any, run_id: Any, required_tests: Any,
    *, on_evidence: Callable[[dict], None] | None = None,
) -> dict:
    pinned, previous = _policy(baseline, required_tests)
    if previous is None:
        return pinned
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
        return _blocked("explicit_run_id_needed")

    context = {"baseline": baseline, "baseline_run_id": pinned["run"]["run_id"], "run_id": run_id}
    if run_id == pinned["run"]["run_id"]:
        return _blocked("run_must_start_after_pin", **context)
    run_dir = config.ARTIFACTS_DIR / "runs" / run_id
    report_path = run_dir / "report.json"
    if any(path.is_symlink() for path in (run_dir.parent, run_dir, report_path)):
        return _blocked("unsafe_run_report_path", **context)
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _blocked("run_report_not_found", **context)
    except (OSError, ValueError):
        return _blocked("run_report_invalid", **context)
    evidence = report.get("mk_qa_master_evidence") if isinstance(report, dict) else None
    if not isinstance(evidence, dict) or evidence.get("run_id") != run_id:
        return _blocked("run_evidence_mismatch", **context)
    started = _timestamp(evidence.get("started_at"))
    if started is None or type(evidence.get("exit_code")) is not int:
        return _blocked("runner_exit_or_start_missing", **context)
    if started <= _timestamp(pinned["pinned_at"]):
        return _blocked("run_must_start_after_pin", **context)

    current = _outcomes(report)
    if current is None or evidence["exit_code"] != report["exitcode"]:
        return _blocked("incomplete_or_inconsistent_run", **context)
    if on_evidence is not None:
        on_evidence(evidence)
    required = [{"nodeid": nodeid, "outcome": current.get(nodeid, "missing")} for nodeid in required_tests]
    failures = sorted(nodeid for nodeid, outcome in current.items() if outcome in _FAILURES)
    regressions = [nodeid for nodeid in failures if previous.get(nodeid) == "passed"]
    details = {
        **context,
        "required_tests": required,
        "failure_count": len(failures),
        "failed_tests": failures[:50],
        "regression_count": len(regressions),
        "regressions": regressions[:50],
    }
    if failures:
        return {"status": "FAIL", "reason": "new_regressions" if regressions else "candidate_failures", **details}
    if any(row["outcome"] != "passed" for row in required):
        return _blocked("required_tests_not_passed", **details)
    return {"status": "PASS", "reason": "required_tests_passed", **details}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="mk-qa-master release-gate")
    sub = parser.add_subparsers(dest="command", required=True)
    check_cmd = sub.add_parser("check", help="Check an existing local run by ID")
    check_cmd.add_argument("--run-id", required=True)
    run_cmd = sub.add_parser("run", help="Run the local pytest suite and check that exact run")
    for command in (check_cmd, run_cmd):
        command.add_argument("--baseline", required=True)
        command.add_argument("--require", action="append", required=True, help="Exact pytest node ID; repeat as needed")
        command.add_argument("--export", action="store_true", help="Write a private local Markdown and JSON bundle")
    args = parser.parse_args(argv)
    evidence: dict = {}
    evidence_hook = evidence.update if args.export else None
    run_id = getattr(args, "run_id", None)
    if args.command == "check":
        verdict = check(args.baseline, run_id, args.require, on_evidence=evidence_hook)
    else:
        verdict, valid = _policy(args.baseline, args.require)
        if valid is not None:
            result = PytestPlaywrightRunner().run_tests(_release_gate_evidence=True)
            run_id = result.get("run_id")
            verdict = check(args.baseline, run_id, args.require, on_evidence=evidence_hook)
    exit_code = _EXIT_CODES[verdict["status"]]
    print(json.dumps(verdict, ensure_ascii=False, indent=2))
    if args.export:
        from .acceptance_report import export

        try:
            bundle = export(verdict, exit_code, args.baseline, run_id, args.require, evidence)
        except (OSError, ValueError, RuntimeError):
            print("Acceptance report export failed; gate verdict is unchanged.", file=sys.stderr)
            return 3
        print(f"Acceptance report: {bundle}", file=sys.stderr)
    return exit_code
