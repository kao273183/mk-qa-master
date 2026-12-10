import ast
import importlib.util
import json
import os
import re
import shutil
import subprocess
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from .base import TestRunner
from ..config import PROJECT_ROOT, REPORT_PATH, JUNIT_PATH, ARTIFACTS_DIR, HISTORY_DIR
from ..security import safe_run

_EVIDENCE_ENV = "MK_QA_MASTER_PYTEST_EVIDENCE_DIR"
_EVIDENCE_KEY = "mk_qa_master_evidence"


def _parse_docstrings(file_path: Path) -> dict[str, str]:
    """Read a test .py file and return {func_name: docstring} for every
    function whose docstring is present (parsed via ast — no import / side
    effects). Returns {} on missing file or syntax error.
    """
    try:
        tree = ast.parse(file_path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return {}
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            doc = ast.get_docstring(node)
            if doc:
                out[node.name] = doc.strip()
    return out


# Trace events whose class.method we want to surface as user-visible "steps".
# Real trace.trace (Playwright 1.59+) uses `class` + `method` fields with
# Capitalized class names — not the older `apiName` string. Internal events
# (tracing.*, etc.) get filtered out by simply not matching this pattern.
_STEP_KEEP_PATTERN = re.compile(r"^(Frame|Page|Locator|ElementHandle|BrowserContext|Keyboard|Mouse)\.")


# Detect once at module load — pytest-rerunfailures lets us auto-retry transient
# failures so the optimizer's flake signal is grounded in repeat-confirmed fails.
_HAS_RERUNFAILURES = importlib.util.find_spec("pytest_rerunfailures") is not None


# Optional layout-integrity check — appended to generated tests as a
# commented hint. Catches 跑版（text overflow / hard-px width / container
# escape）at the current viewport. Commented because sites with
# intentional horizontal scrollers would always fail it; user opts in.
_OVERFLOW_HINT = (
    "    # Optional layout sanity (uncomment to catch 跑版: text/element 溢出 container):\n"
    "    # overflow = page.evaluate(\"\"\"() => [...document.querySelectorAll('body *')]\n"
    "    #   .filter(e => {\n"
    "    #     const cs = getComputedStyle(e);\n"
    "    #     if (['auto','scroll'].includes(cs.overflowX) || ['auto','scroll'].includes(cs.overflowY)) return false;\n"
    "    #     return e.scrollWidth > e.clientWidth + 2 || e.scrollHeight > e.clientHeight + 2;\n"
    "    #   }).length\"\"\")\n"
    "    # expect(overflow).to_equal(0)\n"
)


TEST_TEMPLATE = '''from playwright.sync_api import Page, expect


def test_{slug}(page: Page):
    """{description}"""
    # TODO: 由 Claude 補完實作
    page.goto("https://example.com")
    expect(page).to_have_title("Example Domain")
'''


# Sample values keyed by input type — used when smart-generating from an
# analyze_url form module so the resulting test is runnable without manual fills.
_SAMPLE_VALUES = {
    "email": "test@example.com",
    "password": "TestPass123!",
    "tel": "0912345678",
    "phone": "0912345678",
    "url": "https://example.com",
    "number": "1",
    "search": "test query",
    "text": "test value",
    "textarea": "Sample input",
    "date": "2026-01-01",
}


class PytestPlaywrightRunner(TestRunner):
    name = "pytest-playwright"

    def list_tests(self) -> str:
        result = safe_run(["pytest", "--collect-only", "-q"], cwd=PROJECT_ROOT)
        return result.stdout or result.stderr

    def _base_cmd(self, browser: str, run_dir: Path) -> list[str]:
        cmd = [
            "pytest",
            "-p", "mk_qa_master.pytest_evidence",
            f"--browser={browser}",
            # always-on: reporter surfaces pass-state screenshots + step lists,
            # not just failures. Video stays retain-on-failure (heavy + only
            # useful for debugging breaks); tracing has to be on for step
            # extraction even on passes.
            "--screenshot=on",
            "--video=retain-on-failure",
            "--tracing=on",
            f"--output={run_dir / 'playwright'}",
            "--json-report",
            f"--json-report-file={run_dir / 'report.json'}",
            f"--junitxml={run_dir / 'junit.xml'}",
        ]
        if _HAS_RERUNFAILURES:
            cmd += ["--reruns", "1", "--reruns-delay", "0"]
        return cmd

    def _run(self, browser: str, extra: list[str], verification_plan_id: str | None = None):
        started_at = datetime.now(timezone.utc).isoformat()
        run_id = uuid4().hex
        run_dir = (ARTIFACTS_DIR / "runs" / run_id).resolve()
        records = run_dir / "evidence"
        records.mkdir(parents=True)
        env = os.environ.copy()
        # pytest can run from a different virtual environment than the MCP server.
        package_root = str(Path(__file__).resolve().parents[2])
        env["PYTHONPATH"] = os.pathsep.join(
            p for p in (package_root, env.get("PYTHONPATH")) if p
        )
        env[_EVIDENCE_ENV] = str(records)
        result = safe_run(self._base_cmd(browser, run_dir) + extra, cwd=PROJECT_ROOT, env=env)

        run_report = run_dir / "report.json"
        try:
            data = json.loads(run_report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict):
            data[_EVIDENCE_KEY] = {
                "run_id": run_id,
                "started_at": started_at,
                "exit_code": result.returncode,
                "directories": self._evidence_directories(records, run_dir / "playwright"),
            }
            if verification_plan_id:
                data[_EVIDENCE_KEY].update(
                    verification_plan_id=verification_plan_id,
                )
            payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self._publish_file(run_report, payload, run_id)
            self._publish_file(REPORT_PATH, payload, run_id)
        else:
            REPORT_PATH.unlink(missing_ok=True)
        junit = run_dir / "junit.xml"
        if junit.is_file():
            self._publish_file(JUNIT_PATH, junit.read_bytes(), run_id)
        else:
            JUNIT_PATH.unlink(missing_ok=True)
        if isinstance(data, dict):
            self._archive_report(run_report)
        return result, run_id

    @staticmethod
    def _publish_file(path: Path, content: bytes, run_id: str) -> None:
        temp = path.with_name(f".{path.name}.{run_id}.tmp")
        try:
            temp.write_bytes(content)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)

    @staticmethod
    def _evidence_directories(records: Path, output: Path) -> dict[str, str]:
        """Use exact node IDs and fail closed on ambiguous paths or retries."""
        attempts: dict[str, list[tuple[int, str | None]]] = {}
        path_counts: dict[str, int] = {}
        for record in records.glob("*.json"):
            try:
                entry = json.loads(record.read_text(encoding="utf-8"))
                nodeid, attempt, path = entry["nodeid"], entry["attempt"], entry["path"]
                if not isinstance(nodeid, str) or not isinstance(attempt, int):
                    continue
                rel = None
                if isinstance(path, str):
                    resolved = Path(path).resolve()
                    if resolved != output and resolved.is_relative_to(output):
                        rel = resolved.relative_to(output).as_posix()
                        # Case-insensitive collisions matter on macOS and Windows.
                        key = rel.casefold()
                        path_counts[key] = path_counts.get(key, 0) + 1
                attempts.setdefault(nodeid, []).append((attempt, rel))
            except (OSError, ValueError, KeyError, TypeError, RuntimeError):
                continue
        result: dict[str, str] = {}
        for nodeid, seen in attempts.items():
            newest = max(attempt for attempt, _ in seen)
            latest = [rel for attempt, rel in seen if attempt == newest]
            if len(latest) == 1 and latest[0] is not None:
                rel = latest[0]
                if path_counts[rel.casefold()] == 1:
                    result[nodeid] = rel
        return result

    def run_tests(self, filter=None, **kwargs) -> dict:
        extra = ["--headed"] if kwargs.get("headed") else []
        if filter:
            extra.extend(["-k", filter])
        plan_id = kwargs.get("_verification_plan_id")
        result, run_id = self._run(kwargs.get("browser", "chromium"), extra, plan_id)
        response = {
            "exit_code": result.returncode,
            "stdout_tail": result.stdout[-2000:],
            "stderr_tail": result.stderr[-1000:],
            "retry_enabled": _HAS_RERUNFAILURES,
        }
        if plan_id:
            response["_verification_run_id"] = run_id
        if kwargs.get("_release_gate_evidence") is True:
            response["run_id"] = run_id
        return response

    def run_failed(self) -> dict:
        result, _ = self._run("chromium", ["--lf"])
        return {
            "exit_code": result.returncode,
            "stdout_tail": result.stdout[-2000:],
            "retry_enabled": _HAS_RERUNFAILURES,
        }

    def get_report_summary(self) -> dict:
        if not REPORT_PATH.exists():
            return {"error": "找不到報告，請先執行 run_tests"}
        data = json.loads(REPORT_PATH.read_text())
        summary = data.get("summary", {})
        # Count tests that needed a retry to pass — flake-in-this-run signal.
        # pytest-rerunfailures emits two records for the same nodeid: first a
        # "rerun" outcome, then the final outcome.
        seen_rerun: set[str] = set()
        flaky_in_run = 0
        for t in data.get("tests", []) or []:
            nodeid = t.get("nodeid")
            if t.get("outcome") == "rerun" and nodeid:
                seen_rerun.add(nodeid)
            elif t.get("outcome") == "passed" and nodeid in seen_rerun:
                flaky_in_run += 1
        return {
            "total": summary.get("total", 0),
            "passed": summary.get("passed", 0),
            "failed": summary.get("failed", 0),
            "skipped": summary.get("skipped", 0),
            "flaky_in_run": flaky_in_run,
            "duration": data.get("duration"),
        }

    def get_failure_details(self, test_id=None) -> list[dict]:
        if not REPORT_PATH.exists():
            return [{"error": "找不到報告"}]
        data = json.loads(REPORT_PATH.read_text())
        failures = [t for t in data.get("tests", []) if t.get("outcome") == "failed"]
        if test_id:
            failures = [t for t in failures if test_id in t.get("nodeid", "")]
        return [
            {
                "nodeid": t["nodeid"],
                "message": t.get("call", {}).get("longrepr", ""),
                "duration": t.get("call", {}).get("duration"),
                **self._find_artifacts(t["nodeid"], data),
            }
            for t in failures
        ]

    def _find_artifacts(self, nodeid: str, report: dict) -> dict:
        """Look up only artifacts associated with this run and exact node ID."""
        out: dict[str, str | None] = {"screenshot": None, "trace": None, "video": None}
        evidence = report.get(_EVIDENCE_KEY)
        if not isinstance(evidence, dict):
            # Legacy reports have no reliable association; do not guess.
            return out
        run_id = evidence.get("run_id")
        directories = evidence.get("directories")
        if not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{32}", run_id):
            return out
        relative = directories.get(nodeid) if isinstance(directories, dict) else None
        if not isinstance(relative, str):
            return out
        try:
            root = (ARTIFACTS_DIR / "runs").resolve()
            output = root / run_id / "playwright"
            folder = output / relative
            if not folder.is_relative_to(output) or folder == output or folder.resolve() != folder:
                return out
            for kind, pattern in (("screenshot", "*.png"), ("trace", "trace*.zip"), ("video", "*.webm")):
                for candidate in sorted(folder.glob(pattern)):
                    if not candidate.is_symlink() and candidate.is_file():
                        out[kind] = str(candidate)
                        break
        except (OSError, RuntimeError, ValueError):
            # A broken or stale artifact reference is not proof of a test result.
            pass
        return out

    def _archive_report(self, report_path: Path) -> None:
        """Snapshot report.json + write a fresh optimization-plan.md.

        Why: the optimizer's whole value is being up-to-date right after the run
        finishes. Hooking here means callers don't have to remember an extra step.
        Lazy import avoids a circular dependency at module-load time.
        """
        if not report_path.exists():
            return
        try:
            HISTORY_DIR.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            shutil.copy2(report_path, HISTORY_DIR / f"{stamp}.json")
        except OSError:
            pass
        try:
            from ..tools import optimizer
            optimizer.write_plan()
        except Exception:
            # Optimizer failures should never block test running.
            pass

    def get_all_test_details(self) -> list[dict]:
        """Per-test details (outcome / duration / artifacts / steps / title).

        `title` comes from the test function's docstring — that's the most
        readable "case name" we have. Falls back to None when no docstring is
        present, and the reporter then shows the nodeid alone.

        The reporter uses this to render pass + fail sections in one pass.
        `rerun` records are skipped — pytest-rerunfailures emits them as a
        pre-marker before the final outcome and we don't want them shown as
        their own test.
        """
        if not REPORT_PATH.exists():
            return []
        try:
            data = json.loads(REPORT_PATH.read_text())
        except (OSError, json.JSONDecodeError):
            return []
        # Cache docstring extraction per file: typical suite has many tests in
        # the same .py, so re-parsing each time would scale poorly.
        docstring_cache: dict[Path, dict[str, str]] = {}
        results: list[dict] = []
        for t in data.get("tests", []) or []:
            nodeid = t.get("nodeid")
            outcome = t.get("outcome")
            if not nodeid or outcome == "rerun":
                continue
            artifacts = self._find_artifacts(nodeid, data)
            results.append({
                "nodeid": nodeid,
                "title": self._docstring_for(nodeid, docstring_cache),
                "outcome": outcome,
                "duration": (t.get("call") or {}).get("duration"),
                "message": (t.get("call") or {}).get("longrepr", "") if outcome == "failed" else "",
                "steps": self._extract_steps(artifacts.get("trace")),
                **artifacts,
            })
        return results

    def _docstring_for(self, nodeid: str, cache: dict[Path, dict[str, str]]) -> str | None:
        """Look up the test function's docstring as the human-readable case name.

        nodeid forms handled:
          - tests/x.py::test_y
          - tests/x.py::TestSuite::test_y       (class-based)
          - tests/x.py::test_y[param-id]        (parametrize)
        We walk all FunctionDef/AsyncFunctionDef in the file (cheap, cached)
        and key by bare function name. Parametrize IDs and class scoping
        share the same source function, so collapsing both to the function
        name is the right move.
        """
        file_part, _, suffix = nodeid.partition("::")
        if not file_part or not suffix:
            return None
        func_name = suffix.split("::")[-1].split("[")[0]
        file_path = PROJECT_ROOT / file_part
        if file_path not in cache:
            cache[file_path] = _parse_docstrings(file_path)
        return cache[file_path].get(func_name)

    def _extract_steps(self, trace_zip_path: str | None) -> list[dict]:
        """Parse trace.zip → list of {api, title} user-facing actions.

        Real trace.trace (Playwright 1.59+) emits one `before` event per call
        with `class` + `method` fields (no more `apiName`). We only take
        `before` events — `after` events repeat the callId with timing/error
        data we don't currently surface. callId dedup is no longer strictly
        needed but kept as a safety net for older trace formats.
        """
        if not trace_zip_path:
            return []
        p = Path(trace_zip_path)
        if not p.is_file():
            return []
        seen_ids: set[str] = set()
        steps: list[dict] = []
        try:
            with zipfile.ZipFile(p) as z:
                target = next(
                    (n for n in z.namelist() if n.endswith("trace.trace")),
                    None,
                )
                if not target:
                    return []
                with z.open(target) as f:
                    for raw in f:
                        try:
                            ev = json.loads(raw.decode("utf-8", "replace"))
                        except json.JSONDecodeError:
                            continue
                        if ev.get("type") != "before":
                            continue
                        cls = ev.get("class") or ""
                        method = ev.get("method") or ""
                        if not cls or not method:
                            continue
                        api = f"{cls}.{method}"
                        if not _STEP_KEEP_PATTERN.match(api):
                            continue
                        call_id = ev.get("callId") or ""
                        if call_id and call_id in seen_ids:
                            continue
                        if call_id:
                            seen_ids.add(call_id)
                        steps.append({
                            "api": api,
                            "title": ev.get("title") or api,
                        })
        except (zipfile.BadZipFile, OSError):
            return []
        return steps

    def compare_latest_runs(self, baseline: str | None = None) -> dict:
        from ..tools.pytest_history import compare_latest

        if baseline is not None:
            from ..tools.pytest_baseline import compare_to_baseline

            return compare_to_baseline(HISTORY_DIR, baseline, self._find_artifacts)
        return compare_latest(HISTORY_DIR, self._find_artifacts)

    def get_history(self, limit: int = 10) -> list[dict]:
        if not HISTORY_DIR.exists():
            return []
        files = sorted(HISTORY_DIR.glob("*.json"), reverse=True)[:limit]
        history: list[dict] = []
        for f in reversed(files):  # oldest first for natural trend reading
            try:
                data = json.loads(f.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            summary = data.get("summary", {}) or {}
            total = summary.get("total", 0) or 0
            passed = summary.get("passed", 0) or 0
            history.append({
                "file": f.name,
                "timestamp": f.stem,
                "total": total,
                "passed": passed,
                "failed": summary.get("failed", 0) or 0,
                "skipped": summary.get("skipped", 0) or 0,
                "duration": data.get("duration"),
                "pass_rate": (passed / total * 100) if total else 0,
            })
        return history

    def generate_test(
        self,
        description: str,
        filename: str,
        url: str | None = None,
        module: dict | None = None,
        business_context: str | None = None,
    ) -> str:
        if not filename.startswith("test_"):
            filename = f"test_{filename}"
        if not filename.endswith(".py"):
            filename += ".py"
        slug = filename.replace("test_", "").replace(".py", "")

        # If caller hands us a module from analyze_url, render a runnable
        # skeleton with concrete selectors instead of a `# TODO` stub.
        if isinstance(module, dict) and module.get("kind") == "form":
            content = self._render_form_test(description, slug, url, module, business_context)
        elif isinstance(module, dict):
            content = self._render_generic_module_test(description, slug, url, module, business_context)
        else:
            content = self._render_basic_test(description, slug, business_context)

        target = PROJECT_ROOT / filename
        target.write_text(content)
        return f"已產生 {target}，內容：\n\n{content}"

    def _business_context_block(self, business_context: str | None) -> str:
        """Indented `# Business context:` comment block for inside a test fn.

        Why a comment vs a docstring: the docstring slot is already the case
        name (single-line summary). Business context is supplementary
        detail — putting it as comments keeps it visible in the source but
        out of the way of automated docstring tooling / report headers.
        """
        if not business_context or not str(business_context).strip():
            return ""
        lines = ["    # Business context:"]
        for raw in str(business_context).strip().splitlines():
            stripped = raw.rstrip()
            lines.append(f"    # {stripped}" if stripped else "    #")
        return "\n".join(lines) + "\n"

    def _render_basic_test(self, description: str, slug: str, business_context: str | None) -> str:
        bc = self._business_context_block(business_context)
        return (
            "from playwright.sync_api import Page, expect\n\n\n"
            f"def test_{slug}(page: Page):\n"
            f"    {description!r}\n"
            f"{bc}"
            "    # TODO: 由 Claude 補完實作\n"
            '    page.goto("https://example.com")\n'
            '    expect(page).to_have_title("Example Domain")\n'
            f"{_OVERFLOW_HINT}"
        )

    def _render_form_test(self, description: str, slug: str, url: str | None, module: dict, business_context: str | None = None) -> str:
        sel = module.get("selectors") or {}
        fields = sel.get("fields") or []
        submit = sel.get("submit")
        fill_lines: list[str] = []
        for f in fields:
            s = f.get("selector")
            if not s:
                continue
            kind = (f.get("type") or "").lower()
            if kind == "select":
                fill_lines.append(f"    page.locator({s!r}).select_option(index=1)")
            elif kind in ("checkbox", "radio"):
                fill_lines.append(f"    page.locator({s!r}).check()")
            else:
                value = _SAMPLE_VALUES.get(kind, "test value")
                fill_lines.append(f"    page.locator({s!r}).fill({value!r})")
        fills_body = "\n".join(fill_lines) if fill_lines else "    # No fillable fields detected"
        submit_body = (
            f"    page.locator({submit!r}).click()" if submit
            else "    # No submit button detected"
        )
        tcs = module.get("candidate_tcs") or []
        tc_block = "\n".join(f"    # TC: {tc}" for tc in tcs[:3])
        goto_url = url or "https://example.com"
        # description goes on the *function* docstring so the HTML reporter
        # picks it up as the case name. Module docstring keeps just the
        # auto-gen trace for grep-ability.
        bc = self._business_context_block(business_context)
        return (
            f'"""Auto-generated from analyze_url module: {module.get("name", "(unnamed)")} (kind=form)"""\n'
            "from playwright.sync_api import Page, expect\n\n\n"
            f"def test_{slug}(page: Page):\n"
            f"    {description!r}\n"
            f"{bc}"
            f"    page.goto({goto_url!r})\n"
            f"{fills_body}\n"
            f"{submit_body}\n"
            + (f"{tc_block}\n" if tc_block else "")
            + "    # TODO: 補上實際斷言，例如：\n"
              "    # expect(page).to_have_url(...)\n"
              '    # expect(page.get_by_text("成功")).to_be_visible()\n'
            + _OVERFLOW_HINT
        )

    def _render_generic_module_test(self, description: str, slug: str, url: str | None, module: dict, business_context: str | None = None) -> str:
        kind = module.get("kind", "unknown")
        sel = module.get("selectors") or {}
        target_sel = sel.get("container") or sel.get("trigger") or "body"
        tcs = module.get("candidate_tcs") or []
        tc_block = "\n".join(f"    # TC: {tc}" for tc in tcs[:3])
        goto_url = url or "https://example.com"
        bc = self._business_context_block(business_context)
        return (
            f'"""Auto-generated from analyze_url module: {module.get("name", "(unnamed)")} (kind={kind})"""\n'
            "from playwright.sync_api import Page, expect\n\n\n"
            f"def test_{slug}(page: Page):\n"
            f"    {description!r}\n"
            f"{bc}"
            f"    page.goto({goto_url!r})\n"
            f"    target = page.locator({target_sel!r})\n"
            "    expect(target).to_be_visible()\n"
            + (f"{tc_block}\n" if tc_block else "")
            + "    # TODO: 補上實際互動與斷言\n"
            + _OVERFLOW_HINT
        )

    def codegen(self, url: str, output: str = "recorded_test.py") -> str:
        target = PROJECT_ROOT / output
        subprocess.run(
            ["playwright", "codegen", "-o", str(target), url],
            cwd=PROJECT_ROOT,
        )
        return f"錄製完成，已存至 {target}"
