"""Account summary and balances against the fake."""

import asyncio
from typing import Any

import pytest
from ib_async import AccountValue

from ngv_tws_mcp import account, greeks
from tests.fake_ib import ACCOUNT, ACCOUNT_SUMMARY, ACCOUNT_UPDATES, PORTFOLIO, FakeIB

OTHER = "U9999999"


async def test_summary_maps_every_field(fake: FakeIB) -> None:
    out = await account.account_summary(fake)
    assert out["account"] == ACCOUNT and out["currency"] == "USD"
    assert out["net_liquidation"] == 1000000.0
    assert out["initial_margin"] == 30000.0 and out["maintenance_margin"] == 25000.0
    assert out["excess_liquidity"] == 975000.0 and out["available_funds"] == 970000.0
    assert out["buying_power"] == 3880000.0


async def test_pnl_comes_from_the_base_ledger_rows(fake: FakeIB) -> None:
    out = await account.account_summary(fake)
    assert out["unrealized_pnl"] == -250.5 and out["realized_pnl"] == 40.25  # BASE, not the USD rows


async def test_missing_tag_is_null(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [row for row in ACCOUNT_SUMMARY if row.tag not in ("BuyingPower", "$LEDGER-RealizedPnL")]
    monkeypatch.setattr("tests.fake_ib.ACCOUNT_SUMMARY", rows)
    out = await account.account_summary(fake)
    assert out["buying_power"] is None and out["realized_pnl"] is None and out["net_liquidation"] == 1000000.0


async def test_no_rows_is_an_error(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("tests.fake_ib.ACCOUNT_SUMMARY", [])
    with pytest.raises(account.AccountError, match="no summary values"):
        await account.account_summary(fake)


def test_pick_account_prefers_argument_then_default_then_only_account(fake: FakeIB) -> None:
    fake.accounts = [ACCOUNT, OTHER]
    assert account.pick_account(fake, OTHER.lower(), ACCOUNT) == OTHER
    assert account.pick_account(fake, None, OTHER) == OTHER
    fake.accounts = [ACCOUNT]
    assert account.pick_account(fake, None) == ACCOUNT


def test_pick_account_errors(fake: FakeIB) -> None:
    with pytest.raises(account.AccountError, match="does not manage account U8675309"):
        account.pick_account(fake, "U8675309")
    fake.accounts = [ACCOUNT, OTHER]
    with pytest.raises(account.AccountError, match="manages 2 accounts"):
        account.pick_account(fake, None)


async def test_several_accounts_flags_pnl_scope(fake: FakeIB) -> None:
    fake.accounts = [ACCOUNT, OTHER]
    out = await account.account_summary(fake, ACCOUNT)
    assert "cover all managed accounts" in out["note"]


async def test_balances_map_each_currency(fake: FakeIB) -> None:
    out = await account.account_balances(fake)
    assert out["account"] == ACCOUNT and out["base_currency"] == "USD"
    assert [row["currency"] for row in out["balances"]] == ["BASE", "EUR", "USD"]  # BASE first, like the IBKR connector
    assert out["balances"][2] == {
        "currency": "USD",
        "cash_balance": 979000.0,
        "settled_cash": 979000.0,  # the latest date, as the IBKR connector reports it
        "settled_cash_by_date": {"2025-01-15": 970000.0, "2025-01-16": 979000.0},
        "accrued_interest": 250.0,
        "net_liquidation_value": 979250.0,
        "stock_market_value": 0.0,
        "unrealized_pnl": -250.5,
        "realized_pnl": 40.25,
        "exchange_rate": 1.0,
    }
    eur = out["balances"][1]
    assert eur["cash_balance"] == 10000.0 and eur["settled_cash"] == 10000.0
    assert eur["accrued_interest"] == 20.0 and eur["exchange_rate"] == 1.1


async def test_balances_have_the_ibkr_connector_fields(fake: FakeIB) -> None:
    # The hosted connector's per-currency fields, compared 2026-12-19. Ours may add fields, never drop one.
    theirs = {"currency", "cash_balance", "settled_cash", "net_liquidation_value", "stock_market_value", "unrealized_pnl", "realized_pnl", "exchange_rate"}
    for row in (await account.account_balances(fake))["balances"]:
        assert theirs <= set(row)
        assert set(row) - theirs == {"accrued_interest", "settled_cash_by_date"}


async def test_balances_times_rate_sum_to_the_base_row(fake: FakeIB) -> None:
    base, *rows = (await account.account_balances(fake))["balances"]
    assert base["currency"] == "BASE" and base["cash_balance"] == 990000.0 and base["settled_cash"] == 990000.0
    for key in ("cash_balance", "settled_cash", "accrued_interest", "net_liquidation_value"):
        assert sum(row[key] * row["exchange_rate"] for row in rows) == pytest.approx(base[key])


async def test_balances_ask_tws_once_then_read_the_cache(fake: FakeIB) -> None:
    first = await account.account_balances(fake)
    assert await account.account_balances(fake) == first  # the fake, like TWS, never answers a repeat request
    assert fake.updates_for == [ACCOUNT]


async def test_balances_missing_or_unreadable_tag_is_null(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [row for row in ACCOUNT_UPDATES if not (row.currency == "EUR" and row.tag in ("$LEDGER-AccruedCash", "SettledCashByDate"))]
    rows.append(AccountValue(account=ACCOUNT, tag="SettledCashByDate", value="", currency="EUR", modelCode=""))
    monkeypatch.setattr("tests.fake_ib.ACCOUNT_UPDATES", rows)
    eur = (await account.account_balances(fake))["balances"][1]
    assert eur["cash_balance"] == 10000.0 and eur["accrued_interest"] is None
    assert eur["settled_cash"] is None and eur["settled_cash_by_date"] is None


async def test_balances_no_rows_is_an_error(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("tests.fake_ib.ACCOUNT_UPDATES", [])
    with pytest.raises(account.AccountError, match="no balance values"):
        await account.account_balances(fake)


async def test_balances_several_accounts_flags_the_single_stream(fake: FakeIB) -> None:
    fake.accounts = [ACCOUNT, OTHER]
    out = await account.account_balances(fake, ACCOUNT)
    assert "one account at a time" in out["note"]


def _rows_for(account_id: str, cash: str = "979000.00") -> list[AccountValue]:
    """ACCOUNT_UPDATES relabelled for another account, with the USD cash balance set to cash."""
    rows = []
    for row in ACCOUNT_UPDATES:
        value = cash if (row.tag, row.currency) == ("$LEDGER-CashBalance", "USD") else row.value
        rows.append(AccountValue(account=account_id, tag=row.tag, value=value, currency=row.currency, modelCode=""))
    return rows


def _usd_cash(out: dict[str, Any]) -> float:
    return next(row["cash_balance"] for row in out["balances"] if row["currency"] == "USD")


async def test_balances_switching_back_asks_again_instead_of_serving_old_figures(fake: FakeIB) -> None:
    fake.accounts = [ACCOUNT, OTHER]
    fake.updates = {ACCOUNT: _rows_for(ACCOUNT, "100.00"), OTHER: _rows_for(OTHER, "200.00")}
    assert _usd_cash(await account.account_balances(fake, ACCOUNT)) == 100.0
    assert _usd_cash(await account.account_balances(fake, OTHER)) == 200.0
    fake.updates[ACCOUNT] = _rows_for(ACCOUNT, "300.00")  # TWS sends the change only to the account it streams
    assert _usd_cash(await account.account_balances(fake, ACCOUNT)) == 300.0
    assert fake.updates_for == [ACCOUNT, OTHER, ACCOUNT]


async def test_balances_concurrent_calls_wait_for_the_whole_download(fake: FakeIB) -> None:
    first, second = await asyncio.gather(account.account_balances(fake), account.account_balances(fake))
    assert first == second
    assert [row["currency"] for row in second["balances"]] == ["BASE", "EUR", "USD"]
    assert fake.updates_for == [ACCOUNT]


async def test_balances_concurrent_calls_for_two_accounts_both_answer(fake: FakeIB) -> None:
    fake.accounts = [ACCOUNT, OTHER]
    fake.updates = {ACCOUNT: _rows_for(ACCOUNT, "100.00"), OTHER: _rows_for(OTHER, "200.00")}
    mine, other = await asyncio.gather(account.account_balances(fake, ACCOUNT), account.account_balances(fake, OTHER))
    assert (mine["account"], _usd_cash(mine)) == (ACCOUNT, 100.0)
    assert (other["account"], _usd_cash(other)) == (OTHER, 200.0)


async def test_balances_retry_after_a_timeout_waits_for_the_same_download(fake: FakeIB) -> None:
    fake.download_gate = asyncio.Event()
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(account.account_balances(fake), 0.01)
    assert fake.accountValues(ACCOUNT)  # part of the download is in, and must not be served
    retry = asyncio.ensure_future(account.account_balances(fake))
    await asyncio.sleep(0.01)
    assert not retry.done()
    fake.download_gate.set()
    out = await retry
    assert [row["currency"] for row in out["balances"]] == ["BASE", "EUR", "USD"]
    assert fake.updates_for == [ACCOUNT]


async def test_balances_another_account_during_an_unfinished_download_is_an_error(fake: FakeIB) -> None:
    fake.accounts = [ACCOUNT, OTHER]
    fake.updates = {ACCOUNT: _rows_for(ACCOUNT), OTHER: _rows_for(OTHER)}
    fake.download_gate = asyncio.Event()
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(account.account_balances(fake, ACCOUNT), 0.01)
    with pytest.raises(account.AccountError, match=f"still sending balances for account {ACCOUNT}"):
        await account.account_balances(fake, OTHER)
    fake.download_gate.set()
    await asyncio.sleep(0.01)
    assert (await account.account_balances(fake, OTHER))["account"] == OTHER


# ---- Positions ----


async def _rows(fake: FakeIB, **kwargs: Any) -> dict[str, dict[str, Any]]:
    out = await account.account_positions(fake, **kwargs)
    return {row["local_symbol"]: row for row in out["positions"]}


async def test_positions_have_the_ibkr_connector_fields_first(fake: FakeIB) -> None:
    # The hosted connector's ten fields, read 2026-12-31. Ours may add fields after them, never drop or rename one.
    theirs = [
        "contract_id",
        "contract_description",
        "position",
        "market_price",
        "market_value",
        "currency",
        "average_price",
        "unrealized_pnl",
        "daily_pnl",
        "asset_class",
    ]
    assert list(account.IBKR_POSITION_FIELDS) == theirs
    ours = [
        "symbol",
        "local_symbol",
        "expiry",
        "strike",
        "right",
        "trading_class",
        "multiplier",
        "underlying",
        "underlying_multiplier",
        "account",
        "average_cost",
    ]
    ours += ["underlying_price", "iv", "delta", "gamma", "theta", "vega", "model_price", "greeks_source", "greeks_reason"]
    ours += ["position_delta", "position_gamma", "dollar_delta", "dollar_theta", "dollar_vega", "note"]
    out = await account.account_positions(fake)
    assert out["account"] == ACCOUNT and out["count"] == len(PORTFOLIO) == 7
    for row in out["positions"]:
        assert list(row) == theirs + ours


async def test_positions_map_a_future_in_ibkr_units(fake: FakeIB) -> None:
    mes = (await _rows(fake))["MESH7"]
    assert mes["contract_id"] == 400000003 and mes["asset_class"] == "FUT" and mes["currency"] == "USD"
    assert mes["position"] == 2 and isinstance(mes["position"], int)
    assert mes["market_price"] == 7205.0 and mes["market_value"] == 72050.0 and mes["unrealized_pnl"] == 30.0
    # TWS's average cost includes the multiplier; IBKR's average_price is per unit.
    assert mes["average_cost"] == 36010.0 and mes["average_price"] == 7202.0 and mes["multiplier"] == 5.0
    assert mes["contract_description"] == "MES Mar'27 @CME"
    assert (mes["symbol"], mes["expiry"], mes["strike"], mes["right"], mes["trading_class"]) == ("MES", "20270319", None, None, "MES")
    assert mes["underlying"] == "MESH7" and mes["underlying_multiplier"] == 5.0 and mes["account"] == ACCOUNT
    assert mes["daily_pnl"] == fake.daily_pnl[400000003] and mes["note"] is None


async def test_positions_a_short_is_negative_throughout(fake: FakeIB) -> None:
    es = (await _rows(fake))["ESH7"]
    assert es["position"] == -1 and es["market_value"] == -360500.0 and es["average_price"] == 7215.0
    assert es["position_delta"] == -1.0 and es["dollar_delta"] == -360500.0


async def test_positions_map_a_futures_option_to_its_future(fake: FakeIB) -> None:
    rows = await _rows(fake)
    put = rows["MS3E 20270219 P7200"]
    assert put["asset_class"] == "FOP" and put["symbol"] == "MES" and put["trading_class"] == "MS3E"
    assert (put["expiry"], put["strike"], put["right"]) == ("20270219", 7200.0, "P")
    assert put["underlying"] == "MESH7" and put["multiplier"] == 5.0 and put["underlying_multiplier"] == 5.0
    assert put["average_cost"] == 1010.0 and put["average_price"] == 202.0
    assert put["contract_description"] == "MES FOP Feb19'27 7200 PUT (MS3E) @CME"
    # A class that settles into a later contract month: IBKR writes that month with day 01 (seen once).
    assert rows["LO 20270217 C60"]["contract_description"] == "CL FOP Mar01'27 60 CALL (LO) @NYMEX"
    assert rows["LO 20270217 C60"]["underlying"] == "CLH7" and rows["LO 20270217 C60"]["underlying_multiplier"] == 1000.0


async def test_positions_stock_and_stock_option_rows(fake: FakeIB) -> None:
    rows = await _rows(fake, symbol="aapl")
    shares, call = rows["AAPL"], rows["AAPL 20270115 C350"]
    assert shares["asset_class"] == "STK" and shares["multiplier"] == 1.0 and shares["average_price"] == shares["average_cost"] == 340.0
    assert shares["expiry"] is None and shares["position_delta"] == 100.0 and shares["dollar_delta"] == 35000.0
    assert call["asset_class"] == "OPT" and call["position"] == -2 and call["multiplier"] == 100.0 and call["average_price"] == 11.0
    assert call["underlying"] == "AAPL" and call["underlying_multiplier"] == 1.0
    # IBKR's text for a stock or a stock option was never compared, so none is guessed.
    for row in (shares, call):
        assert row["contract_description"] is None and "has not been compared" in row["note"]


async def test_positions_greeks_are_null_with_the_reason_until_wired(fake: FakeIB) -> None:
    rows = await _rows(fake)
    put, future = rows["MS3E 20270219 P7200"], rows["MESH7"]
    for key in ("iv", "delta", "gamma", "theta", "vega", "model_price", "greeks_source", "underlying_price", "position_delta", "dollar_delta", "dollar_vega"):
        assert put[key] is None
    assert account.GREEKS_NOT_WIRED in put["greeks_reason"]
    # A future is delta 1 and needs no option Greeks.
    assert (future["delta"], future["gamma"], future["theta"], future["vega"]) == (1.0, 0.0, 0.0, 0.0)
    assert future["underlying_price"] == 7205.0 and future["dollar_delta"] == 72050.0 and future["greeks_reason"] is None


async def test_positions_seam_attaches_greeks_and_scales_them(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    async def found(_ib: Any, options: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
        quote = {"iv": 0.2, "delta": -0.4, "gamma": 0.001, "theta": -1.5, "vega": 8.0, "model_price": 101.0, "greeks_source": "tws", "underlying_price": 7205.0}
        return {row["contract_id"]: quote for row in options if row["trading_class"] == "MS3E"}

    monkeypatch.setattr(account, "_option_greeks", found)
    rows = await _rows(fake)
    put = rows["MS3E 20270219 P7200"]
    assert put["delta"] == -0.4 and put["greeks_source"] == "tws" and put["underlying_price"] == 7205.0 and put["greeks_reason"] is None
    assert put["position_delta"] == pytest.approx(-0.4) and put["dollar_delta"] == pytest.approx(-0.4 * 5 * 7205.0)
    assert put["dollar_theta"] == pytest.approx(-7.5) and put["dollar_vega"] == pytest.approx(40.0)
    assert rows["MS4E 20270122 P7400"]["delta"] is None  # no quote for this one: still null, with the reason


async def test_positions_rows_feed_the_book_risk_maths(fake: FakeIB) -> None:
    out = await account.account_positions(fake)
    book = [account.risk_position(row) for row in out["positions"]]
    assert {p.underlying for p in book} == {"MES", "ES", "CL", "AAPL"}
    assert all(isinstance(greeks.position_greeks(p), greeks.PositionGreeks) for p in book)


async def test_positions_symbol_matches_the_root_only(fake: FakeIB) -> None:
    for asked in ("MES", "mes", " /mes "):
        rows = await _rows(fake, symbol=asked)
        assert set(rows) == {"MESH7", "MS3E 20270219 P7200", "MS4E 20270122 P7400"}  # and not ES
    assert set(await _rows(fake, symbol="ES")) == {"ESH7"}
    # Only the positions kept are asked about.
    fake.requests.clear(), fake.pnl_asked.clear()
    await _rows(fake, symbol="ES")
    assert [c.conId for c in fake.requests] == [400000005] and fake.pnl_asked == [400000005]


async def test_positions_unknown_root_is_empty_and_names_the_roots_held(fake: FakeIB) -> None:
    out = await account.account_positions(fake, symbol="NQ")
    assert out["positions"] == [] and out["count"] == 0
    assert "No position with root NQ. Roots held: AAPL, CL, ES, MES." in out["note"]


async def test_positions_are_ordered_by_expiry_then_root(fake: FakeIB) -> None:
    out = await account.account_positions(fake)
    assert [row["local_symbol"] for row in out["positions"]] == [
        "AAPL 20270115 C350",
        "MS4E 20270122 P7400",
        "LO 20270217 C60",
        "MS3E 20270219 P7200",
        "ESH7",  # the same expiry as MESH7: by root
        "MESH7",
        "AAPL",  # no expiry: last
    ]


async def test_positions_empty_book(fake: FakeIB) -> None:
    fake.book[ACCOUNT] = []
    out = await account.account_positions(fake)
    assert out["positions"] == [] and out["count"] == 0 and out["account"] == ACCOUNT
    assert fake.pnl_asked == [] and fake.requests == []


async def test_positions_use_the_shared_account_updates_subscription(fake: FakeIB) -> None:
    await account.account_balances(fake)
    first = await account.account_positions(fake)
    assert await account.account_positions(fake) == first
    assert fake.updates_for == [ACCOUNT]  # one request, shared with balances; a repeat would never answer


async def test_positions_daily_pnl_subscriptions_are_cancelled(fake: FakeIB) -> None:
    await account.account_positions(fake)
    assert sorted(fake.pnl_asked) == sorted(item.contract.conId for item in PORTFOLIO)
    assert fake.pnl_open == []


async def test_positions_late_daily_pnl_is_null_with_a_note_and_still_cancelled(fake: FakeIB) -> None:
    fake.silent_pnl.add(400000003)
    rows = await _rows(fake, pnl_wait=0.02)
    assert rows["MESH7"]["daily_pnl"] is None and "no daily P&L within 0.02 s" in rows["MESH7"]["note"]
    assert rows["ESH7"]["daily_pnl"] == fake.daily_pnl[400000005] and rows["ESH7"]["note"] is None
    assert fake.pnl_open == []


async def test_positions_cancel_daily_pnl_when_the_call_is_cancelled(fake: FakeIB) -> None:
    fake.silent_pnl.update(item.contract.conId for item in PORTFOLIO)
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(account.account_positions(fake, pnl_wait=5), 0.05)
    assert fake.pnl_asked and fake.pnl_open == []


async def test_positions_concurrent_calls_do_not_share_a_subscription(fake: FakeIB) -> None:
    one, two = await asyncio.gather(account.account_positions(fake), account.account_positions(fake))
    assert one == two and all(row["daily_pnl"] is not None for row in two["positions"])
    assert fake.pnl_open == []


async def test_positions_without_contract_details_keep_the_figures(fake: FakeIB) -> None:
    fake.silent_details.add(400000003)  # the MES future: its own row, and the underlying of both MES options
    rows = await _rows(fake)
    mes, put = rows["MESH7"], rows["MS3E 20270219 P7200"]
    assert mes["contract_description"] is None and "no single contract-details row" in mes["note"]
    assert mes["market_value"] == 72050.0 and mes["multiplier"] == 5.0 and mes["average_price"] == 7202.0
    assert put["underlying"] == "MESH7" and put["underlying_multiplier"] is None and "underlying" in put["note"]


async def test_positions_drop_a_zero_quantity_row(fake: FakeIB) -> None:
    closed = PORTFOLIO[-1].__class__(PORTFOLIO[-1].contract, PORTFOLIO[-1].position * 0, account=ACCOUNT)
    fake.book[ACCOUNT] = [closed, PORTFOLIO[1]]
    assert set(await _rows(fake)) == {"ESH7"}


async def test_positions_several_accounts_need_a_choice_and_keep_apart(fake: FakeIB) -> None:
    fake.accounts = [ACCOUNT, OTHER]
    with pytest.raises(account.AccountError, match="Pass account, or set TWS_ACCOUNT"):
        await account.account_positions(fake)
    fake.book[OTHER] = [PORTFOLIO[1].__class__(**{**{f: getattr(PORTFOLIO[1], f) for f in PORTFOLIO[1].__slots__}, "account": OTHER})]
    other = await account.account_positions(fake, default=OTHER)
    assert other["account"] == OTHER and [row["account"] for row in other["positions"]] == [OTHER]
    assert len((await account.account_positions(fake, account=ACCOUNT))["positions"]) == len(PORTFOLIO)
