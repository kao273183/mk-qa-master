"""Export the already-evaluated pytest gate as a local Markdown/JSON pair."""

import json
import os
import re
import shutil
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from .. import config
from ..runners.pytest_playwright import PytestPlaywrightRunner
from .pytest_baseline import _NAME, _RUN_ID

_SCHEMA = "mk-qa-master.acceptance-report.v1"
_SUMMARY = {
    "PASS": "All required tests passed; pytest reported no failures.",
    "FAIL": "The candidate has observed pytest failures or test errors.",
    "BLOCKED": "The required tests or evidence did not satisfy the gate.",
}


def _manifest(verdict: dict, exit_code: int, baseline: str, run_id: str | None, required: list[str], evidence: dict) -> dict:
    required_rows = verdict.get("required_tests")
    listed = {}
    for category, total_key, detail_key in (
        ("failures", "failure_count", "failed_tests"),
        ("regressions", "regression_count", "regressions"),
    ):
        total, rows = verdict.get(total_key), verdict.get(detail_key)
        listed[category] = {
            "total": total,
            "listed": None if rows is None else len(rows),
            "truncated": None if total is None or rows is None else total > len(rows),
        }

    # Resolve only artifacts mapped by the same report that produced the
    # verdict. Links point at existing local files; no traces/logs are copied.
    root = config.PROJECT_ROOT
    links: dict[str, dict[str, str]] = {}
    if required_rows is not None and evidence:
        runner = PytestPlaywrightRunner()
        nodes = dict.fromkeys([row["nodeid"] for row in required_rows] + verdict.get("failed_tests", []))
        expected_run = config.ARTIFACTS_DIR / "runs" / verdict["run_id"] / "playwright"
        for node in nodes:
            for kind, path in runner._find_artifacts(node, {"mk_qa_master_evidence": evidence}).items():
                if not path:
                    continue
                file = Path(path)
                if file.is_relative_to(expected_run) and file.is_relative_to(root):
                    links.setdefault(node, {})[kind] = file.relative_to(root).as_posix()

    return {
        "schema": _SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "gate_exit_code": exit_code,
        "request": {
            "baseline": baseline if _NAME.fullmatch(baseline) else None,
            "run_id": run_id if run_id and _RUN_ID.fullmatch(run_id) else None,
            "required_count": len(required),
        },
        "required_passed": None if required_rows is None else sum(r["outcome"] == "passed" for r in required_rows),
        "detail_counts": listed,
        "artifact_path_base": "QA_PROJECT_ROOT",
        "artifact_refs": links,
        "verdict": verdict,
    }


def _code(value: str) -> str:
    # Display arbitrary parameter IDs without letting them become Markdown
    # links, HTML, layout breaks or invisible direction/format controls.
    value = "".join(
        c if unicodedata.category(c)[0] != "C" and c not in "\u2028\u2029" else ascii(c)[1:-1]
        for c in value
    )
    fence = "`" * (1 + max(map(len, re.findall(r"`+", value)), default=0))
    return f"{fence} {value} {fence}"


def _markdown(data: dict, bundle: Path) -> str:
    v = data["verdict"]
    request = data["request"]
    lines = [
        "# QA acceptance report", "", f"**{v['status']}**: {_SUMMARY[v['status']]}", "",
        f"- Reason: {_code(v['reason'])}",
        f"- Gate exit code: {data['gate_exit_code']}",
        f"- Generated (UTC): {data['generated_at']}",
        f"- Pinned baseline: {_code(request['baseline']) if request['baseline'] else 'Not available'}",
        f"- Baseline run ID: {_code(v['baseline_run_id']) if v.get('baseline_run_id') else 'Not verified'}",
        f"- Candidate run ID: {_code(request['run_id']) if request['run_id'] else 'Not available'}",
        "",
        "This records a local QA gate, not approval to publish or verification of a release artifact.",
        "",
        "## Required tests", "",
    ]
    rows = v.get("required_tests")
    if rows is None:
        lines.append(f"Not evaluated ({request['required_count']} required).")
    else:
        lines.append(f"{data['required_passed']}/{len(rows)} passed.")
        lines.append("")
        lines.extend(f"- **{row['outcome']}**: {_code(row['nodeid'])}" for row in rows)
    for label, key in (("Failures", "failed_tests"), ("Regressions", "regressions")):
        counts = data["detail_counts"][label.lower()]
        lines.extend(("", f"## {label}", ""))
        if counts["total"] is None:
            lines.append("Not evaluated.")
            continue
        if counts["truncated"]:
            lines.append(f"{counts['total']} total; showing {counts['listed']}.")
        else:
            lines.append(f"{counts['total']} total.")
        lines.extend(f"- {_code(nodeid)}" for nodeid in v[key])
    refs = data["artifact_refs"]
    lines.extend(("", "## Local evidence links", ""))
    if not refs:
        lines.append("No verified Playwright artifacts available for the listed tests.")
    else:
        lines.append("Links refer to local files from this candidate run. Files are not copied into this bundle.")
        for nodeid, paths in refs.items():
            links = []
            for kind, ref in paths.items():
                relative = Path(os.path.relpath(config.PROJECT_ROOT / ref, bundle)).as_posix()
                links.append(f"[{kind}]({quote(relative, safe='/')})")
            lines.append(f"- {_code(nodeid)}: " + ", ".join(links))
    return "\n".join(lines) + "\n"


def export(verdict: dict, exit_code: int, baseline: str, run_id: str | None, required: list[str], evidence: dict) -> Path:
    """Write a new private, Git-ignored pair and return its local directory."""
    destination = config.ARTIFACTS_DIR / "acceptance"
    if config.ARTIFACTS_DIR.is_symlink() or destination.is_symlink():
        raise OSError("unsafe acceptance report directory")
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    bundle = Path(tempfile.mkdtemp(prefix="gate-", dir=destination))
    try:
        data = _manifest(verdict, exit_code, baseline, run_id, required, evidence)
        (bundle / "acceptance.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (bundle / "acceptance.md").write_text(_markdown(data, bundle), encoding="utf-8")
    except BaseException:
        shutil.rmtree(bundle, ignore_errors=True)
        raise
    return bundle
