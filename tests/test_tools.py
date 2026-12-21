"""Tools called through the MCP SDK's in-memory client against the fake."""

import asyncio
import json
from typing import Any

from mcp import Client

from ngv_tws_mcp import server
from tests.fake_ib import ACCOUNT, FakeIB


async def call(name: str, args: dict[str, Any] | None = None) -> tuple[bool, Any]:
    async with Client(server.mcp) as client:
        result = await client.call_tool(name, args or {})
    text = result.content[0].text  # type: ignore[union-attr]
    return result.is_error, (text if result.is_error else json.loads(text))


async def test_get_connection_status(wired: FakeIB) -> None:
    is_error, out = await call("get_connection_status")
    assert not is_error
    assert out["connected"] is True and out["accounts"] == [ACCOUNT]
    assert wired.connect_args is not None and wired.connect_args["readonly"] is True


async def test_search_contracts_future(wired: FakeIB) -> None:
    is_error, out = await call("search_contracts", {"symbol": "/mes"})
    assert not is_error
    assert out["symbol"] == "MES" and out["count"] == 2
    first = out["contracts"][0]
    assert first["local_symbol"] == "MESZ6" and first["multiplier"] == 5.0 and isinstance(first["con_id"], int)


async def test_search_contracts_error_is_readable(wired: FakeIB) -> None:
    is_error, text = await call("search_contracts", {"symbol": "XYZ", "sec_type": "FUT"})
    assert is_error and "not in the futures table" in text


async def test_search_contracts_times_out_readably(wired: FakeIB) -> None:
    wired.hang.add("reqContractDetailsAsync")
    is_error, text = await call("search_contracts", {"symbol": "MES"})
    assert is_error and "did not answer the contract search request" in text


async def test_get_price_snapshot_future(wired: FakeIB) -> None:
    is_error, out = await call("get_price_snapshot", {"symbol": "MES"})
    assert not is_error
    assert out["local_symbol"] == "MESZ6" and out["multiplier"] == 5.0
    assert out["bid"] == 7206.25 and out["mid"] == 7206.375 and out["change"] == -58.0
    assert out["data"] == "delayed"  # served delayed although the session asked for live


async def test_get_price_snapshot_times_out_readably(wired: FakeIB) -> None:
    wired.hang.add("reqTickersAsync")
    is_error, text = await call("get_price_snapshot", {"symbol": "AAPL"})
    assert is_error and "did not answer the price snapshot request within 0.05 seconds" in text


async def test_get_account_summary(wired: FakeIB) -> None:
    is_error, out = await call("get_account_summary")
    assert not is_error
    assert out["account"] == ACCOUNT and out["currency"] == "USD"
    assert out["net_liquidation"] == 1000000.0 and out["unrealized_pnl"] == -250.5


async def test_get_account_summary_unknown_account_is_readable(wired: FakeIB) -> None:
    is_error, text = await call("get_account_summary", {"account": "U9999999"})
    assert is_error and "TWS does not manage account U9999999" in text


async def test_get_account_summary_times_out_readably(wired: FakeIB) -> None:
    wired.hang.add("accountSummaryAsync")
    is_error, text = await call("get_account_summary")
    assert is_error and "did not answer the account summary request" in text


async def test_get_account_balances(wired: FakeIB) -> None:
    is_error, out = await call("get_account_balances")
    assert not is_error
    assert out["account"] == ACCOUNT and out["base_currency"] == "USD"
    assert [row["currency"] for row in out["balances"]] == ["BASE", "EUR", "USD"]
    assert out["balances"][0]["cash_balance"] == 990000.0 and out["balances"][0]["settled_cash"] == 990000.0


async def test_get_account_balances_unknown_account_is_readable(wired: FakeIB) -> None:
    is_error, text = await call("get_account_balances", {"account": "U9999999"})
    assert is_error and "TWS does not manage account U9999999" in text


async def test_get_account_balances_times_out_readably(wired: FakeIB) -> None:
    wired.hang.add("reqAccountUpdatesAsync")
    is_error, text = await call("get_account_balances")
    assert is_error and "did not answer the account balances request" in text


async def test_get_account_balances_retry_after_timeout_is_readable_then_answers(wired: FakeIB) -> None:
    wired.accounts = [ACCOUNT, "U9999999"]
    wired.download_gate = asyncio.Event()
    is_error, text = await call("get_account_balances", {"account": ACCOUNT})
    assert is_error and "did not answer the account balances request" in text
    is_error, text = await call("get_account_balances", {"account": "U9999999"})
    assert is_error and f"still sending balances for account {ACCOUNT}" in text
    wired.download_gate.set()
    is_error, out = await call("get_account_balances", {"account": ACCOUNT})
    assert not is_error and [row["currency"] for row in out["balances"]] == ["BASE", "EUR", "USD"]
    assert wired.updates_for == [ACCOUNT]


async def test_get_price_history_defaults(wired: FakeIB) -> None:
    is_error, out = await call("get_price_history", {"symbol": "MES"})
    assert not is_error
    assert out["local_symbol"] == "MESZ6" and out["step"] == "ONE_DAY" and out["period"] == "ONE_MONTH" and out["count"] == 25
    assert wired.history_asks == [("MESZ6", "1 M", "1 day", "TRADES", True, False)]


async def test_get_price_history_ibkr_inputs(wired: FakeIB) -> None:
    args = {"symbol": "SPX", "security_type": "IND", "step": "ONE_HOUR", "step_count": 5, "outside_rth": True}
    is_error, out = await call("get_price_history", args)
    assert not is_error and out["count"] == 5 and out["bars"][0]["time"].endswith("+00:00")
    assert wired.history_asks == [("SPX", "18000 S", "1 hour", "TRADES", False, False)]


async def test_get_price_history_bad_what_names_the_three(wired: FakeIB) -> None:
    is_error, text = await call("get_price_history", {"symbol": "AAPL", "what": "BID"})
    assert is_error and all(name in text for name in ("TRADES", "MIDPOINT", "OPTION_IMPLIED_VOLATILITY"))
    assert wired.history_asks == []


async def test_get_price_history_period_and_step_count_is_readable(wired: FakeIB) -> None:
    is_error, text = await call("get_price_history", {"symbol": "AAPL", "period": "ONE_WEEK", "step_count": 3})
    assert is_error and "exactly one of period and step_count" in text


async def test_get_price_history_unknown_month_is_readable(wired: FakeIB) -> None:
    is_error, text = await call("get_price_history", {"symbol": "MES", "month": "Z9"})
    assert is_error and "MES has no contract for Z9" in text


async def test_get_price_history_tws_refusal_is_readable(wired: FakeIB) -> None:
    is_error, text = await call("get_price_history", {"symbol": "SPX", "security_type": "IND", "what": "MIDPOINT"})
    assert is_error and "TWS error 162" in text


async def test_get_price_history_times_out_readably(wired: FakeIB) -> None:
    wired.hang.add("reqHistoricalDataAsync")
    is_error, text = await call("get_price_history", {"symbol": "AAPL"})
    assert is_error and "did not answer the price history request within 0.05 seconds" in text
