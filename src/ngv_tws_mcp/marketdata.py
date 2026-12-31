"""Snapshots, price history and ticker-to-JSON."""

import asyncio
import contextlib
import math
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any, Literal, get_args

from ib_async import BarData, Contract, ContractDetails

from ngv_tws_mcp import contracts, greeks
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
POLL = 0.05  # seconds between looks at a streaming ticker while waiting for model Greeks
GREEKS = ("delta", "gamma", "theta", "vega")
OptionRight = Literal["C", "P", "both"]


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


# Streaming lines open right now, counted per session and contract, so two calls that share a contract (the
# underlying future of two expiries asked for at once) do not cancel each other's line: ib_async gives every
# stream on a contract the same Ticker, and cancelling it ends the stream for both.
_lines: dict[tuple[int, int], int] = {}


def now() -> datetime:
    """The current moment, timezone-aware; tests patch this so time to expiry is deterministic."""
    return datetime.now(UTC)


@contextlib.contextmanager
def streaming(ib: Any, wanted: list[Contract]) -> Iterator[list[Any]]:
    """One streaming market data line per contract, each cancelled on the way out, whatever happened inside.

    The only place the server holds streaming lines. Paper TWS (2026-12-31): a stream carries an option's
    prices in under a second and its model Greeks in 0.3 to 3.1 s, and can be opened again at once after a
    cancel; a snapshot carries the same but ends only after about 11 s, and until it ends a second request
    for that contract gets nothing. Read the tickers before leaving the block: a cancelled Ticker ends.
    """
    opened: list[tuple[int, int]] = []
    by_key: dict[tuple[int, int], Contract] = {}
    try:
        tickers = []
        for contract in wanted:
            key = (id(ib), contract.conId)
            tickers.append(ib.reqMktData(contract, "", False, False))
            _lines[key] = _lines.get(key, 0) + 1
            opened.append(key)
            by_key[key] = contract
        yield tickers
    finally:
        for key in opened:
            _lines[key] -= 1
            if _lines[key] <= 0:
                del _lines[key]
                with contextlib.suppress(ConnectionError):  # a dropped session has no lines left to cancel
                    ib.cancelMktData(by_key[key])


async def wait_for_greeks(options: list[Any], seconds: float, lines: list[Any | None] | None = None) -> None:
    """Return once every option ticker has model Greeks, or after seconds, whichever is first.

    lines gives each option its underlying's ticker (or None). With one, also wait (inside the same seconds)
    for a price on it, unless that option's model Greeks already carry TWS's own underlying price. Paper TWS
    (2026-12-31): the underlying's line can tick after the options' Greeks, and MES model Greeks sometimes
    come with no underlying price.
    """
    loop = asyncio.get_running_loop()
    end = loop.time() + seconds
    pairs = list(zip(options, lines or [None] * len(options), strict=True))

    def ready() -> bool:
        if any(t.modelGreeks is None for t in options):
            return False
        return all(line is None or price(t.modelGreeks.undPrice) is not None or _first_price(ticker_to_dict(line)) is not None for t, line in pairs)

    while not ready() and (left := end - loop.time()) > 0:
        await asyncio.sleep(min(POLL, left))


def _first_price(quote: dict[str, Any]) -> float | None:
    return next((quote[key] for key in ("last", "mid", "close") if quote[key] is not None), None)


def model_greeks(ticker: Any) -> dict[str, Any] | None:
    """TWS's model Greeks under the server's flat names, or None unless delta, gamma, theta and vega all arrived.

    iv is TWS's impliedVol, model_price its optPrice and underlying_price its undPrice.
    Read with price(), not clean(): a theta of exactly -1 is a value, not TWS's placeholder.
    """
    g = getattr(ticker, "modelGreeks", None)
    if g is None:
        return None
    values = {name: price(getattr(g, name, None)) for name in GREEKS}
    if any(v is None for v in values.values()):
        return None
    return {"iv": price(g.impliedVol)} | values | {"model_price": price(g.optPrice), "underlying_price": price(g.undPrice)}


MAX_IV = 100.0  # an implied volatility of 10,000% or more is a placeholder, not a value


