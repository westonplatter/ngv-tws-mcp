"""Account summary and balances against the fake."""

import asyncio
from typing import Any

import pytest
from ib_async import AccountValue

from ngv_tws_mcp import account
from tests.fake_ib import ACCOUNT, ACCOUNT_SUMMARY, ACCOUNT_UPDATES, FakeIB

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
