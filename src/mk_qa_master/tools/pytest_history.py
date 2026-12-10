"""Compare the latest two archived pytest runs by exact test ID."""

import json
import re
from itertools import islice
from pathlib import Path
from typing import Any, Callable, Iterator

_CATEGORIES = (
    "new_failures",
    "fixed",
    "still_failing",
    "not_run",
    "failures_without_baseline",
    "not_comparable",
)
_DETAIL_LIMIT = 50
_TERMINAL = {"passed", "failed", "error", "skipped", "xfailed", "xpassed"}


def archived_runs(history_dir: Path) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    """Yield distinct run-scoped pytest archives, newest first."""
    seen = set()
    for file in sorted(history_dir.glob("*.json"), reverse=True):
        if file.is_symlink():
            continue
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        meta = data.get("mk_qa_master_evidence") if isinstance(data, dict) else None
        run_id = meta.get("run_id") if isinstance(meta, dict) else None
        if not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{32}", run_id) or run_id in seen:
            continue
        seen.add(run_id)
        yield {"run_id": run_id, "report": file.name, "exit_code": data.get("exitcode")}, data


def _outcomes(data: dict[str, Any]) -> dict[str, str] | None:
    code, tests = data.get("exitcode"), data.get("tests")
    if type(code) is not int or code not in {0, 1, 5} or not isinstance(tests, list):
        return None
    final: dict[str, str] = {}
    retried = set()
    for row in tests:
        if not isinstance(row, dict):
            return None
        nodeid, outcome = row.get("nodeid"), row.get("outcome")
        if not isinstance(nodeid, str) or not nodeid or not isinstance(outcome, str):
            return None
        if outcome == "rerun" and nodeid not in final:
            retried.add(nodeid)
            continue
        if nodeid in final or outcome not in _TERMINAL:
            return None
        call = row.get("call")
        # A setup-only success is not proof the test function executed.
        if outcome == "passed" and (not isinstance(call, dict) or call.get("outcome") != "passed"):
            outcome = "not_executed"
        final[nodeid] = outcome
    if retried.difference(final) or (code == 5 and final):
        return None
    if (code == 1) != any(value in {"failed", "error"} for value in final.values()):
        return None
    return final


def _category(old: str | None, new: str | None) -> str | None:
    failures = {"failed", "error"}
    if new in failures:
        if old == "passed":
            return "new_failures"
        if old in failures:
            return "still_failing"
        return "failures_without_baseline"
    if new == "passed" and old in failures:
        return "fixed"
    if new in {None, "skipped", "not_executed"}:
        return "not_run"
    if new in {"xfailed", "xpassed"}:
        return "not_comparable"
    return None


def compare_latest(
    history_dir: Path,
    find_artifacts: Callable[[str, dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    """Keep absent or skipped IDs distinct from passing; look up evidence only in its run."""
    pair = list(islice(archived_runs(history_dir), 2))
    if len(pair) != 2:
        return {
            "status": "blocked",
            "reason": "need_two_archived_pytest_runs",
            "available": len(pair),
        }
    current, baseline = pair
    return compare_reports(baseline, current, find_artifacts)


def compare_reports(
    baseline: tuple[dict[str, Any], dict[str, Any]],
    current: tuple[dict[str, Any], dict[str, Any]],
    find_artifacts: Callable[[str, dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    current_meta, current_report = current
    baseline_meta, baseline_report = baseline
    latest, previous = _outcomes(current_report), _outcomes(baseline_report)
    result = {"baseline": baseline_meta, "current": current_meta}
    if previous is None or latest is None:
        return {
            **result,
            "status": "blocked",
            "reason": "incomplete_or_ambiguous_pytest_report",
            "unusable": [label for label, data in (("baseline", previous), ("current", latest)) if data is None],
        }

    counts = dict.fromkeys(_CATEGORIES, 0)
    details: dict[str, list[dict[str, Any]]] = {key: [] for key in _CATEGORIES}
    for nodeid in sorted(previous.keys() | latest.keys()):
        old, new = previous.get(nodeid), latest.get(nodeid)
        key = _category(old, new)
        if key is None:
            continue
        counts[key] += 1
        if len(details[key]) >= _DETAIL_LIMIT:
            continue
        row: dict[str, Any] = {
            "nodeid": nodeid,
            "baseline_outcome": old,
            "current_outcome": new,
        }
        if new in {"failed", "error"}:
            row["current_evidence"] = find_artifacts(nodeid, current_report)
        elif key == "fixed":
            row["baseline_evidence"] = find_artifacts(nodeid, baseline_report)
        details[key].append(row)
    return {
        **result,
        "status": "compared",
        "matched_ids": len(previous.keys() & latest.keys()),
        "counts": counts,
        **details,
        "truncated": [key for key, count in counts.items() if count > _DETAIL_LIMIT],
    }
