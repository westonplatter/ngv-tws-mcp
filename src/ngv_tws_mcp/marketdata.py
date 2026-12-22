"""Snapshots, price history and ticker-to-JSON."""

import asyncio
import math
from datetime import UTC, date, datetime
from typing import Any, Literal, get_args

from ib_async import BarData, Contract, ContractDetails

from ngv_tws_mcp import contracts
from ngv_tws_mcp.config import MARKET_DATA_TYPES

# The hosted IBKR connector's step and period values (its get_price_history schema, 2026-12-19).
Step = Literal[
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
Period = Literal["ONE_DAY", "TWO_DAYS", "THREE_DAYS", "ONE_WEEK", "TWO_WEEKS", "ONE_MONTH", "THREE_MONTHS", "SIX_MONTHS", "ONE_YEAR", "TWO_YEARS", "FIVE_YEARS"]
What = Literal["TRADES", "MIDPOINT", "OPTION_IMPLIED_VOLATILITY"]
SecurityType = Literal["FUT", "STK", "IND"]

# step -> (TWS bar size, seconds per bar). Every one answered on paper TWS, 2026-12-19.
STEPS: dict[str, tuple[str, int]] = {
    "THIRTY_SECS": ("30 secs", 30),
    "ONE_MIN": ("1 min", 60),
    "TWO_MINS": ("2 mins", 120),
    "FIVE_MINS": ("5 mins", 300),
    "TEN_MINS": ("10 mins", 600),
    "FIFTEEN_MINS": ("15 mins", 900),
    "THIRTY_MINS": ("30 mins", 1800),
    "ONE_HOUR": ("1 hour", 3600),
    "TWO_HOURS": ("2 hours", 7200),
    "FOUR_HOURS": ("4 hours", 14400),
    "ONE_DAY": ("1 day", 86400),
    "ONE_WEEK": ("1 week", 7 * 86400),
    "ONE_MONTH": ("1 month", 30 * 86400),
}
# period -> (TWS duration, fewest trading days it can hold, allowing for holidays).
PERIODS: dict[str, tuple[str, int]] = {
    "ONE_DAY": ("1 D", 1),
    "TWO_DAYS": ("2 D", 2),
    "THREE_DAYS": ("3 D", 3),
    "ONE_WEEK": ("1 W", 4),
    "TWO_WEEKS": ("2 W", 8),
    "ONE_MONTH": ("1 M", 18),
    "THREE_MONTHS": ("3 M", 58),
    "SIX_MONTHS": ("6 M", 120),
    "ONE_YEAR": ("1 Y", 245),
    "TWO_YEARS": ("2 Y", 495),
    "FIVE_YEARS": ("5 Y", 1245),
}
WHATS: tuple[str, ...] = get_args(What)
MAX_BARS = 1000  # IBKR's Web API history limit; also keeps one answer readable
SECONDS_LIMIT = 86400  # the longest duration TWS takes in seconds
SESSION_SECONDS = 23400  # 6.5 hours, for sizing a step_count request in days when TWS sent no session times
SHORTEST_SESSION = 3600  # sizing never assumes a shorter trading day; check_history_request assumes the same
MOST_YEARS = 50  # paper TWS (2026-12-19) refused 69 Y and longer with error 162; 68 Y answered
DAYS_PER_YEAR = 240  # fewer trading days than any year has, so N years always hold N * 240 daily bars
# step -> (TWS duration unit, the most of that unit TWS takes, the fewest bars a year holds)
LONG_STEPS: dict[str, tuple[str, int, int]] = {"ONE_DAY": ("D", 365, DAYS_PER_YEAR), "ONE_WEEK": ("W", 52, 52), "ONE_MONTH": ("M", 12, 12)}
CALENDAR_DAYS = {"D": 1, "W": 7, "M": 31, "Y": 366}  # the most calendar days in one of each duration unit
REFUSED_BELOW = 2100  # TWS codes from 2100 up are warnings, such as data farm notices


class HistoryError(Exception):
    """A history request that cannot be sent, or that TWS refused. The message is for the user."""


def session_seconds(details: ContractDetails, outside_rth: bool) -> int:
    """The shortest trading day in the contract's own schedule, in seconds, and never under an hour.

    Regular hours read the liquid hours and all hours the trading hours, both already on the
    resolved contract details. With no usable schedule, SESSION_SECONDS. Paper TWS (2026-12-19):
    regular sessions of 6.5 h for AAPL, 7.5 h for MES and 5 h for CL, with 3.5 h half days.
    """
    try:
        sessions = details.tradingSessions() if outside_rth else details.liquidSessions()
    except (ValueError, KeyError):  # no time zone, an unknown one, or a format ib_async cannot read
        sessions = []
    lengths = [(s.end - s.start).total_seconds() for s in sessions if s.end > s.start]
    return max(SHORTEST_SESSION, int(min(lengths))) if lengths else SESSION_SECONDS


def history_duration(step: str, period: str | None, step_count: int | None, session: int = SESSION_SECONDS) -> str:
    """The TWS duration for a period, or one long enough to hold step_count bars.

    Paper TWS (2026-12-19): N D of daily bars and N W of weekly bars gave N bars, N M of monthly
    bars N + 1; seconds count back over trading time; over 365 days must be asked in years, and
    past 68 years it refuses, so years stop at MOST_YEARS and a short answer says so in the note.
    Intraday bars past 86,400 s are asked in trading days of `session` seconds, counting only
    whole bars in a day so a partial bar at the close never makes the request too short.
    """
    if period is not None:
        return PERIODS[period][0]
    assert step_count is not None  # nosec B101 — narrows the type; check_history_request requires one of the two
    if step in LONG_STEPS:
        count, (unit, most, per_year) = step_count, LONG_STEPS[step]
    else:
        seconds = step_count * STEPS[step][1]
        if seconds <= SECONDS_LIMIT:
            return f"{seconds} S"
        per_day = max(1, session // STEPS[step][1])
        count, unit, most, per_year = math.ceil(step_count / per_day), "D", 365, DAYS_PER_YEAR
    return f"{count} {unit}" if count <= most else f"{min(math.ceil((count + 1) / per_year), MOST_YEARS)} Y"


def larger_step(step: str, period: str, bars: int) -> str | None:
    """The smallest step above `step` sure to hold a period that gave `bars` bars, within MAX_BARS.

    Daily and longer: one bar per calendar day, week or 30 days of the period, plus one. Intraday:
    the same trading time in longer bars, plus one partial bar per calendar day.
    """
    amount, unit = PERIODS[period][0].split()
    days = int(amount) * CALENDAR_DAYS[unit]
    names = list(STEPS)
    for name in names[names.index(step) + 1 :]:
        seconds = STEPS[name][1]
        if seconds >= 86400:
            most = days * 86400 // seconds + 1
        else:
            most = math.ceil(bars * STEPS[step][1] / seconds) + days + 1
        if most <= MAX_BARS:
            return name
    return None


def check_history_request(step: str, period: str | None, step_count: int | None, what: str) -> None:
    """Refuse a request TWS would reject, or one sure to pass MAX_BARS, before anything is sent."""
    if step not in STEPS:
        raise HistoryError(f"step must be one of {', '.join(STEPS)}, not {step!r}.")
    if what not in WHATS:
        raise HistoryError(f"what must be TRADES, MIDPOINT or OPTION_IMPLIED_VOLATILITY, not {what!r}.")
    if (period is None) == (step_count is None):
        raise HistoryError("Give exactly one of period and step_count.")
    if period is not None and period not in PERIODS:
        raise HistoryError(f"period must be one of {', '.join(PERIODS)}, not {period!r}.")
    if step_count is not None and not 1 <= step_count <= MAX_BARS:
        raise HistoryError(f"step_count must be from 1 to {MAX_BARS}, not {step_count}.")
    seconds = STEPS[step][1]
    if period is not None and seconds < 86400:
        # At least one trading hour a day: a request over the limit even then is refused unsent.
        # Paper TWS left a year of 1-minute bars unanswered for 20 s (2026-12-19).
        fewest = PERIODS[period][1] * 3600 // seconds
        if fewest > MAX_BARS:
            raise HistoryError(f"{period} of {step} bars is more than {MAX_BARS} bars. Use a larger step, a shorter period, or step_count.")


def bar_time(when: date | datetime) -> str:
    """An ISO date for daily bars and longer; an ISO date-time in UTC for intraday bars."""
    if isinstance(when, datetime):
        return (when.astimezone(UTC) if when.tzinfo else when.replace(tzinfo=UTC)).isoformat()
    return when.isoformat()


def bar_to_dict(bar: BarData, volatility: bool = False) -> dict[str, Any]:
    """One bar as JSON. Volatility bars have no volume; a volume of -1 (no value) becomes null.

    Prices keep -1.0: a spread or a future such as CL in 2020 can trade there.
    """
    row: dict[str, Any] = {"time": bar_time(bar.date), "open": price(bar.open), "high": price(bar.high), "low": price(bar.low), "close": price(bar.close)}
    if not volatility:
        row["volume"] = clean(bar.volume)
    return row


async def history_bars(ib: Any, contract: Contract, duration: str, size: str, what: str, outside_rth: bool) -> list[BarData]:
    """One historical request, no streaming. TWS refuses by sending no bars and an error code, so that text is kept.

    Errors are matched to this request by its reqId (`BarDataList.reqId`), so a concurrent call
    about the same contract cannot lend its error, and an error with no contract attached still
    counts. With none for this request, errors addressed to no request (reqId -1) explain an
    empty answer instead.
    """
    errors: list[tuple[int, str]] = []

    def on_error(req_id: int, code: int, message: str, _about: Contract | None) -> None:
        if code < REFUSED_BELOW:
            errors.append((req_id, f"TWS error {code}: {message}"))

    ib.errorEvent += on_error
    try:
        bars = await ib.reqHistoricalDataAsync(contract, "", duration, size, what, not outside_rth, keepUpToDate=False)
    finally:
        ib.errorEvent -= on_error
    if not bars:
        own = getattr(bars, "reqId", None)
        refused = [text for req_id, text in errors if req_id == own] or [text for req_id, text in errors if req_id == -1]
        if refused:
            raise HistoryError(f"TWS refused the history request for {contract.localSymbol or contract.symbol}. {' '.join(refused)}")
    return list(bars or [])


async def price_history(  # noqa: PLR0913 - one argument per tool input
    ib: Any,
    symbol: str,
    step: str = "ONE_DAY",
    period: str | None = None,
    step_count: int | None = None,
    outside_rth: bool = False,
    security_type: str | None = None,
    month: str | None = None,
    exchange: str | None = None,
    what: str = "TRADES",
) -> dict[str, Any]:
    """Bars for one future, stock or index. With neither period nor step_count, one month."""
    if period is None and step_count is None:
        period = "ONE_MONTH"
    check_history_request(step, period, step_count, what)
    details: ContractDetails = await contracts.resolve_underlying(ib, symbol, security_type, month, exchange)
    if details.contract is None:
        raise contracts.ContractError(f"TWS returned no contract for {symbol}.")
    duration = history_duration(step, period, step_count, session_seconds(details, outside_rth))
    bars = await history_bars(ib, details.contract, duration, STEPS[step][0], what, outside_rth)
    if step_count is not None:
        bars = bars[-step_count:]
    elif len(bars) > MAX_BARS:
        assert period is not None  # nosec B101 — narrows the type; set whenever step_count is None
        bigger = larger_step(step, period, len(bars))
        hint = f"A step of {bigger} should fit; or use" if bigger else "Use"
        raise HistoryError(
            f"TWS returned {len(bars)} bars, more than the {MAX_BARS} this tool returns. {hint} a shorter period, or step_count for the latest bars."
        )
    volatility = what == "OPTION_IMPLIED_VOLATILITY"
    identity = contracts.details_to_dict(details)
    result: dict[str, Any] = {key: identity[key] for key in ("symbol", "local_symbol", "sec_type", "exchange", "contract_month", "multiplier")}
    result |= {"what": what, "step": step, "period": period, "step_count": step_count, "outside_rth": outside_rth, "count": len(bars)}
    result["bars"] = [bar_to_dict(bar, volatility) for bar in bars]
    notes = []
    if volatility:
        notes.append("open, high, low and close are implied volatility as a decimal (0.20 is 20%).")
    if not bars:
        notes.append("TWS sent no bars for this request.")
    elif step_count is not None and len(bars) < step_count:
        notes.append(f"TWS had {len(bars)} of the {step_count} bars asked for.")
    if notes:
        result["note"] = " ".join(notes)
    return result


def price(value: Any) -> float | None:
    """A TWS price as a float, or None when TWS sent nothing (None or NaN). -1.0 is a real price."""
    if value is None or math.isnan(float(value)):
        return None
    return float(value)


def clean(value: Any) -> float | None:
    """A TWS number as a float, or None when TWS sent nothing (None, NaN or the -1 placeholder)."""
    if value is None:
        return None
    number = float(value)
    if math.isnan(number) or number == -1.0:
        return None
    return number


def data_mode(ticker: Any, requested: int) -> str:
    """Live or delayed as TWS actually served this ticker, not as requested.

    Paper TWS (2026-12-09), asked for live data, answered MES and SPX delayed
    (warning 2186) and CL and AAPL live in the same session.
    """
    served = getattr(ticker, "marketDataType", None)
    kind = int(served) if served is not None else requested
    return MARKET_DATA_TYPES.get(kind, f"unknown ({kind})")


def ticker_to_dict(ticker: Any, requested: int = 1) -> dict[str, Any]:
    """Bid, ask, mid, last, close, change, volume and the data mode. Missing values are null."""
    bid, ask, last, close = (clean(getattr(ticker, name, None)) for name in ("bid", "ask", "last", "close"))
    mid = (bid + ask) / 2 if bid is not None and ask is not None else None
    price = last if last is not None else mid
    change = round(price - close, 6) if price is not None and close is not None else None
    when = getattr(ticker, "time", None)
    return {
        "bid": bid,
        "ask": ask,
        "mid": mid,
        "last": last,
        "close": close,
        "change": change,
        "change_pct": round(change / close * 100, 4) if change is not None and close else None,
        "volume": clean(getattr(ticker, "volume", None)),
        "data": data_mode(ticker, requested),
        "time": when.isoformat() if when is not None else None,
    }


async def get_tickers(ib: Any, *wanted: Contract) -> list[Any]:
    """One snapshot ticker per contract."""
    return list(await ib.reqTickersAsync(*wanted))


async def get_ticker(ib: Any, contract: Contract) -> Any:
    return (await get_tickers(ib, contract))[0]


async def prices_within(ib: Any, wanted: list[Contract], seconds: float) -> list[float | None]:
    """Last, else mid, else close for each contract; None for each one TWS does not answer in time.

    Each contract is waited on separately, so one silent contract does not blank the others.
    Paper TWS on a Saturday (2026-12-19) never answered an MES snapshot and took 13 s to send CL's close.
    """

    async def price(contract: Contract) -> float | None:
        try:
            quote = ticker_to_dict(await asyncio.wait_for(get_ticker(ib, contract), seconds))
        except TimeoutError:
            return None
        return next((quote[key] for key in ("last", "mid", "close") if quote[key] is not None), None)

    return list(await asyncio.gather(*(price(c) for c in wanted)))


async def price_snapshot(ib: Any, symbol: str, sec_type: str | None = None, month: str | None = None, requested: int = 1) -> dict[str, Any]:
    """Resolve one future, stock or index and return its snapshot quote."""
    details: ContractDetails = await contracts.resolve_underlying(ib, symbol, sec_type, month)
    if details.contract is None:
        raise contracts.ContractError(f"TWS returned no contract for {symbol}.")
    identity = contracts.details_to_dict(details)
    quote = ticker_to_dict(await get_ticker(ib, details.contract), requested)
    result = {key: identity[key] for key in ("symbol", "local_symbol", "sec_type", "exchange", "contract_month", "multiplier")} | quote
    if all(result[key] is None for key in ("bid", "ask", "last", "close")):
        result["note"] = "TWS sent no prices. The market may be closed, or the account may lack market data for this contract."
    return result
