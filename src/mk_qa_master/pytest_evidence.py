"""Record the actual pytest-playwright artifact directory for each test attempt."""

import json
import os
from pathlib import Path
from uuid import uuid4

import pytest


EVIDENCE_DIR_ENV = "MK_QA_MASTER_PYTEST_EVIDENCE_DIR"


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    # A retry can finish without ever asking Playwright for an output path.
    item._mk_qa_evidence_path = None


@pytest.hookimpl(hookwrapper=True)
def pytest_fixture_setup(fixturedef, request):
    result = yield
    if fixturedef.argname == "output_path" and result.excinfo is None:
        path = result.get_result()
        if isinstance(path, (str, os.PathLike)):
            request.node._mk_qa_evidence_path = os.fspath(path)


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_teardown(item, nextitem):
    # Playwright may request output_path lazily in a fixture finalizer.
    yield
    target = os.environ.get(EVIDENCE_DIR_ENV)
    if not target:
        return
    try:
        path = Path(target) / f"{uuid4().hex}.json"
        path.write_text(
            json.dumps(
                {
                    "nodeid": item.nodeid,
                    "attempt": getattr(item, "execution_count", 1),
                    "path": getattr(item, "_mk_qa_evidence_path", None),
                }
            ),
            encoding="utf-8",
        )
    except OSError:
        # Missing evidence is less serious than changing the test verdict.
        pass
