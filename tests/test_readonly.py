"""The five read-only lock tests from the build brief."""

import re
from pathlib import Path

import pytest
from ib_async import IB

from ngv_tws_mcp import connection, server
from ngv_tws_mcp.config import Settings
from tests.fake_ib import FakeIB

SRC = Path(__file__).resolve().parents[1] / "src" / "ngv_tws_mcp"

TOOL_NAMES = {
    "get_connection_status",
    "get_account_summary",
    "get_account_balances",
    "search_contracts",
    "get_price_snapshot",
    "get_price_history",
    "get_account_positions",
    "get_option_chain",
    "get_option_quotes",
    "get_portfolio_risk",
}


@pytest.mark.parametrize("ib_factory", [IB, FakeIB], ids=["real_ib_async", "fake"])
def test_every_order_method_raises(ib_factory: type) -> None:
    ib = connection.make_read_only(ib_factory())
    for name in connection.IB_ORDER_METHODS:
        with pytest.raises(connection.ReadOnlyViolation):
            getattr(ib, name)()
    for name in connection.CLIENT_ORDER_METHODS:
        with pytest.raises(connection.ReadOnlyViolation):
            getattr(ib.client, name)()


def test_missing_order_method_fails_loudly() -> None:
    ib = FakeIB()
    del FakeIB.exerciseOptions  # simulate an ib_async rename
    try:
        with pytest.raises(RuntimeError, match="exerciseOptions"):
            connection.make_read_only(ib)
    finally:
        FakeIB.exerciseOptions = lambda self, *a, **k: None  # type: ignore[method-assign]


async def test_connection_is_readonly_and_locked() -> None:
    fake = FakeIB()
    conn = connection.Connection(Settings(port=7497, client_id=99), ib_factory=lambda: fake)
    ib = await conn.get()
    assert fake.connect_args is not None
    assert fake.connect_args["readonly"] is True
    assert fake.connect_args["clientId"] == 99
    with pytest.raises(connection.ReadOnlyViolation):
        ib.placeOrder()
    assert fake.order_calls == []


def test_no_order_methods_outside_connection() -> None:
    pattern = re.compile(r"placeOrder|whatIf|cancelOrder|exerciseOptions")
    offenders = [p.name for p in SRC.rglob("*.py") if p.name != "connection.py" and pattern.search(p.read_text())]
    assert offenders == []


async def test_every_tool_is_read_only() -> None:
    tools = await server.mcp.list_tools()
    assert tools
    assert all(t.annotations is not None and t.annotations.read_only_hint is True for t in tools)


async def test_only_brief_tools_are_registered() -> None:
    names = {t.name for t in await server.mcp.list_tools()}
    assert names <= TOOL_NAMES, f"tools not in the brief: {names - TOOL_NAMES}"


@pytest.mark.xfail(strict=True, reason="tools land in build order; drop this marker once all ten exist")
async def test_tool_list_equals_brief() -> None:
    assert {t.name for t in await server.mcp.list_tools()} == TOOL_NAMES
