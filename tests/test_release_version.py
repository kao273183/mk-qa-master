"""Guard release metadata without changing the frozen MCP tool schemas."""

import asyncio
import json
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import re

import mk_qa_master
from mk_qa_master.server import _initialization_options


def test_plugin_versions_match_package_manifest():
    root = Path(__file__).resolve().parents[1]
    # Avoid adding a TOML dependency on Python 3.10 just for this single field.
    source = (root / "pyproject.toml").read_text(encoding="utf-8")
    project = source.split("[project]\n", 1)[1].split("\n[", 1)[0]
    expected = re.search(r'^version\s*=\s*"([^"]+)"$', project, re.MULTILINE)
    assert expected
    for name in (".claude-plugin", ".codex-plugin"):
        plugin = json.loads((root / name / "plugin.json").read_text(encoding="utf-8"))
        assert plugin["version"] == expected.group(1)


def test_server_reports_its_own_distribution_version():
    try:
        expected = version("mk-qa-master")
    except PackageNotFoundError:
        expected = "0+unknown"
    assert mk_qa_master.__version__ == expected

    async def initialize_version():
        return _initialization_options().server_version

    assert asyncio.run(initialize_version()) == expected
