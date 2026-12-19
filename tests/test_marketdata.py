"""Ticker to JSON and the price snapshot, against the fake."""

from datetime import date, datetime, timedelta, timezone
from typing import Any, get_args

import pytest
from ib_async import BarData, Contract, ContractDetails, Ticker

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


# The hosted IBKR connector's get_price_history enums, copied from its schema on 2026-12-19, in its order.
IBKR_STEPS = [
    "THIRTY_SECS",
    "ONE_MIN",
    "TWO_MINS",
    "FIVE_MINS",
    "TEN_MINS",
    "FIFTEEN_MINS",
    "THIRTY_MINS",
    "ONE_HOUR",
    "TWO_HOURS",
    "FOUR_HOURS",
    "ONE_DAY",
    "ONE_WEEK",
    "ONE_MONTH",
]
IBKR_PERIODS = ["ONE_DAY", "TWO_DAYS", "THREE_DAYS", "ONE_WEEK", "TWO_WEEKS", "ONE_MONTH", "THREE_MONTHS", "SIX_MONTHS", "ONE_YEAR", "TWO_YEARS", "FIVE_YEARS"]


def schema_enum(prop: dict[str, Any]) -> list[str]:
    """The enum of an input, whether optional (anyOf with null) or not."""
    for option in [prop, *prop.get("anyOf", [])]:
        if "enum" in option:
            return list(option["enum"])
    raise AssertionError(f"no enum in {prop}")


async def test_history_step_and_period_values_are_the_ibkr_connectors() -> None:
    tool = next(t for t in await server.mcp.list_tools() if t.name == "get_price_history")
    props = tool.input_schema["properties"]
    assert schema_enum(props["step"]) == IBKR_STEPS
    assert schema_enum(props["period"]) == IBKR_PERIODS
    assert {"step", "period", "step_count", "outside_rth"} <= set(props)
    # and every value has a TWS string behind it
    assert list(marketdata.STEPS) == IBKR_STEPS and list(marketdata.PERIODS) == IBKR_PERIODS
    assert list(get_args(marketdata.Step)) == IBKR_STEPS and list(get_args(marketdata.Period)) == IBKR_PERIODS


async def test_history_inputs_have_the_ibkr_connector_names() -> None:
    # IBKR's inputs we adopted, by name; the rest of theirs (contract_id, include_corporate_actions) are left out on purpose.
    tool = next(t for t in await server.mcp.list_tools() if t.name == "get_price_history")
    ours = set(tool.input_schema["properties"])
    theirs = {"step", "period", "step_count", "outside_rth", "security_type", "exchange"}
    assert theirs <= ours
    assert ours - theirs == {"symbol", "month", "what"}


async def test_history_bar_names_are_ours_until_compared(fake: FakeIB) -> None:
    # Pins OUR bar and result names only. They are not IBKR's verified names: the connector's
    # get_price_history could not be called on 2026-12-19 (see the get_price_history row under
    # "Open and deferred" in docs/status.md). When it answers, replace this with a subset test
    # like test_balances_have_the_ibkr_connector_fields.
    out = await marketdata.price_history(fake, "AAPL")
    assert set(out["bars"][0]) == {"time", "open", "high", "low", "close", "volume"}
    assert {"what", "step", "period", "step_count", "outside_rth", "count", "bars"} <= set(out)


def test_bar_to_dict_daily_and_intraday() -> None:
    daily = marketdata.bar_to_dict(BarData(date=date(2025, 1, 15), open=1.0, high=2.0, low=0.5, close=1.5, volume=100.0))
    assert daily == {"time": "2025-01-15", "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 100.0}
    eastern = timezone(timedelta(hours=-5))
    hourly = marketdata.bar_to_dict(BarData(date=datetime(2025, 1, 15, 10, 30, tzinfo=eastern), open=1.0, high=2.0, low=0.5, close=1.5, volume=-1.0))
    assert hourly["time"] == "2025-01-15T15:30:00+00:00" and hourly["volume"] is None


def test_bar_to_dict_keeps_a_price_of_minus_one() -> None:
    # -1 is TWS's "no value" for volume only; a spread or a future (CL in 2020) can trade at -1.0.
    row = marketdata.bar_to_dict(BarData(date=date(2025, 1, 15), open=-1.0, high=-0.5, low=-1.0, close=-1.0, volume=-1.0))
    assert (row["open"], row["low"], row["close"], row["volume"]) == (-1.0, -1.0, -1.0, None)
    nan = marketdata.bar_to_dict(BarData(date=date(2025, 1, 15), open=float("nan"), high=1.0, low=1.0, close=1.0, volume=1.0))
    assert nan["open"] is None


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
        ("ONE_MONTH", 1000, "50 Y"),  # 84 Y was refused with error 162 on paper; capped
        ("ONE_MIN", 30, "1800 S"),
        ("THIRTY_SECS", 1000, "30000 S"),
        ("ONE_HOUR", 24, "86400 S"),
        ("ONE_HOUR", 100, "17 D"),  # 6 whole hourly bars in a 6.5-hour day
        ("FOUR_HOURS", 1000, "5 Y"),  # one whole 4-hour bar a day
    ],
)
def test_history_duration_for_step_count(step: str, count: int, duration: str) -> None:
    assert marketdata.history_duration(step, None, count) == duration