def quote_iv(ticker: Any, side: str) -> float | None:
    """The implied volatility at the bid or the ask price, as TWS computes it (bidGreeks or askGreeks), else None.

    A fraction, as the model's. None when TWS sent no such computation, or one whose volatility is missing,
    NaN, zero, negative or absurdly large: TWS has no volatility for a bid under intrinsic value. Paper TWS
    (2026-12-31): these arrived with the model Greeks, never without them.
    """
    value = price(getattr(getattr(ticker, f"{side}Greeks", None), "impliedVol", None))
    return value if value is not None and 0.0 < value < MAX_IV else None


def rate_for(expiry: datetime, rate: float) -> float:
    """The risk-free rate for an option expiring at expiry: the one place the computed Greeks get their rate.

    Today it is the constant given (TWS_RATE, 0.04 by default), whatever the expiry. A curve lookup by expiry
    would replace this body and nothing else (issue 33). TWS's own model Greeks use a rate table inside TWS
    that the API does not show, so a computed row and a TWS row need not rest on the same rate.
    """
    del expiry  # unused until rates vary by expiry
    return rate


def computed_greeks(details: ContractDetails, mid: float | None, underlying: float | None, rate: float, at: datetime) -> tuple[dict[str, Any] | None, str]:
    """Greeks solved from the mid, under the same flat names, or None and the reason in words.

    Black-76 on the futures price for a futures option, Black-Scholes with no dividend yield for a stock
    option; both ignore early exercise. underlying is in the strike's unit; mid is as TWS quotes it, so it
    is divided by the option's price magnifier first. Time runs to the option's own last trade time.
    model_price is the price the solved volatility reproduces: the mid, in the strike's unit.
    """
    c = details.contract
    assert c is not None  # nosec B101 — narrows the type for TWS details, which always carry a contract
    if mid is None:
        return None, "TWS sent no model Greeks in time, and there is no bid and ask to compute them from; the market may be closed."
    if underlying is None:
        return None, "TWS sent no model Greeks in time, and no underlying price to compute them from."
    expiry, _exact = contracts.option_expiry(details)
    used = rate_for(expiry, rate)
    inputs = greeks.OptionInputs(right=c.right, underlying=underlying, strike=c.strike, years=greeks.years_to_expiry(expiry, at), rate=used)
    solved = greeks.implied_greeks("black76" if c.secType == "FOP" else "black_scholes", inputs, mid / (details.priceMagnifier or 1))
    if solved.value is None:
        return None, f"TWS sent no model Greeks in time, and none can be computed: {solved.reason}."
    v = solved.value
    found = {"iv": solved.iv, "delta": v.delta, "gamma": v.gamma, "theta": v.theta, "vega": v.vega, "model_price": v.price}
    found |= {"underlying_price": underlying, "rate": used}
    return found, "TWS sent no model Greeks in time; these are computed from the mid."


NO_GREEKS: dict[str, Any] = {"iv": None, "bid_iv": None, "ask_iv": None, "delta": None, "gamma": None, "theta": None, "vega": None, "model_price": None}


def option_quote(  # noqa: PLR0913 - one option, its ticker, and what the fallback needs
    details: ContractDetails, ticker: Any, underlying: float | None, under: Contract | None, rate: float, at: datetime, requested: int = 1
) -> dict[str, Any]:
    """One option as JSON: what it is, its prices, then iv and Greeks from TWS's model, else computed, else null with a reason.

    The row says which contract it is (symbol, expiry, strike, right, trading_class, multiplier, currency,
    exchange, underlying), so rows of different classes, expiries or underlyings can share one answer. mid needs a
    bid and an ask above zero: a one-sided quote is not a price. Prices are as TWS quotes them; strike,
    underlying_price, the Greeks and model_price are in the strike's unit (they differ where price_magnifier
    is not 1). underlying_price is the price the row's Greeks rest on: TWS's own for model Greeks, else the
    one given. under is the underlying's contract, for its name. bid_iv and ask_iv are TWS's own implied
    volatilities at the bid and at the ask, reported only on a row whose Greeks are TWS's, and never waited
    for or computed here. rate is the rate a computed row used, and
    null on any other row: TWS does not say which rate its model used.
    """
    c = details.contract
    assert c is not None  # nosec B101 — narrows the type for TWS details, which always carry a contract
    bid, ask, last, close = (clean(getattr(ticker, name, None)) for name in ("bid", "ask", "last", "close"))
    mid = (bid + ask) / 2 if bid and ask else None
    row: dict[str, Any] = {
        "symbol": c.symbol,
        "expiry": c.lastTradeDateOrContractMonth[:8],
        "strike": contracts.strike_text(round(c.strike, 8)),
        "right": c.right,
        "trading_class": c.tradingClass,
        "multiplier": contracts._as_float(c.multiplier),
        "currency": c.currency,
        "exchange": c.exchange,
        "underlying": ((under.localSymbol or under.symbol) if under else details.underSymbol) or None,
        "price_magnifier": int(details.priceMagnifier or 1),
        "contract_id": c.conId,
        "description": contracts.option_description(details),
        "bid": bid,
        "ask": ask,
        "mid": mid,
        "last": last,
        "close": close,
        "data": data_mode(ticker, requested),
    }
    found, source, note = model_greeks(ticker), "tws", None
    if found is None:
        found, note = computed_greeks(details, mid, underlying, rate, at)
        source = "computed"
    if found is None:
        return row | NO_GREEKS | {"greeks_source": None, "underlying_price": underlying, "rate": None, "note": note}
    sides = {"bid_iv": quote_iv(ticker, "bid"), "ask_iv": quote_iv(ticker, "ask")} if source == "tws" else {}
    tail = {"greeks_source": source, "underlying_price": found["underlying_price"] if found["underlying_price"] is not None else underlying}
    tail |= {"rate": found.get("rate")} | ({"note": note} if note else {})
    return row | NO_GREEKS | {key: found[key] for key in NO_GREEKS if key in found} | sides | tail


