"""Ticker to JSON and the price snapshot, against the fake."""

import asyncio
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any, get_args

import pytest
from ib_async import BarData, Contract, ContractDetails, Ticker
from ib_async.objects import OptionComputation

from ngv_tws_mcp import greeks, marketdata, server
from ngv_tws_mcp.contracts import ContractError
from tests import fake_ib
from tests.fake_ib import CLOSED_TICK, MODEL_GREEKS, TICKERS, FakeIB, option_tick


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


# --- get_option_quotes ---

# The hosted IBKR connector has no get_option_quotes; its get_price_snapshot quotes option contracts. These are
# its market data names for an option, from its published schema (2026-12-31; its output was never seen: it
# returned an empty object for option contracts on 2026-12-19 and 2026-12-31).
# Weston chose flat names for the Greeks (2026-12-31), shared with the positions and risk tools, so each of the
# connector's names maps to one of ours. A rename on either side must change this table.
IBKR_TO_OURS = {
    "implied_vol": "iv",
    "option_greeks.delta": "delta",
    "option_greeks.gamma": "gamma",
    "option_greeks.theta": "theta",
    "option_greeks.vega": "vega",
    "option_greeks.option_price": "model_price",
}
IBKR_RESHAPED = {"bid_ask": {"bid", "ask", "mid"}, "last": {"last"}, "prior_close": {"close"}, "top_status": {"data"}}  # ours are flat, as get_price_snapshot's
IBKR_LEFT_OUT = {
    "option_midpoint_iv",
    "option_open_interest",
    "option_volume",
    "volume",
    "change",
    "plprice",
}  # TWS has no midpoint-IV tick; the rest are not in the brief
IDENTITY = {
    "symbol",
    "expiry",
    "strike",
    "right",
    "trading_class",
    "multiplier",
    "currency",
    "exchange",
    "underlying",
    "price_magnifier",
    "contract_id",
    "description",
}
OURS = IDENTITY | {
    "greeks_source",
    "underlying_price",
    "rate",
    "bid_iv",
    "ask_iv",
}  # bid_iv and ask_iv: TWS's, no connector counterpart  # and note, on a row that needs one
GREEK_KEYS = ("iv", "delta", "gamma", "theta", "vega", "model_price")
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
MES = {"symbol": "MES", "expiry": "20261211", "strikes": [7175, 7225]}


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(marketdata, "now", lambda: NOW)


async def test_option_quotes_pin_the_ibkr_connector_fields(fake: FakeIB) -> None:
    out = await marketdata.option_quotes(fake, **MES)
    reshaped = set().union(*IBKR_RESHAPED.values())
    assert set(IBKR_TO_OURS.values()) == set(GREEK_KEYS)
    for row in out["quotes"]:
        assert set(row) == set(IBKR_TO_OURS.values()) | reshaped | OURS
        assert not {"implied_vol", "option_greeks", "option_price"} & set(row)  # the connector's own names are not used
        assert not IBKR_LEFT_OUT & set(row)
    assert set(out) == {"count", "quotes", "skipped"}


async def test_option_quotes_with_model_greeks_are_from_tws(fake: FakeIB) -> None:
    out = await marketdata.option_quotes(fake, **MES)
    assert out["count"] == 4
    assert [(row["strike"], row["right"]) for row in out["quotes"]] == [("7175", "C"), ("7175", "P"), ("7225", "C"), ("7225", "P")]
    row = out["quotes"][0]
    assert {key: row[key] for key in IDENTITY - {"contract_id"}} == {
        "symbol": "MES",
        "expiry": "20261211",
        "strike": "7175",
        "right": "C",
        "trading_class": "MS2E",
        "multiplier": 5.0,
        "currency": "USD",
        "exchange": "CME",
        "underlying": "MESZ6",
        "price_magnifier": 1,
        "description": "MES (MS2E) Dec11'26 7175 Call Fut.Option(5) @CME",
    }
    assert isinstance(row["contract_id"], int)
    assert (row["bid"], row["ask"], row["mid"], row["last"], row["close"], row["data"]) == (50.0, 52.5, 51.25, None, 61.75, "live")
    assert row["greeks_source"] == "tws"
    assert {key: row[key] for key in GREEK_KEYS} == {"iv": 0.125, "delta": 0.52, "gamma": 0.0032, "theta": -3.84, "vega": 3.96, "model_price": 51.6}
    assert row["model_price"] != row["mid"]  # TWS's model price, not the mid
    assert row["underlying_price"] == 7206.0  # TWS's own, from the model Greeks, not the future's last
    assert row["rate"] is None  # TWS does not say which rate its model used
    assert (row["bid_iv"], row["ask_iv"]) == (0.121, 0.129)  # TWS's own, at the bid and at the ask
    assert list(row)[list(row).index("iv") :] == [
        "iv",
        "bid_iv",
        "ask_iv",
        "delta",
        "gamma",
        "theta",
        "vega",
        "model_price",
        "greeks_source",
        "underlying_price",
        "rate",
    ]
    assert "note" not in row and "note" not in out and out["skipped"] == []


