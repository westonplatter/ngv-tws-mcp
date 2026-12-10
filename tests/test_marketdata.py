"""Ticker to JSON and the price snapshot, against the fake."""

import pytest
from ib_async import Ticker

from ngv_tws_mcp import marketdata
from ngv_tws_mcp.contracts import ContractError
from tests.fake_ib import TICKERS, FakeIB


@pytest.mark.parametrize(("raw", "expected"), [(None, None), (float("nan"), None), (-1.0, None), (0.0, 0.0), (81.67, 81.67), (5, 5.0)])
def test_clean(raw: float | None, expected: float | None) -> None:
    assert marketdata.clean(raw) == expected


def test_ticker_to_dict_full_quote() -> None:
    out = marketdata.ticker_to_dict(TICKERS["AAPL"])
    assert out["bid"] == 348.2 and out["ask"] == 348.94 and out["mid"] == pytest.approx(348.57)
    assert out["change"] == pytest.approx(-3.70) and out["change_pct"] == pytest.approx(-1.0503, abs=1e-3)
    assert out["volume"] == 74288.0 and out["data"] == "live" and out["time"].startswith("2026-12-10T02:39:47")


def test_ticker_to_dict_empty_bid_and_ask() -> None:
    out = marketdata.ticker_to_dict(TICKERS["ESZ6"])
    assert out["bid"] is None and out["ask"] is None and out["mid"] is None and out["last"] is None
    assert out["close"] == 7264.0 and out["change"] is None


def test_index_has_last_but_no_bid_ask_or_volume() -> None:
    out = marketdata.ticker_to_dict(TICKERS["SPX"])
    assert out["bid"] is None and out["mid"] is None and out["volume"] is None
    assert out["last"] == 7258.07 and out["change"] == pytest.approx(0.99)


@pytest.mark.parametrize(
    ("served", "requested", "label"), [(1, 1, "live"), (3, 1, "delayed"), (4, 1, "delayed frozen"), (2, 3, "frozen"), (None, 3, "delayed"), (None, 1, "live")]
)
def test_data_mode_uses_what_tws_served(served: int | None, requested: int, label: str) -> None:
    assert marketdata.data_mode(Ticker(marketDataType=served), requested) == label


async def test_price_snapshot_stock_and_index(fake: FakeIB) -> None:
    aapl = await marketdata.price_snapshot(fake, "aapl")
    assert aapl["sec_type"] == "STK" and aapl["multiplier"] is None and aapl["data"] == "live" and "note" not in aapl
    spx = await marketdata.price_snapshot(fake, "SPX", "IND")
    assert spx["sec_type"] == "IND" and spx["last"] == 7258.07 and spx["data"] == "delayed"


async def test_price_snapshot_picks_the_month(fake: FakeIB) -> None:
    out = await marketdata.price_snapshot(fake, "MES", month="H7")
    assert out["local_symbol"] == "MESH7" and out["contract_month"] == "202703"
    assert out["last"] is None and "TWS sent no prices" in out["note"]


async def test_price_snapshot_unknown_symbol(fake: FakeIB) -> None:
    with pytest.raises(ContractError, match="no STK contract"):
        await marketdata.price_snapshot(fake, "NOPE")