def _quotes_note(found: list[ContractDetails], rows: list[dict[str, Any]], rate: float, wait: float) -> str | None:
    """What the caller should know about the whole answer, one sentence per thing."""
    notes = []
    if all(row[key] is None for row in rows for key in ("bid", "ask", "last", "close")):
        notes.append("TWS sent no prices. The market may be closed, or the account may lack market data for these contracts.")
    missing = sum(row["greeks_source"] != "tws" for row in rows)
    if missing:
        notes.append(f"TWS sent no model Greeks for {missing} of {len(rows)} contracts within {round(wait, 2):g} seconds; each of those rows has a note.")
    computed = [d for d, row in zip(found, rows, strict=True) if row["greeks_source"] == "computed"]
    if computed:
        kinds = {d.contract.secType for d in computed if d.contract}
        models = [text for kind, text in (("FOP", "Black-76 on the futures price"), ("OPT", "Black-Scholes with no dividends")) if kind in kinds]
        notes.append(
            f"Computed rows use {' and '.join(models)} at the fixed TWS_RATE rate ({rate:.2%}; each row's rate says so), with iv solved from the mid. "
            "The model ignores early exercise, so they are approximate for American options."
        )
        if not all(contracts.option_expiry(d)[1] for d in computed):
            notes.append("TWS sent no expiry time, so time to expiry is counted to 16:00 New York: an assumption.")
    magnified = sorted({row["symbol"] for row in rows if row["price_magnifier"] != 1})
    if magnified:
        notes.append(
            f"TWS quotes {', '.join(magnified)} prices at price_magnifier times the strike's unit: bid, ask, mid, last and close are as TWS "
            "quotes them, and strike, underlying_price, the Greeks and model_price are in the strike's unit."
        )
    return " ".join(notes) or None


async def quote_options(  # noqa: PLR0913 - the session, the contracts, and three settings
    ib: Any, options: list[ContractDetails], underlyings: dict[int, Contract], requested: int = 1, wait: float = 4.0, rate: float = 0.04
) -> list[dict[str, Any]]:
    """One quote row per option, in the order given: the core of get_option_quotes, for any caller with resolved contracts.

    options are option contract details (contracts.resolve_options or contracts.resolve_option_ids), of any
    mix of underlyings, expiries and classes; underlyings maps an option's underConId to its underlying's
    contract, where known. One streaming line per underlying and per option stays open until every option
    has model Greeks or wait seconds pass, and every line is cancelled before this returns or raises. The
    underlyings' lines are asked for first and waited on too, inside the same wait, when a row needs one.

    A row TWS sent no model Greeks for is computed from its mid and its underlying's price (last, else mid,
    else close; if that line was silent, the price in the model Greeks of another option on the same
    underlying), and says so; with no usable mid its Greeks are null and its note says why.
    """
    wanted = [d.contract for d in options if d.contract]
    unders = list({key: underlyings[key] for d in options if (key := d.underConId) in underlyings}.items())
    with streaming(ib, [c for _, c in unders] + wanted) as tickers:
        line_of = {key: t for (key, _), t in zip(unders, tickers, strict=False)}
        tickers = tickers[len(unders) :]
        await wait_for_greeks(tickers, wait, [line_of.get(d.underConId) for d in options])
        prices = _underlying_prices(options, tickers, line_of)
        at = now()
        rows = zip(options, tickers, prices, strict=True)
        return [option_quote(d, t, under, underlyings.get(d.underConId), rate, at, requested) for d, t, under in rows]