async def test_option_quotes_cancel_every_line_on_success(fake: FakeIB) -> None:
    await marketdata.option_quotes(fake, **MES)
    assert len(fake.streams) == 5 and fake.streams[0] == "MESZ6"  # the underlying first, then four options
    assert sorted(fake.cancelled) == sorted(fake.streams) and fake.open_lines == [] and marketdata._lines == {}


async def test_option_quotes_wait_only_until_the_greeks_arrive(fake: FakeIB) -> None:
    fake.price_delay, fake.greeks_delay = 0.01, 0.03
    loop = asyncio.get_running_loop()
    start = loop.time()
    out = await marketdata.option_quotes(fake, **MES, wait=5.0)
    assert loop.time() - start < 1.0
    assert {row["greeks_source"] for row in out["quotes"]} == {"tws"} and fake.open_lines == []


async def test_option_quotes_without_model_greeks_are_computed_from_the_mid(fake: FakeIB) -> None:
    # The fake's MESZ6 last is 7206.25; MS2E expires 2026-12-11 15:00 US/Central, two days and six hours after NOW.
    years = greeks.years_to_expiry(datetime(2026, 12, 11, 21, 0, tzinfo=UTC), NOW)
    truth = greeks.black76(greeks.OptionInputs("C", 7206.25, 7175.0, years, 0.04), 0.2)
    fake.option_ticks["MS2E 20261211 C7175"] = option_tick(truth.price - 0.5, truth.price + 0.5, 60.0)
    out = await marketdata.option_quotes(fake, **MES, right="C", wait=0.05)
    computed, from_tws = out["quotes"]
    assert computed["greeks_source"] == "computed" and computed["iv"] == pytest.approx(0.2, abs=1e-6)
    assert {key: computed[key] for key in GREEK_KEYS[1:]} == pytest.approx(
        {"delta": truth.delta, "gamma": truth.gamma, "theta": truth.theta, "vega": truth.vega, "model_price": truth.price}
    )
    assert computed["model_price"] == pytest.approx(computed["mid"])  # the price the solved iv reproduces
    assert computed["rate"] == 0.04 and from_tws["rate"] is None
    assert (computed["bid_iv"], computed["ask_iv"]) == (None, None) and from_tws["bid_iv"] == 0.121  # never computed here
    assert computed["underlying_price"] == 7206.25 and "computed from the mid" in computed["note"]
    assert from_tws["greeks_source"] == "tws" and "note" not in from_tws
    assert (
        "no model Greeks for 1 of 2 contracts within 0.05 seconds" in out["note"] and "Black-76" in out["note"] and "fixed TWS_RATE rate (4.00%" in out["note"]
    )
    assert "approximate for American options" in out["note"] and "16:00 New York" not in out["note"]


async def test_option_quotes_closed_market_gives_null_greeks_and_says_why(fake: FakeIB) -> None:
    fake.option_ticks["AAPL 20261218 C350"] = fake.option_ticks["AAPL 20261218 P350"] = CLOSED_TICK
    out = await marketdata.option_quotes(fake, "AAPL", "20261218", [350], wait=0.05)
    for row in out["quotes"]:
        assert (row["symbol"], row["underlying"], row["multiplier"], row["trading_class"]) == ("AAPL", "AAPL", 100.0, "AAPL")
        assert (row["bid"], row["ask"], row["mid"], row["close"]) == (None, None, None, 5.3)
        assert all(row[key] is None for key in (*GREEK_KEYS, "bid_iv", "ask_iv")) and row["greeks_source"] is None and row["rate"] is None
        assert "no bid and ask to compute them from" in row["note"] and row["underlying_price"] == 348.57
    assert "no model Greeks for 2 of 2 contracts" in out["note"] and "Black" not in out["note"]
    assert fake.open_lines == []


