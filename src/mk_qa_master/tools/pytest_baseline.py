"""Local, named snapshots of a pytest run; no raw logs or report bodies."""

import argparse
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .. import config
from .pytest_history import _outcomes, archived_runs, compare_reports

_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_RUN_ID = re.compile(r"[0-9a-f]{32}")
_SCHEMA = "mk-qa-master.pytest-baseline.v1"


def _baseline_path(history_dir: Path, name: str) -> Path | None:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        return None
    return history_dir.parent.resolve() / "baselines" / f"{name}.json"


def _blocked(reason: str) -> dict[str, Any]:
    return {"status": "blocked", "reason": reason}


def pin(
    history_dir: Path, name: str, *, run_id: str | None = None, replace: bool = False
) -> dict[str, Any]:
    path = _baseline_path(history_dir, name)
    if path is None:
        return _blocked("invalid_baseline_name")
    if path.parent.is_symlink() or path.is_symlink():
        return _blocked("unsafe_baseline_path")
    if path.exists() and not replace:
        return _blocked("baseline_exists")
    if run_id is not None and (not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id)):
        return _blocked("invalid_run_id")
    selected = next(
        (entry for entry in archived_runs(history_dir) if run_id is None or entry[0]["run_id"] == run_id),
        None,
    )
    if selected is None:
        return _blocked("pytest_run_not_found")
    meta, report = selected
    outcomes = _outcomes(report)
    if not outcomes or not any(outcome in {"passed", "failed"} for outcome in outcomes.values()):
        return _blocked("no_usable_executed_tests")

    # Store an immutable comparison projection, not captured stdout, test
    # messages or the report's environment. Artifact references remain local.
    rows = []
    for nodeid, outcome in sorted(outcomes.items()):
        row: dict[str, Any] = {"nodeid": nodeid, "outcome": outcome}
        if outcome == "not_executed":
            row["outcome"] = "passed"  # no call stage; decoder restores not_executed
        elif outcome == "passed":
            row["call"] = {"outcome": "passed"}
        rows.append(row)
    source_dirs = report["mk_qa_master_evidence"].get("directories")
    dirs = (
        {k: v for k, v in source_dirs.items() if k in outcomes and isinstance(v, str)}
        if isinstance(source_dirs, dict)
        else {}
    )
    snapshot = {
        "schema": _SCHEMA,
        "name": name,
        "pinned_at": datetime.now(timezone.utc).isoformat(),
        "run": meta,
        "report": {
            "exitcode": report["exitcode"],
            "tests": rows,
            "mk_qa_master_evidence": {"run_id": meta["run_id"], "directories": dirs},
        },
    }
    tmp_path = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            json.dump(snapshot, tmp, ensure_ascii=False)
        if replace:
            tmp_path.replace(path)
        else:
            # Atomic create without silently replacing an existing baseline.
            os.link(tmp_path, path)
    except FileExistsError:
        return _blocked("baseline_exists")
    except OSError:
        return _blocked("baseline_write_failed")
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
    return {"status": "pinned", "baseline": name, **meta, "pinned_at": snapshot["pinned_at"]}


def load_baseline(history_dir: Path, name: str) -> dict[str, Any]:
    path = _baseline_path(history_dir, name)
    if path is None:
        return _blocked("invalid_baseline_name")
    if path.parent.is_symlink() or path.is_symlink():
        return _blocked("unsafe_baseline_path")
    try:
        pinned = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _blocked("baseline_not_found")
    except (OSError, ValueError):
        return _blocked("baseline_invalid")
    if not isinstance(pinned, dict) or pinned.get("schema") != _SCHEMA or pinned.get("name") != name:
        return _blocked("baseline_invalid")
    meta, report = pinned.get("run"), pinned.get("report")
    if not isinstance(meta, dict) or not isinstance(report, dict):
        return _blocked("baseline_invalid")
    run_id, filename = meta.get("run_id"), meta.get("report")
    report_evidence = report.get("mk_qa_master_evidence")
    if (
        not isinstance(run_id, str)
        or not _RUN_ID.fullmatch(run_id)
        or not isinstance(filename, str)
        or not isinstance(report_evidence, dict)
        or report_evidence.get("run_id") != run_id
        or not _outcomes(report)
    ):
        return _blocked("baseline_invalid")
    return pinned


def compare_to_baseline(
    history_dir: Path,
    name: str,
    find_artifacts: Callable[[str, dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    pinned = load_baseline(history_dir, name)
    if pinned.get("status") == "blocked":
        return pinned
    meta, report = pinned["run"], pinned["report"]
    run_id, filename = meta["run_id"], meta["report"]
    current = next(archived_runs(history_dir), None)
    if current is None or current[0]["run_id"] == run_id or current[0]["report"] <= filename:
        return {**_blocked("no_run_after_baseline"), "baseline": {**meta, "name": name}}
    return compare_reports(({**meta, "name": name}, report), current, find_artifacts)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="mk-qa-master baseline")
    sub = parser.add_subparsers(dest="command", required=True)
    pin_cmd = sub.add_parser("pin", help="Freeze an existing local pytest run by name")
    pin_cmd.add_argument("name")
    selection = pin_cmd.add_mutually_exclusive_group(required=True)
    selection.add_argument("--latest", action="store_true", help="Pin the latest archived pytest run")
    selection.add_argument("--run-id", help="Pin this exact archived pytest run")
    pin_cmd.add_argument("--replace", action="store_true", help="Explicitly replace an existing baseline")
    args = parser.parse_args(argv)
    output = pin(config.HISTORY_DIR, args.name, run_id=args.run_id, replace=args.replace)
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0 if output["status"] == "pinned" else 1
