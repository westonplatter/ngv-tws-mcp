"""The IBKR data scan: what it must flag and the one URL shape it must not."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "ibkr_sensitive_data_check.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ibkr_sensitive_data_check", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolves annotations through sys.modules, so register before running.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


check = _load()

# Not a real asset: the digits are arbitrary and split so this file scans clean.
ASSET_ID = "98765" + "4321"
ASSET_URL = f"https://api.github.com/repos/astral-sh/uv/releases/assets/{ASSET_ID}"


def test_a_bare_nine_digit_number_is_flagged() -> None:
    findings = check.scan_text("fixture.json", f'"conId": {ASSET_ID}')
    assert [(f.category, f.value) for f in findings] == [("numeric_id", ASSET_ID)]


def test_a_github_release_asset_url_is_not_flagged() -> None:
    assert check.scan_text("mise.lock", f'url_api = "{ASSET_URL}"') == []


def test_an_id_beside_a_release_asset_url_is_still_flagged() -> None:
    findings = check.scan_text("mise.lock", f'url_api = "{ASSET_URL}" # conId {ASSET_ID}')
    assert [(f.category, f.value, f.line) for f in findings] == [("numeric_id", ASSET_ID, 1)]


def test_other_urls_ending_in_a_number_are_still_flagged() -> None:
    line = f"https://example.com/repos/a/b/releases/assets/{ASSET_ID}"
    assert [f.value for f in check.scan_text("notes.md", line)] == [ASSET_ID]