async def test_option_quotes_never_wait_past_the_timeout_and_still_cancel(fake: FakeIB) -> None:
    fake.greeks_delay = None  # model Greeks never arrive
    loop = asyncio.get_running_loop()
    start = loop.time()
    out = await marketdata.option_quotes(fake, **MES, wait=0.1)
    assert 0.1 <= loop.time() - start < 1.0
    assert {row["greeks_source"] for row in out["quotes"]} == {"computed"}
    assert sorted(fake.cancelled) == sorted(fake.streams) and len(fake.streams) == 5 and fake.open_lines == []


async def test_option_quotes_cancel_every_line_when_the_request_times_out(fake: FakeIB) -> None:
    fake.greeks_delay = None
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(marketdata.option_quotes(fake, **MES, wait=30.0), 0.1)  # as server.answer() does
    assert len(fake.streams) == 5 and sorted(fake.cancelled) == sorted(fake.streams) and fake.open_lines == [] and marketdata._lines == {}


async def test_option_quotes_a_one_sided_quote_is_not_a_mid(fake: FakeIB) -> None:
    fake.option_ticks["MS2E 20261211 C7175"] = option_tick(0.0, 0.05, 0.05)
    out = await marketdata.option_quotes(fake, "MES", "20261211", [7175], "C", wait=0.05)
    row = out["quotes"][0]
    assert (row["bid"], row["ask"], row["mid"]) == (0.0, 0.05, None) and row["greeks_source"] is None and "no bid and ask" in row["note"]


async def test_option_quotes_a_mid_no_volatility_prices_says_so(fake: FakeIB) -> None:
    fake.option_ticks["MS2E 20261211 C7175"] = option_tick(9.0, 11.0, 10.0)  # under intrinsic: the future is at 7206.25
    row = (await marketdata.option_quotes(fake, "MES", "20261211", [7175], "C", wait=0.05))["quotes"][0]
    assert row["delta"] is None and row["greeks_source"] is None and "mid is at or under discounted intrinsic value" in row["note"]


async def test_option_quotes_use_tws_underlying_when_its_own_line_is_silent(fake: FakeIB) -> None:
    # Another tool's pending snapshot can starve the underlying's stream (paper TWS, 2026-12-31).
    fake.silent_streams.add("MESZ6")
    fake.option_ticks["MS2E 20261211 C7175"] = option_tick(40.0, 42.0, 60.0)
    computed, from_tws = (await marketdata.option_quotes(fake, **MES, right="C", wait=0.05))["quotes"]
    assert from_tws["greeks_source"] == "tws" and from_tws["underlying_price"] == 7206.0
    assert computed["greeks_source"] == "computed" and computed["underlying_price"] == 7206.0


async def test_option_quotes_wait_for_the_underlying_when_tws_greeks_carry_no_price(fake: FakeIB) -> None:
    # Paper TWS (2026-12-31): MES model Greeks came with undPrice None, and the future's line ticked after them.
    bare = OptionComputation(tickAttrib=0, impliedVol=0.125, delta=0.52, optPrice=51.6, gamma=0.0032, vega=3.96, theta=-3.84, undPrice=None)
    fake.option_ticks["MS2E 20261211 C7175"] = option_tick(50.0, 52.5, 61.75, bare)
    fake.slow_streams["MESZ6"] = 0.1
    row = (await marketdata.option_quotes(fake, "MES", "20261211", [7175], "C", wait=2.0))["quotes"][0]
    assert row["greeks_source"] == "tws" and row["underlying_price"] == 7206.25  # the future's last, once its line ticked


async def test_option_quotes_do_not_wait_for_the_underlying_when_tws_sent_its_price(fake: FakeIB) -> None:
    fake.silent_streams.add("MESZ6")
    loop = asyncio.get_running_loop()
    start = loop.time()
    row = (await marketdata.option_quotes(fake, "MES", "20261211", [7175], "C", wait=5.0))["quotes"][0]
    assert loop.time() - start < 1.0 and row["underlying_price"] == 7206.0


