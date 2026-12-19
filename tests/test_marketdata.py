"""Ticker to JSON and the price snapshot, against the fake."""

from datetime import date, datetime, timedelta, timezone
from typing import Any, get_args

import pytest
from ib_async import BarData, Ticker

from ngv_tws_mcp import marketdata, server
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


# Price history


def test_step_and_period_literals_match_their_tables() -> None:
    # The hosted IBKR connector's enum values (its schema, 2026-12-19), each mapped to a TWS string.
    assert list(get_args(marketdata.Step)) == list(marketdata.STEPS)
    assert list(get_args(marketdata.Period)) == list(marketdata.PERIODS)
    assert len(marketdata.STEPS) == 13 and len(marketdata.PERIODS) == 11


async def test_history_inputs_have_the_ibkr_connector_names() -> None:
    # IBKR's inputs we adopted, by name; the rest of theirs (contract_id, include_corporate_actions) are left out on purpose.
    tool = next(t for t in await server.mcp.list_tools() if t.name == "get_price_history")
    ours = set(tool.input_schema["properties"])
    theirs = {"step", "period", "step_count", "outside_rth", "security_type", "exchange"}
    assert theirs <= ours
    assert ours - theirs == {"symbol", "month", "what"}


async def test_history_bars_have_open_high_low_close_volume_and_time(fake: FakeIB) -> None:
    # Unverified against the connector (its market data did not answer on 2026-12-19); this pins our names.
    out = await marketdata.price_history(fake, "AAPL")
    assert set(out["bars"][0]) == {"time", "open", "high", "low", "close", "volume"}
    assert {"what", "step", "period", "step_count", "outside_rth", "count", "bars"} <= set(out)


def test_bar_to_dict_daily_and_intraday() -> None:
    daily = marketdata.bar_to_dict(BarData(date=date(2025, 1, 15), open=1.0, high=2.0, low=0.5, close=1.5, volume=100.0))
    assert daily == {"time": "2025-01-15", "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 100.0}
    eastern = timezone(timedelta(hours=-5))
    hourly = marketdata.bar_to_dict(BarData(date=datetime(2025, 1, 15, 10, 30, tzinfo=eastern), open=1.0, high=2.0, low=0.5, close=1.5, volume=-1.0))
    assert hourly["time"] == "2025-01-15T15:30:00+00:00" and hourly["volume"] is None


def test_bar_to_dict_volatility_has_no_volume() -> None:
    row = marketdata.bar_to_dict(BarData(date=date(2025, 1, 15), open=0.18, high=0.21, low=0.16, close=0.2, volume=1.0), volatility=True)
    assert row == {"time": "2025-01-15", "open": 0.18, "high": 0.21, "low": 0.16, "close": 0.2}


async def test_price_history_defaults(fake: FakeIB) -> None:
    out = await marketdata.price_history(fake, "MES")
    assert out["local_symbol"] == "MESZ6" and out["step"] == "ONE_DAY" and out["period"] == "ONE_MONTH" and out["step_count"] is None
    assert out["what"] == "TRADES" and out["outside_rth"] is False and out["count"] == 25 == len(out["bars"])
    assert out["bars"][0]["time"] == "2025-01-02" and out["bars"][0]["time"] < out["bars"][-1]["time"]
    # one request, regular hours only, no streaming
    assert fake.history_asks == [("MESZ6", "1 M", "1 day", "TRADES", True, False)]


async def test_price_history_intraday_outside_rth(fake: FakeIB) -> None:
    out = await marketdata.price_history(fake, "CL", step="ONE_HOUR", period="ONE_WEEK", outside_rth=True, month="G7")
    assert out["local_symbol"] == "CLG7" and out["count"] == 8
    assert out["bars"][0]["time"] == "2025-01-15T14:00:00+00:00"
    assert fake.history_asks == [("CLG7", "1 W", "1 hour", "TRADES", False, False)]


async def test_price_history_implied_volatility(fake: FakeIB) -> None:
    out = await marketdata.price_history(fake, "AAPL", what="OPTION_IMPLIED_VOLATILITY")
    assert out["count"] == 2 and "volume" not in out["bars"][0] and out["bars"][-1]["close"] == 0.19
    assert "implied volatility as a decimal" in out["note"]


async def test_price_history_midpoint_volume_is_null(fake: FakeIB) -> None:
    out = await marketdata.price_history(fake, "AAPL", what="MIDPOINT")
    assert all(bar["volume"] is None for bar in out["bars"])


async def test_price_history_step_count_keeps_the_latest(fake: FakeIB) -> None:
    out = await marketdata.price_history(fake, "AAPL", step_count=10)
    assert out["count"] == 10 and out["period"] is None and out["step_count"] == 10
    assert out["bars"][-1]["close"] == 6120.0 and "note" not in out
    assert fake.history_asks[0][1] == "10 D"


async def test_price_history_step_count_short_answer_says_so(fake: FakeIB) -> None:
    out = await marketdata.price_history(fake, "AAPL", step_count=40)
    assert out["count"] == 25 and "TWS had 25 of the 40 bars" in out["note"]


@pytest.mark.parametrize(
    ("step", "count", "duration"),
    [
        ("ONE_DAY", 10, "10 D"),
        ("ONE_DAY", 365, "365 D"),
        ("ONE_DAY", 1000, "5 Y"),
        ("ONE_WEEK", 52, "52 W"),
        ("ONE_WEEK", 104, "3 Y"),
        ("ONE_MONTH", 12, "12 M"),
        ("ONE_MONTH", 30, "3 Y"),
        ("ONE_MIN", 30, "1800 S"),
        ("THIRTY_SECS", 1000, "30000 S"),
        ("ONE_HOUR", 24, "86400 S"),
        ("ONE_HOUR", 100, "16 D"),
        ("FOUR_HOURS", 1000, "3 Y"),
    ],
)
def test_history_duration_for_step_count(step: str, count: int, duration: str) -> None:
    assert marketdata.history_duration(step, None, count) == duration


def test_history_duration_for_every_period() -> None:
    assert [marketdata.history_duration("ONE_DAY", p, None) for p in marketdata.PERIODS] == [
        "1 D",
        "2 D",
        "3 D",
        "1 W",
        "2 W",
        "1 M",
        "3 M",
        "6 M",
        "1 Y",
        "2 Y",
        "5 Y",
    ]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"what": "BID"}, "what must be TRADES, MIDPOINT or OPTION_IMPLIED_VOLATILITY"),
        ({"step": "SEVEN_MINS"}, "step must be one of THIRTY_SECS"),
        ({"period": "ONE_DECADE"}, "period must be one of ONE_DAY"),
        ({"period": "ONE_MONTH", "step_count": 10}, "exactly one of period and step_count"),
        ({"step_count": 0}, "step_count must be from 1 to 1000"),
        ({"step_count": 1001}, "step_count must be from 1 to 1000"),
        ({"step": "ONE_MIN", "period": "ONE_YEAR"}, "more than 1000 bars"),
        ({"step": "FIVE_MINS", "period": "FIVE_YEARS"}, "more than 1000 bars"),
    ],
)
async def test_price_history_bad_inputs_are_refused_unsent(fake: FakeIB, kwargs: dict[str, Any], message: str) -> None:
    with pytest.raises(marketdata.HistoryError, match=message):
        await marketdata.price_history(fake, "AAPL", **kwargs)
    assert fake.history_asks == [] and fake.requests == []