def _underlying_prices(options: list[ContractDetails], tickers: list[Any], line_of: dict[int, Any]) -> list[float | None]:
    """Each option's underlying price in the strike's unit: from the underlying's own line, else TWS's own price
    in the model Greeks of any option on the same underlying."""
    own: dict[int, float | None] = {key: _first_price(ticker_to_dict(line)) for key, line in line_of.items()}
    seen: dict[int, float] = {}
    for d, t in zip(options, tickers, strict=True):
        g = model_greeks(t)
        if d.underConId and g and g["underlying_price"] is not None:
            seen.setdefault(d.underConId, g["underlying_price"])
    prices: list[float | None] = []
    for d in options:
        line_price = own.get(d.underConId)
        prices.append(line_price / (d.priceMagnifier or 1) if line_price is not None else seen.get(d.underConId))
    return prices


def _which_form(  # noqa: PLR0913 - the tool's seven inputs
    symbol: str | None, expiry: str | None, strikes: Any, right: str | None, month: str | None, trading_class: str | None, contract_ids: Any
) -> bool:
    """True when the options are named by contract id, False when by symbol, expiry and strikes; anything else is refused."""
    by_symbol = [
        name for name, value in (("symbol", symbol), ("expiry", expiry), ("strikes", strikes), ("month", month), ("trading_class", trading_class)) if value
    ]
    if contract_ids and (by_symbol or (right or "both").strip().lower() != "both"):
        raise contracts.ContractError(
            "Give either contract_ids, or symbol with expiry and strikes, not both: a contract id already fixes the symbol, expiry, strike, right and class."
        )
    if contract_ids:
        return True
    missing = [name for name, value in (("symbol", symbol), ("expiry", expiry), ("strikes", strikes)) if not value]
    if missing:
        raise contracts.ContractError(
            f"Give contract_ids, or symbol, expiry and strikes together ({', '.join(missing)} missing). Both come from get_option_chain."
        )
    return False


async def option_quotes(  # noqa: PLR0913 - the session, the tool's seven inputs, and four settings
    ib: Any,
    symbol: str | None = None,
    expiry: str | None = None,
    strikes: Any = None,
    right: str | None = "both",
    month: str | None = None,
    trading_class: str | None = None,
    contract_ids: Any = None,
    requested: int = 1,
    wait: float = 4.0,
    rate: float = 0.04,
    budget: float | None = None,
) -> dict[str, Any]:
    """Prices, iv and Greeks for chosen options: strikes of one expiry of a symbol, or contract ids.

    The contracts are checked against TWS first (contracts.resolve_options, or contracts.resolve_option_ids),
    then quoted by quote_options. Giving both forms, or neither, is refused before any request.

    budget is the caller's timeout in seconds: the contract requests stop in time to leave room for the
    wait, and the wait never runs past it. With no budget nothing is cut short.
    """
    by_id = _which_form(symbol, expiry, strikes, right, month, trading_class, contract_ids)
    loop = asyncio.get_running_loop()
    deadline = None if budget is None else loop.time() + budget - min(budget * contracts.BUDGET_SPARE, 1.0)

    def left() -> float:
        return float("inf") if deadline is None else max(deadline - loop.time(), 0.0)

    seconds = None if deadline is None else left() - min(wait, left() / 2)
    if by_id:
        opts = await contracts.resolve_option_ids(ib, contract_ids, seconds)
    else:
        opts = await contracts.resolve_options(ib, symbol or "", expiry or "", strikes, right, month, trading_class, seconds)
    wait = min(wait, left())
    rows = await quote_options(ib, opts.found, opts.underlyings, requested, wait, rate)
    result: dict[str, Any] = {"count": len(rows), "quotes": rows, "skipped": opts.skipped}
    note = _quotes_note(opts.found, rows, rate, wait)
    if note:
        result["note"] = note
    return result