async def test_option_quotes_no_underlying_price_at_all_says_so(fake: FakeIB) -> None:
    fake.silent_streams.add("MESZ6")
    fake.greeks_delay = None
    row = (await marketdata.option_quotes(fake, "MES", "20261211", [7175], "C", wait=0.05))["quotes"][0]
    assert row["greeks_source"] is None and row["underlying_price"] is None and "no underlying price" in row["note"]


async def test_option_quotes_skip_missing_strikes_and_name_them(fake: FakeIB) -> None:
    out = await marketdata.option_quotes(fake, "MES", "20261211", [7200, 7210])
    assert [(row["strike"], row["right"]) for row in out["quotes"]] == [("7200", "C")] and out["count"] == 1
    assert [(row["strike"], row["right"]) for row in out["skipped"]] == [("7200", "P"), ("7210", "C"), ("7210", "P")]
    assert fake.streams == ["MESZ6", "MS2E 20261211 C7200"]  # no line for a contract TWS does not list


async def test_option_quotes_magnified_root_keeps_tws_units_and_says_so(fake: FakeIB) -> None:
    # ZC: the future is quoted in cents (ZCH7 close 441.5) and so is the option; strike and Greeks are in dollars.
    years = greeks.years_to_expiry(datetime(2027, 1, 22, 21, 0, tzinfo=UTC), NOW)  # no expiry time for CBOT in the fake: 16:00 New York
    truth = greeks.black76(greeks.OptionInputs("C", 4.415, 4.4, years, 0.04), 0.25)
    fake.greeks_delay = None
    fake.option_ticks["OZC 20270122 C440"] = option_tick(truth.price * 100 - 0.25, truth.price * 100 + 0.25, 9.0)
    out = await marketdata.option_quotes(fake, "ZC", "20270122", ["4.4"], "C", wait=0.05)
    row = out["quotes"][0]
    assert row["price_magnifier"] == 100 and row["underlying"] == "ZCH7" and row["strike"] == "4.4"
    assert row["mid"] == pytest.approx(truth.price * 100) and row["underlying_price"] == pytest.approx(4.415)
    assert row["iv"] == pytest.approx(0.25, abs=1e-6) and row["model_price"] == pytest.approx(truth.price)
    assert "TWS quotes ZC prices at price_magnifier times the strike's unit" in out["note"] and "16:00 New York: an assumption" in out["note"]


async def test_option_quotes_stock_option_uses_black_scholes(fake: FakeIB) -> None:
    years = greeks.years_to_expiry(datetime(2026, 12, 18, 21, 15, tzinfo=UTC), NOW)  # 16:15 US/Eastern
    truth = greeks.black_scholes(greeks.OptionInputs("P", 348.57, 350.0, years, 0.03), 0.3)
    fake.greeks_delay = None
    fake.option_ticks["AAPL 20261218 P350"] = option_tick(truth.price - 0.05, truth.price + 0.05, 5.0)
    out = await marketdata.option_quotes(fake, "AAPL", "20261218", [350], "P", wait=0.05, rate=0.03)
    row = out["quotes"][0]
    assert row["greeks_source"] == "computed" and row["iv"] == pytest.approx(0.3, abs=1e-6)
    assert (
        row["delta"] == pytest.approx(truth.delta)
        and "Black-Scholes with no dividends at the fixed TWS_RATE rate (3.00%" in out["note"]
        and row["rate"] == 0.03
    )


async def test_option_quotes_errors_open_no_line(fake: FakeIB) -> None:
    with pytest.raises(ContractError, match="one call quotes at most 40"):
        await marketdata.option_quotes(fake, "MES", "20261211", list(range(7000, 7525, 25)))
    with pytest.raises(ContractError, match="Use get_option_chain"):
        await marketdata.option_quotes(fake, "MES", "20261212", [7175])
    assert fake.streams == []


async def _chain_ids(fake: FakeIB, *asks: tuple[str, str, float, str]) -> list[int]:
    """Contract ids as get_option_chain would hand them out, one per (symbol, expiry, strike, right)."""
    ids = []
    for sym, expiry, strike, right in asks:
        found = (await marketdata.contracts.resolve_options(fake, sym, expiry, [strike], right)).found
        ids.append(found[0].contract.conId)  # type: ignore[union-attr]
    return ids


