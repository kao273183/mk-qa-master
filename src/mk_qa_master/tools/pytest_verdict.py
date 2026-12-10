"""Verdicts from this plan's own pytest run, not free-form evidence."""

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import config

CRITERION = "pytest_clean_run"


def read_bound_report(
    plan_id: str, created_at: datetime, expected_run_id: str | None
) -> tuple[dict[str, Any] | None, Path | None, str]:
    """Find a runner-authored report. An explicit MCP report_path is not trusted."""
    if expected_run_id is None:
        path = config.REPORT_PATH
    elif re.fullmatch(r"[0-9a-f]{32}", expected_run_id):
        path = config.ARTIFACTS_DIR / "runs" / expected_run_id / "report.json"
    else:
        return None, None, "no_bound_run"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, path, "report_missing"
    except (OSError, ValueError):
        return None, path, "report_invalid"
    if not isinstance(data, dict):
        return None, path, "report_invalid"
    meta = data.get("mk_qa_master_evidence")
    if not isinstance(meta, dict) or meta.get("verification_plan_id") != plan_id:
        return None, path, "report_not_for_plan"
    run_id = meta.get("run_id")
    if (
        not isinstance(run_id, str)
        or not re.fullmatch(r"[0-9a-f]{32}", run_id)
        or (expected_run_id is not None and run_id != expected_run_id)
    ):
        return None, path, "report_not_for_run"
    try:
        started_at = datetime.fromisoformat(meta["started_at"])
        if started_at < created_at:
            return None, path, "report_predates_plan"
    except (KeyError, ValueError, TypeError):
        return None, path, "report_invalid"
    return data, path, ""


def verdict(report: dict[str, Any] | None, blocked_reason: str) -> dict[str, Any]:
    if report is None:
        return {"status": "blocked", "reason": blocked_reason}
    meta = report["mk_qa_master_evidence"]
    code = meta.get("exit_code")
    base = {"run_id": meta["run_id"], "exit_code": code}
    rows = report.get("tests")
    if type(code) is not int or not isinstance(rows, list):
        return {**base, "status": "blocked", "reason": "report_invalid"}
    if code not in {0, 1, 5}:
        return {**base, "status": "blocked", "reason": "runner_incomplete"}

    terminal: dict[str, dict[str, Any]] = {}
    rerun = set()
    known = {"passed", "failed", "error", "skipped", "xfailed", "xpassed", "rerun"}
    for row in rows:
        if not isinstance(row, dict):
            return {**base, "status": "blocked", "reason": "report_invalid"}
        nodeid, outcome = row.get("nodeid"), row.get("outcome")
        if not isinstance(nodeid, str) or not nodeid or not isinstance(outcome, str) or outcome not in known:
            return {**base, "status": "blocked", "reason": "report_invalid"}
        if outcome == "rerun":
            rerun.add(nodeid)
        elif nodeid in terminal:
            return {**base, "status": "blocked", "reason": "ambiguous_test_result"}
        else:
            terminal[nodeid] = row
    if rerun.difference(terminal):
        return {**base, "status": "blocked", "reason": "runner_incomplete"}

    passed = sum(
        row["outcome"] == "passed"
        and isinstance(row.get("call"), dict)
        and row["call"].get("outcome") == "passed"
        for row in terminal.values()
    )
    failed = sum(row["outcome"] in {"failed", "error"} for row in terminal.values())
    counts = {**base, "passed": passed, "failed": failed}
    if code == 1 and failed:
        return {**counts, "status": "failed", "reason": "pytest_failed"}
    reported_passes = sum(row["outcome"] == "passed" for row in terminal.values())
    if code == 1 or failed or passed != reported_passes or (code == 5 and terminal):
        return {**counts, "status": "blocked", "reason": "report_inconsistent"}
    if not passed:
        return {**counts, "status": "blocked", "reason": "no_executed_passes"}
    return {**counts, "status": "passed", "reason": "pytest_clean_run"}
