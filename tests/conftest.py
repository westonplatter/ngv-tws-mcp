"""Shared fixtures: a fake TWS wired into the server, and a fixed 'today'."""

from collections.abc import Iterator
from datetime import date

import pytest

from ngv_tws_mcp import contracts, server
from ngv_tws_mcp.config import Settings
from ngv_tws_mcp.connection import Connection
from tests.fake_ib import FakeIB

TODAY = date(2026, 12, 9)


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contracts, "today", lambda: TODAY)


@pytest.fixture
def fake() -> FakeIB:
    return FakeIB()


@pytest.fixture
def wired(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeIB]:
    """Point the server's shared connection at the fake."""
    monkeypatch.setattr(server, "conn", Connection(Settings(request_timeout=0.05), ib_factory=lambda: fake))
    yield fake