async def test_option_quotes_every_class_on_a_shared_date_has_its_own_rows(fake: FakeIB) -> None:
    # CL's Jan 14 is listed by LO (on CLG7) and XL2 (on CLH7): both come back, each row naming its class and underlying.
    out = await marketdata.option_quotes(fake, "CL", "20270114", [57])
    assert [(row["trading_class"], row["underlying"], row["right"]) for row in out["quotes"]] == [
        ("LO", "CLG7", "C"),
        ("LO", "CLG7", "P"),
        ("XL2", "CLH7", "C"),
        ("XL2", "CLH7", "P"),
    ]
    assert len({row["contract_id"] for row in out["quotes"]}) == 4 and len({row["description"] for row in out["quotes"]}) == 4
    assert fake.streams[:2] == ["CLG7", "CLH7"] and len(fake.streams) == 6 and fake.open_lines == []
    narrowed = await marketdata.option_quotes(fake, "CL", "20270114", [57], trading_class="XL2")
    assert {row["trading_class"] for row in narrowed["quotes"]} == {"XL2"} and narrowed["count"] == 2


async def test_option_quotes_each_class_rests_on_its_own_underlying(fake: FakeIB) -> None:
    # No model Greeks: each class is computed from its own future's price, not the first one's.
    fake.greeks_delay = None
    fake.option_ticks["CLH7"] = Ticker(close=58.4, marketDataType=1)  # the fake's CLG7 closed at 57.2
    fake.option_ticks["LO 20270114 C57"] = fake.option_ticks["XL2 20270114 C57"] = option_tick(1.9, 2.1, 2.0)
    out = await marketdata.option_quotes(fake, "CL", "20270114", [57], "C", wait=0.05)
    assert [(row["trading_class"], row["underlying_price"], row["greeks_source"]) for row in out["quotes"]] == [
        ("LO", 57.2, "computed"),
        ("XL2", 58.4, "computed"),
    ]


async def test_option_quotes_by_contract_id_match_the_symbol_form(fake: FakeIB) -> None:
    by_symbol = await marketdata.option_quotes(fake, **MES)
    ids = [row["contract_id"] for row in by_symbol["quotes"]]
    fake.streams.clear(), fake.cancelled.clear()
    by_id = await marketdata.option_quotes(fake, contract_ids=list(reversed(ids)))
    assert by_id["quotes"] == list(reversed(by_symbol["quotes"])) and by_id["skipped"] == []  # the order given, the same rows
    assert fake.streams[0] == "MESZ6" and len(fake.streams) == 5 and sorted(fake.cancelled) == sorted(fake.streams) and fake.open_lines == []


async def test_option_quotes_by_contract_id_mix_underlyings_and_expiries(fake: FakeIB) -> None:
    ids = await _chain_ids(fake, ("AAPL", "20261218", 350, "P"), ("MES", "20261211", 7175, "C"), ("ZC", "20270122", 4.4, "C"))
    out = await marketdata.option_quotes(fake, contract_ids=ids)
    assert [(row["symbol"], row["expiry"], row["strike"], row["right"], row["underlying"], row["price_magnifier"]) for row in out["quotes"]] == [
        ("AAPL", "20261218", "350", "P", "AAPL", 1),
        ("MES", "20261211", "7175", "C", "MESZ6", 1),
        ("ZC", "20270122", "4.4", "C", "ZCH7", 100),
    ]
    assert [row["contract_id"] for row in out["quotes"]] == ids
    assert fake.streams[:3] == ["AAPL", "MESZ6", "ZCH7"] and len(fake.streams) == 6 and fake.open_lines == []


async def test_option_quotes_by_contract_id_skip_an_unknown_id_and_refuse_a_future(fake: FakeIB) -> None:
    (good,) = await _chain_ids(fake, ("MES", "20261211", 7175, "C"))
    out = await marketdata.option_quotes(fake, contract_ids=[good, 7])
    assert out["count"] == 1 and out["skipped"] == [{"contract_id": 7, "reason": "TWS lists no contract with that id."}]
    future = fake_ib.CONTRACT_DETAILS[("FUT", "MES", "CME")][0].contract
    assert future is not None
    fake.streams.clear()
    with pytest.raises(ContractError, match=r"\(FUT\), not an option"):
        await marketdata.option_quotes(fake, contract_ids=[good, future.conId])
    assert fake.streams == []


