"""Account summary against the fake."""

import pytest

from ngv_tws_mcp import account
from tests.fake_ib import ACCOUNT, ACCOUNT_SUMMARY, FakeIB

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
