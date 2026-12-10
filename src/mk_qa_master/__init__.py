"""QA Test Automation MCP Server."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("mk-qa-master")
except PackageNotFoundError:
    # Support imports directly from a source checkout without claiming
    # that an unpublished distribution is installed.
    __version__ = "0+unknown"