async def test_price_history_a_week_of_minutes_is_sent(fake: FakeIB) -> None:
    # Under the limit at one trading hour a day, so TWS is asked; the answer decides.
    await marketdata.price_history(fake, "AAPL", step="ONE_MIN", period="ONE_WEEK")
    assert fake.history_asks[0][1:3] == ("1 W", "1 min")


async def test_price_history_over_the_cap_is_an_error(fake: FakeIB) -> None:
    fake.history[("AAPL", "TRADES")] = [BarData(date=date(2025, 1, 2), open=1.0, high=1.0, low=1.0, close=1.0, volume=1.0)] * 1001
    with pytest.raises(marketdata.HistoryError, match="1001 bars, more than the 1000"):
        await marketdata.price_history(fake, "AAPL", period="FIVE_YEARS")


async def test_price_history_step_count_trims_a_long_answer(fake: FakeIB) -> None:
    fake.history[("AAPL", "TRADES")] = [BarData(date=date(2025, 1, 2), open=1.0, high=1.0, low=1.0, close=float(i), volume=1.0) for i in range(1255)]
    out = await marketdata.price_history(fake, "AAPL", step_count=1000)
    assert out["count"] == 1000 and out["bars"][-1]["close"] == 1254.0


async def test_price_history_empty_answer(fake: FakeIB) -> None:
    fake.history[("AAPL", "TRADES")] = []
    out = await marketdata.price_history(fake, "AAPL")
    assert out["count"] == 0 and out["bars"] == [] and out["note"] == "TWS sent no bars for this request."


async def test_price_history_tws_refusal_is_relayed(fake: FakeIB) -> None:
    with pytest.raises(marketdata.HistoryError, match="TWS error 162: .*No historical market data for SPX"):
        await marketdata.price_history(fake, "SPX", security_type="IND", what="MIDPOINT")
    assert fake.errorEvent.handlers == []  # the handler is removed after the request


async def test_price_history_unknown_month(fake: FakeIB) -> None:
    with pytest.raises(ContractError, match="MES has no contract for Z9"):
        await marketdata.price_history(fake, "MES", month="Z9")