async def test_option_quotes_take_one_form_or_the_other(fake: FakeIB) -> None:
    for extra in ({"symbol": "MES"}, {"expiry": "20261211"}, {"strikes": [7175]}, {"right": "C"}, {"month": "Z6"}, {"trading_class": "MS2E"}):
        with pytest.raises(ContractError, match="Give either contract_ids, or symbol with expiry and strikes, not both"):
            await marketdata.option_quotes(fake, contract_ids=[7], **extra)
    with pytest.raises(ContractError, match=r"Give contract_ids, or symbol, expiry and strikes together \(expiry, strikes missing\)"):
        await marketdata.option_quotes(fake, "MES")
    with pytest.raises(ContractError, match=r"\(symbol, expiry, strikes missing\)"):
        await marketdata.option_quotes(fake)
    assert fake.requests == [] and fake.option_requests == [] and fake.id_requests == [] and fake.streams == []


async def test_quote_options_takes_resolved_contracts_without_the_tool(fake: FakeIB) -> None:
    # The path the positions tool uses: resolve held contract ids, then quote them.
    ids = await _chain_ids(fake, ("MES", "20261211", 7175, "C"), ("AAPL", "20261218", 350, "P"))
    opts = await marketdata.contracts.resolve_option_ids(fake, ids)
    rows = await marketdata.quote_options(fake, opts.found, opts.underlyings)
    assert [row["contract_id"] for row in rows] == ids and {row["greeks_source"] for row in rows} == {"tws"}
    assert fake.open_lines == [] and marketdata._lines == {}
    rows = await marketdata.quote_options(fake, opts.found, {})  # underlyings unknown: no line for them, TWS's own price
    assert [row["underlying"] for row in rows] == ["MESZ6", "AAPL"] and all(row["underlying_price"] == 7206.0 for row in rows)