@pytest.mark.parametrize(
    ("step", "count", "session", "duration"),
    [
        ("ONE_HOUR", 100, 5 * 3600, "20 D"),  # CL's 5-hour regular session: 5 bars a day
        ("ONE_HOUR", 100, 23 * 3600, "5 D"),  # all hours
        ("FIVE_MINS", 1000, 3600, "84 D"),  # the shortest day sizing assumes
        ("FOUR_HOURS", 1000, 3600, "5 Y"),
    ],
)
def test_history_duration_sized_to_the_session(step: str, count: int, session: int, duration: str) -> None:
    assert marketdata.history_duration(step, None, count, session) == duration


def test_history_duration_never_passes_the_year_cap() -> None:
    for step in marketdata.STEPS:
        for session in (3600, marketdata.SESSION_SECONDS, 86400):
            duration = marketdata.history_duration(step, None, marketdata.MAX_BARS, session)
            amount, unit = duration.split()
            assert unit != "Y" or int(amount) <= marketdata.MOST_YEARS, (step, session, duration)


def _scheduled(liquid: str, trading: str, zone: str = "US/Eastern") -> ContractDetails:
    return ContractDetails(contract=Contract(symbol="X"), timeZoneId=zone, liquidHours=liquid, tradingHours=trading)


def test_session_seconds_reads_the_contracts_own_hours() -> None:
    details = _scheduled(
        "20250113:0930-20250113:1600;20250114:0930-20250114:1300;20250118:CLOSED",
        "20250113:0400-20250113:2000;20250114:0400-20250114:2000",
    )
    assert marketdata.session_seconds(details, outside_rth=False) == 3.5 * 3600  # the half day, the shortest
    assert marketdata.session_seconds(details, outside_rth=True) == 16 * 3600


def test_session_seconds_floor_and_fallback() -> None:
    short = _scheduled("20250113:0930-20250113:0945", "")
    assert marketdata.session_seconds(short, outside_rth=False) == marketdata.SHORTEST_SESSION
    assert marketdata.session_seconds(ContractDetails(contract=Contract(symbol="X")), outside_rth=False) == marketdata.SESSION_SECONDS
    assert marketdata.session_seconds(_scheduled("20250113:0930-20250113:1600", "", zone=""), outside_rth=False) == marketdata.SESSION_SECONDS
    assert marketdata.session_seconds(_scheduled("garbled", ""), outside_rth=False) == marketdata.SESSION_SECONDS


async def test_price_history_step_count_uses_the_contracts_session(fake: FakeIB) -> None:
    await marketdata.price_history(fake, "CL", step="ONE_HOUR", step_count=100)
    await marketdata.price_history(fake, "CL", step="ONE_HOUR", step_count=100, outside_rth=True)
    assert [ask[1] for ask in fake.history_asks] == ["20 D", "5 D"]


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
    fake.history[("AAPL", "TRADES")] = [BarData(date=date(2025, 1, 2), open=1.0, high=1.0, low=1.0, close=1.0, volume=1.0)] * 1255
    with pytest.raises(marketdata.HistoryError, match="1255 bars, more than the 1000.*A step of ONE_WEEK should fit"):
        await marketdata.price_history(fake, "AAPL", period="FIVE_YEARS")


@pytest.mark.parametrize(
    ("step", "period", "bars", "bigger"),
    [
        ("ONE_DAY", "FIVE_YEARS", 1255, "ONE_WEEK"),  # paper AAPL
        ("ONE_MIN", "ONE_WEEK", 1950, "TWO_MINS"),  # paper AAPL, regular hours: 975 two-minute bars
        ("ONE_MIN", "ONE_DAY", 1380, "TWO_MINS"),  # paper MES, all hours
        ("THIRTY_SECS", "ONE_WEEK", 9000, "FIVE_MINS"),
        ("ONE_MONTH", "FIVE_YEARS", 1001, None),  # nothing larger
    ],
)
def test_larger_step_names_one_that_fits(step: str, period: str, bars: int, bigger: str | None) -> None:
    assert marketdata.larger_step(step, period, bars) == bigger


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


async def test_price_history_another_requests_error_is_not_ours(fake: FakeIB) -> None:
    # A concurrent call about the same contract fails; this call's empty answer is not a refusal.
    fake.history[("AAPL", "TRADES")] = []
    aapl = Contract(secType="STK", symbol="AAPL", conId=345678901)
    fake.history_noise.append((999, 162, "Historical Market Data Service error message:query cancelled", aapl))
    out = await marketdata.price_history(fake, "AAPL")
    assert out["bars"] == [] and out["note"] == "TWS sent no bars for this request."


async def test_price_history_refusal_without_a_contract_is_relayed(fake: FakeIB) -> None:
    fake.refusals[("AAPL", "TRADES")] = (162, "Historical Market Data Service error message:failed to compute time length", False)
    with pytest.raises(marketdata.HistoryError, match="TWS error 162: .*failed to compute time length"):
        await marketdata.price_history(fake, "AAPL")


async def test_price_history_error_for_no_request_explains_an_empty_answer(fake: FakeIB) -> None:
    fake.history[("AAPL", "TRADES")] = []
    fake.history_noise.append((-1, 1100, "Connectivity between IB and Trader Workstation has been lost.", None))
    with pytest.raises(marketdata.HistoryError, match="TWS error 1100: Connectivity"):
        await marketdata.price_history(fake, "AAPL")


async def test_price_history_unknown_month(fake: FakeIB) -> None:
    with pytest.raises(ContractError, match="MES has no contract for Z9"):
        await marketdata.price_history(fake, "MES", month="Z9")
