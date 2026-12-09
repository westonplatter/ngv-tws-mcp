"""Base-layer checks: the package installs and imports. Replaced by real suites as modules land."""

import tomllib
from pathlib import Path

import ngv_tws_mcp

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def test_version_matches_pyproject() -> None:
    project = tomllib.loads(PYPROJECT.read_text())["project"]
    assert ngv_tws_mcp.__version__ == project["version"]
