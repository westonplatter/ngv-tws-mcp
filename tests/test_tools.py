"""Tools called through the MCP SDK's in-memory client against the fake."""

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import pytest
from mcp import Client

from ngv_tws_mcp import contracts, marketdata, server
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


async def test_get_option_chain_defaults(wired: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contracts, "ID_FLOOR", 0.0)  # the fixture's 0.05 s timeout is below the floor; the fake answers at once
    is_error, out = await call("get_option_chain", {"symbol": "MES"})
    assert not is_error
    rows = out["expirations"]
    assert len(rows) == 6 and rows[0]["date"] == "20261211" and len(rows[0]["contracts"]) == 21
    assert rows[0]["contracts"][10]["strike"] == "7200" and rows[0]["contracts"][10]["put_contract_id"] is None  # MS2E 7200: a call only
    assert rows[0]["contracts"][10]["call_description"] == "MES (MS2E) Dec11'26 7200 Call Fut.Option(5) @CME"


async def test_get_option_chain_unknown_class_is_readable(wired: FakeIB) -> None:
    is_error, text = await call("get_option_chain", {"symbol": "CL", "trading_class": "ZZ"})
    assert is_error and "CL has no option trading class ZZ on CLF7, CLG7, CLH7. Classes listed there: LO, LO2, XL2" in text


async def test_get_option_chain_silent_chain_is_readable(wired: FakeIB) -> None:
    wired.hang.add("reqSecDefOptParamsAsync")
    is_error, text = await call("get_option_chain", {"symbol": "AAPL"})
    assert is_error and "TWS did not send the option chain for AAPL within" in text and "Try again" in text


async def test_get_option_chain_price_wait_fits_the_request_timeout(wired: FakeIB) -> None:
    # The snapshot wait (4 s) is longer than the request timeout (0.05 s here): rows and a note, not a timeout.
    wired.hang.add("reqTickersAsync")
    is_error, out = await call("get_option_chain", {"symbol": "MES"})
    assert not is_error and len(out["expirations"]) == 6 and "TWS sent no price" in out["note"]


async def test_get_option_chain_is_registered_read_only() -> None:
    tools = {t.name: t for t in await server.mcp.list_tools()}
    assert tools["get_option_chain"].annotations is not None and tools["get_option_chain"].annotations.read_only_hint is True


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


@pytest.fixture
def quick(wired: FakeIB, monkeypatch: pytest.MonkeyPatch) -> FakeIB:
    """The wired fake, with contract requests allowed inside the fixture's 0.05 s timeout (the fake answers at once)."""
    monkeypatch.setattr(contracts, "ID_FLOOR", 0.0)
    return wired


async def test_get_option_quotes_defaults_to_both_rights(quick: FakeIB) -> None:
    # Strikes as get_option_chain returns them: strings.
    is_error, out = await call("get_option_quotes", {"symbol": "MES", "expiry": "20261211", "strikes": ["7175", "7225"]})
    assert not is_error
    assert [(row["strike"], row["right"]) for row in out["quotes"]] == [("7175", "C"), ("7175", "P"), ("7225", "C"), ("7225", "P")]
    assert {(row["trading_class"], row["underlying"]) for row in out["quotes"]} == {("MS2E", "MESZ6")} and out["skipped"] == []
    assert all(row["greeks_source"] == "tws" and row["iv"] == 0.125 and row["model_price"] == 51.6 for row in out["quotes"])
    assert quick.open_lines == [] and len(quick.cancelled) == 5


async def test_get_option_quotes_one_right_and_a_skipped_strike(quick: FakeIB) -> None:
    is_error, out = await call("get_option_quotes", {"symbol": "AAPL", "expiry": "2026-12-11", "strikes": [350, 352.5], "right": "P"})
    assert not is_error and out["count"] == 1 and out["quotes"][0]["symbol"] == "AAPL"
    assert out["quotes"][0]["description"] == "AAPL DEC 11 '26 350 Put"
    assert out["skipped"] == [{"strike": "352.5", "right": "P", "reason": "TWS lists no contract at that strike on that date."}]