async def test_option_quotes_take_the_rate_from_one_place(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    # rate_for is the seam a curve by expiry would replace: what it returns is what the row is computed with, and says.
    seen: list[tuple[datetime, float]] = []

    def curve(expiry: datetime, rate: float) -> float:
        seen.append((expiry, rate))
        return 0.07

    monkeypatch.setattr(marketdata, "rate_for", curve)
    fake.greeks_delay = None
    fake.option_ticks["MS2E 20261211 C7175"] = option_tick(60.0, 62.0, 61.0)
    row = (await marketdata.option_quotes(fake, "MES", "20261211", [7175], "C", wait=0.05, rate=0.04))["quotes"][0]
    assert row["greeks_source"] == "computed" and row["rate"] == 0.07
    assert seen == [(datetime(2026, 12, 11, 21, 0, tzinfo=UTC), 0.04)]  # the option's own expiry moment, and the constant


@pytest.mark.parametrize(
    ("bid_iv", "ask_iv", "expected"),
    [
        (0.121, 0.129, (0.121, 0.129)),
        (None, 0.129, (None, 0.129)),  # one side only: a bid under intrinsic value has no volatility
        (0.121, None, (0.121, None)),
        (None, None, (None, None)),
        (-1.0, 0.0, (None, None)),  # placeholders
        (float("nan"), 1.7976931348623157e308, (None, None)),
        (-0.2, 100.0, (None, None)),
    ],
)
async def test_option_quotes_bid_and_ask_iv_are_tws_values_or_null(fake: FakeIB, bid_iv: float | None, ask_iv: float | None, expected: tuple[Any, Any]) -> None:
    fake.option_ticks["MS2E 20261211 C7175"] = option_tick(50.0, 52.5, 61.75, MODEL_GREEKS, bid_iv=bid_iv, ask_iv=ask_iv)
    row = (await marketdata.option_quotes(fake, "MES", "20261211", [7175], "C"))["quotes"][0]
    assert (row["bid_iv"], row["ask_iv"]) == expected and row["greeks_source"] == "tws" and row["iv"] == 0.125


async def test_option_quotes_bid_and_ask_iv_are_not_waited_for_or_computed(fake: FakeIB) -> None:
    # Bid and ask computations with no model Greeks: the row is computed, and its bid_iv and ask_iv stay null.
    fake.option_ticks["MS2E 20261211 C7175"] = option_tick(60.0, 62.0, 61.0, bid_iv=0.121, ask_iv=0.129)
    row = (await marketdata.option_quotes(fake, "MES", "20261211", [7175], "C", wait=0.05))["quotes"][0]
    assert row["greeks_source"] == "computed" and (row["bid_iv"], row["ask_iv"]) == (None, None)
    # An empty computation object, as TWS can send: null, and the wait is not held open for it.
    empty = OptionComputation(tickAttrib=0, impliedVol=None, delta=None, optPrice=None, pvDividend=None, gamma=None, vega=None, theta=None, undPrice=None)
    tick = option_tick(50.0, 52.5, 61.75, MODEL_GREEKS)
    tick.bidGreeks = empty
    fake.option_ticks["MS2E 20261211 C7175"] = tick
    loop = asyncio.get_running_loop()
    start = loop.time()
    row = (await marketdata.option_quotes(fake, "MES", "20261211", [7175], "C", wait=5.0))["quotes"][0]
    assert loop.time() - start < 1.0 and row["greeks_source"] == "tws" and (row["bid_iv"], row["ask_iv"]) == (None, None)


async def test_option_quotes_reports_delayed_data(fake: FakeIB) -> None:
    fake.option_ticks["MS2E 20261211 C7175"] = option_tick(50.0, 52.5, 61.75, MODEL_GREEKS, kind=3)
    row = (await marketdata.option_quotes(fake, "MES", "20261211", [7175], "C"))["quotes"][0]
    assert row["data"] == "delayed"


async def test_streaming_cancels_when_the_block_raises(fake: FakeIB) -> None:
    (mes,) = [d.contract for d in (await marketdata.contracts.resolve_options(fake, "MES", "20261211", [7175], "C")).found]
    with pytest.raises(RuntimeError), marketdata.streaming(fake, [mes]):
        raise RuntimeError("boom")
    assert fake.cancelled == ["MS2E 20261211 C7175"] and fake.open_lines == []


async def test_streaming_shares_a_line_between_overlapping_calls(fake: FakeIB) -> None:
    # Two calls at once on one contract (the future under two expiries): ib_async gives both the same Ticker,
    # so the line is cancelled only when the last of them is done.
    (mes,) = [d.contract for d in (await marketdata.contracts.resolve_options(fake, "MES", "20261211", [7175], "C")).found]
    with marketdata.streaming(fake, [mes]) as outer:
        with marketdata.streaming(fake, [mes]) as inner:
            assert inner[0] is outer[0] and fake.streams == ["MS2E 20261211 C7175"]
        assert fake.cancelled == [] and fake.open_lines == ["MS2E 20261211 C7175"]
    assert fake.cancelled == ["MS2E 20261211 C7175"] and marketdata._lines == {}


async def test_streaming_survives_a_dropped_session(fake: FakeIB, monkeypatch: pytest.MonkeyPatch) -> None:
    def gone(_contract: Contract) -> bool:
        raise ConnectionError("Not connected")

    (mes,) = [d.contract for d in (await marketdata.contracts.resolve_options(fake, "MES", "20261211", [7175], "C")).found]
    monkeypatch.setattr(fake, "cancelMktData", gone)
    with marketdata.streaming(fake, [mes]):
        pass
    assert marketdata._lines == {}


def test_model_greeks_keep_a_theta_of_minus_one_and_need_all_four() -> None:
    whole = OptionComputation(tickAttrib=0, impliedVol=0.2, delta=0.5, optPrice=10.0, gamma=0.01, vega=1.0, theta=-1.0, undPrice=100.0)
    out = marketdata.model_greeks(Ticker(modelGreeks=whole))
    assert out == {"iv": 0.2, "delta": 0.5, "gamma": 0.01, "theta": -1.0, "vega": 1.0, "model_price": 10.0, "underlying_price": 100.0}
    partial = OptionComputation(tickAttrib=0, impliedVol=0.2, delta=0.5, optPrice=10.0, gamma=None, vega=1.0, theta=-1.0, undPrice=100.0)
    assert marketdata.model_greeks(Ticker(modelGreeks=partial)) is None and marketdata.model_greeks(Ticker()) is None