async def test_get_option_quotes_too_many_contracts_is_readable(wired: FakeIB) -> None:
    is_error, text = await call("get_option_quotes", {"symbol": "MES", "expiry": "20261211", "strikes": list(range(7000, 7525, 25))})
    assert is_error and "21 strikes of calls and puts is 42 contracts; one call quotes at most 40" in text
    assert wired.option_requests == [] and wired.streams == []


async def test_get_option_quotes_unknown_expiry_is_readable(quick: FakeIB) -> None:
    is_error, text = await call("get_option_quotes", {"symbol": "MES", "expiry": "20261212", "strikes": [7175]})
    assert is_error and "TWS lists no MES options expiring 20261212 at strike 7175. Use get_option_chain" in text


async def test_get_option_quotes_two_classes_on_one_date_both_come_back(quick: FakeIB) -> None:
    is_error, out = await call("get_option_quotes", {"symbol": "CL", "expiry": "20270114", "strikes": [57]})
    assert not is_error and [(row["trading_class"], row["underlying"]) for row in out["quotes"]] == [("LO", "CLG7")] * 2 + [("XL2", "CLH7")] * 2
    is_error, out = await call("get_option_quotes", {"symbol": "CL", "expiry": "20270114", "strikes": [57], "trading_class": "XL2"})
    assert not is_error and {row["underlying"] for row in out["quotes"]} == {"CLH7"}


async def test_get_option_quotes_by_contract_ids(quick: FakeIB) -> None:
    _, first = await call("get_option_quotes", {"symbol": "MES", "expiry": "20261211", "strikes": [7175]})
    ids = [row["contract_id"] for row in first["quotes"]]
    is_error, out = await call("get_option_quotes", {"contract_ids": ids})
    assert not is_error and out["quotes"] == first["quotes"] and quick.open_lines == []
    is_error, text = await call("get_option_quotes", {"contract_ids": ids, "symbol": "MES"})
    assert is_error and "Give either contract_ids, or symbol with expiry and strikes, not both" in text
    is_error, text = await call("get_option_quotes", {})
    assert is_error and "Give contract_ids, or symbol, expiry and strikes together" in text
    is_error, text = await call("get_option_quotes", {"contract_ids": list(range(1, 42))})
    assert is_error and "41 contract ids were given; one call quotes at most 40" in text


async def test_get_option_quotes_times_out_readably(wired: FakeIB) -> None:
    wired.hang.add("reqContractDetailsAsync")
    is_error, text = await call("get_option_quotes", {"symbol": "MES", "expiry": "20261211", "strikes": [7175]})
    assert is_error and "did not answer the option quotes request within 0.05 seconds" in text
    assert wired.open_lines == []


async def test_get_option_quotes_greeks_wait_fits_the_request_timeout(quick: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    # Model Greeks never arrive: the wait is cut to what the 0.05 s request timeout leaves, and the answer is computed.
    monkeypatch.setattr(marketdata, "now", lambda: datetime(2026, 12, 9, 15, 0, tzinfo=UTC))
    quick.greeks_delay = None
    is_error, out = await call("get_option_quotes", {"symbol": "MES", "expiry": "20261211", "strikes": [7175, 7225], "right": "C"})
    assert not is_error and {row["greeks_source"] for row in out["quotes"]} == {"computed"}
    assert quick.open_lines == [] and len(quick.cancelled) == 3


async def test_get_option_quotes_is_registered_read_only() -> None:
    tools = {t.name: t for t in await server.mcp.list_tools()}
    assert tools["get_option_quotes"].annotations is not None and tools["get_option_quotes"].annotations.read_only_hint is True
    schema = tools["get_option_quotes"].input_schema
    assert set(schema["properties"]) == {"symbol", "expiry", "strikes", "right", "month", "trading_class", "contract_ids"}
    assert schema.get("required", []) == []  # either form: the tool says which is missing


async def test_get_option_quotes_description_states_the_ibkr_mapping() -> None:
    # The Greeks are flat where the hosted IBKR connector nests them, so the description carries the translation.
    tools = {t.name: t for t in await server.mcp.list_tools()}
    text = " ".join((tools["get_option_quotes"].description or "").split())
    for phrase in (
        "its implied_vol is iv",
        "its option_greeks.delta, gamma, theta and vega keep their names",
        "its option_greeks.option_price is model_price",
        "its option_midpoint_iv is not available from TWS",
    ):
        assert phrase in text
