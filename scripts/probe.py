"""Probe paper TWS: a preflight check, or one ngv-tws-mcp tool called through the MCP client.

Paper ports only (7497, 4002). Output can hold real account ids and conIds:
anonymize it before it goes into a file in this repository.

    uv run python scripts/probe.py preflight
    uv run python scripts/probe.py tool search_contracts '{"symbol": "MES"}'
    uv run python scripts/probe.py raw balances
    uv run python scripts/probe.py raw history [SYMBOL[:SEC_TYPE] ...]
    uv run python scripts/probe.py raw history_edges
    uv run python scripts/probe.py raw history_ibkr [SYMBOL[:SEC_TYPE] ...]
    uv run python scripts/probe.py raw options [SYMBOL ...]
    uv run python scripts/probe.py raw chain [SYMBOL ...]
    uv run python scripts/probe.py raw ids [SYMBOL ...]
    uv run python scripts/probe.py raw positions [WATCH_SECONDS]

`raw` shows what TWS itself returns before a tool is written. It prints no conIds
and replaces account ids, so its output can be pasted to whoever is writing the tool.
"""

import asyncio
import json
import logging
import math
import os
import re
import socket
import sys
import time
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from typing import Any

PAPER_PORTS = {7497, 4002}
PORT = int(os.environ.get("TWS_PORT", "7497"))
if PORT not in PAPER_PORTS:
    sys.exit(f"refusing port {PORT}: paper only ({sorted(PAPER_PORTS)})")
os.environ["TWS_PORT"] = str(PORT)
os.environ.setdefault("TWS_CLIENT_ID", "71")

# The port guard and env come first, hence E402. Kept short: isort wraps a long import line and black unwraps it.
from ib_async import Contract, FuturesOption, Option, Stock  # noqa: E402
from ib_async import __version__ as ib_async_version  # noqa: E402
from mcp import Client  # noqa: E402

from ngv_tws_mcp import contracts, marketdata, server  # noqa: E402
from ngv_tws_mcp.account import _stream_account, pick_account  # noqa: E402

ACCOUNT_WAIT = 8.0
READ_ONLY_ERROR = 321
RAW_WAIT = 20.0
REPEAT_WAIT = 5.0
STREAM_WAIT = 10.0
RAW_SYMBOLS = ("MES", "CL", "AAPL")
# (duration, bar size, what to show, regular hours only)
HISTORY_ASKS = (
    ("1 M", "1 day", "TRADES", False),
    ("1 M", "1 day", "TRADES", True),
    ("1 M", "1 day", "MIDPOINT", False),
    ("5 D", "1 hour", "TRADES", False),
    ("1 M", "1 day", "OPTION_IMPLIED_VOLATILITY", False),
)
GREEK_FIELDS = ("impliedVol", "delta", "gamma", "vega", "theta", "optPrice", "undPrice")
# Paper ids carry D and one or two more letters; a three-letter prefix was seen on paper TWS 2026-12-19.
ACCOUNT_ID = re.compile(r"\b(?:D[A-Z]{1,2}|U|F|I)\d{6,9}\b")


def show(line: str = "") -> None:
    """Print with account ids replaced by the placeholder the data scan accepts."""
    print(ACCOUNT_ID.sub("U1234567", line))


def report(name: str, ok: bool | None, detail: str) -> None:
    mark = {True: "ok  ", False: "FAIL", None: "info"}[ok]
    show(f"{mark}  {name}: {detail}")


async def timed(awaitable: Any, wait: float) -> tuple[Any, float, bool]:
    """Await with a timeout. Returns (result, seconds, timed_out)."""
    start = time.perf_counter()
    try:
        result = await asyncio.wait_for(awaitable, wait)
    except TimeoutError:
        return None, time.perf_counter() - start, True
    return result, time.perf_counter() - start, False


async def preflight() -> int:
    """Check what every pass depends on. Exit code 1 if a hard requirement fails."""
    logging.disable(logging.INFO)
    host = server.conn.settings.host
    try:
        socket.create_connection((host, PORT), timeout=2).close()
    except OSError as exc:
        report("port", False, f"{host}:{PORT} is closed ({exc}). Enable the API socket in TWS.")
        return 1
    report("port", True, f"{host}:{PORT} is open")

    ib = await server.conn.get()
    errors: list[tuple[int, str]] = []
    ib.errorEvent += lambda _req, code, msg, _contract: errors.append((code, msg))

    accounts = list(ib.managedAccounts())
    paper = bool(accounts) and all(a.startswith("D") for a in accounts)
    report("paper account", paper, f"{len(accounts)} account(s), {'all' if paper else 'NOT all'} with the paper prefix D")
    if not paper:
        return 1

    _, secs, late = await timed(ib.reqCurrentTimeAsync(), 4)
    report("server time", not late, f"{secs:.2f}s")

    details, secs, late = await timed(ib.reqContractDetailsAsync(Stock("AAPL", "SMART", "USD")), 6)
    report("contract details", bool(details), f"{len(details or [])} row(s) in {secs:.2f}s")

    # Account data first: after error 321 the open-orders read never completes.
    rows, secs, late = await timed(ib.accountSummaryAsync(), ACCOUNT_WAIT)
    report("account summary", None, f"no reply in {secs:.1f}s" if late else f"{len(rows or [])} row(s) in {secs:.2f}s")
    rows, secs, late = await timed(ib.reqPositionsAsync(), ACCOUNT_WAIT)
    report("positions", None, f"no reply in {secs:.1f}s" if late else f"{len(rows or [])} position(s) in {secs:.2f}s")

    # A read of this client's open orders is refused with error 321 when "Read-Only API"
    # is ticked in TWS. It reads; it sends no order.
    errors.clear()
    await timed(ib.reqOpenOrdersAsync(), 3)
    locked = any(code == READ_ONLY_ERROR for code, _ in errors)
    report("TWS Read-Only API", locked, "ticked (error 321 on an open-orders read)" if locked else "NOT ticked: no error 321")
    return 0


def flush_errors(errors: list[tuple[int, str]]) -> None:
    """Print and clear the TWS error and warning codes collected since the last step."""
    for code, msg in errors:
        show(f"    tws {code}: {msg}")
    errors.clear()


async def raw_balances(ib: Any, errors: list[tuple[int, str]], _symbols: list[str]) -> None:
    """Which rows could feed get_account_balances: ledger rows by currency, and the account-updates values."""
    rows, secs, late = await timed(ib.accountSummaryAsync(), RAW_WAIT)
    rows = rows or []
    ledger = [r for r in rows if r.tag.startswith("$LEDGER-")]
    show(f"account summary: {'no reply' if late else len(rows)} row(s) in {secs:.2f}s, {len(ledger)} ledger")
    for currency in sorted({r.currency for r in ledger}):
        show(f"  ledger {currency} (account {sorted({r.account for r in ledger if r.currency == currency})}):")
        for r in ledger:
            if r.currency == currency:
                show(f"    {r.tag.removeprefix('$LEDGER-')} = {r.value}")
    show("  summary tags: " + ", ".join(f"{r.tag}[{r.currency}]" for r in rows if r not in ledger))
    flush_errors(errors)

    account = ib.managedAccounts()[0]
    _, secs, late = await timed(ib.reqAccountUpdatesAsync(account), RAW_WAIT)
    values = ib.accountValues(account)
    show(f"account updates: {'no reply' if late else 'answered'} in {secs:.2f}s, {len(values)} value(s)")
    for v in values:
        if any(word in v.tag for word in ("Cash", "Accrued", "Settled", "Currency", "ExchangeRate")):
            show(f"    {v.tag}[{v.currency}] = {v.value}")
    flush_errors(errors)
    show(f"  ledger rows carry account {sorted({v.account for v in values if v.tag.startswith('$LEDGER-')})}")
    _, secs, late = await timed(ib.reqAccountUpdatesAsync(account), REPEAT_WAIT)
    show(f"  repeat request for the same account: {'no reply' if late else 'answered'} in {secs:.2f}s")
    flush_errors(errors)


async def raw_history(ib: Any, errors: list[tuple[int, str]], symbols: list[str]) -> None:
    """Bars for each symbol and each request in HISTORY_ASKS: count, timing, first and last bar.

    A symbol may carry a security type, as in SPX:IND.
    """
    for token in symbols:
        symbol, _, sec_type = token.partition(":")
        details = await contracts.resolve_underlying(ib, symbol, sec_type or None)
        c = details.contract
        show(f"{c.localSymbol or c.symbol} ({c.secType} {c.exchange})")
        for duration, size, what, rth in HISTORY_ASKS:
            bars, secs, late = await timed(ib.reqHistoricalDataAsync(c, "", duration, size, what, rth), RAW_WAIT)
            show(f"  {duration} / {size} / {what} / rth={rth}: {'no reply' if late else len(bars or [])} bar(s) in {secs:.2f}s")
            for bar in (bars or [])[:1] + (bars or [])[1:][-1:]:
                show(f"    {bar.date!s} o={bar.open} h={bar.high} l={bar.low} c={bar.close} v={bar.volume} n={bar.barCount}")
            flush_errors(errors)


# (what it tests, symbol, duration, bar size, what to show, regular hours only)
HISTORY_EDGES = (
    ("bar size TWS does not list", "AAPL", "1 M", "7 mins", "TRADES", False),
    ("duration TWS cannot parse", "AAPL", "1 fortnight", "1 day", "TRADES", False),
    ("duration with no unit", "AAPL", "30", "1 day", "TRADES", False),
    ("what to show TWS does not list", "AAPL", "1 M", "1 day", "FOO", False),
    ("30 D of daily bars (calendar or trading days?)", "AAPL", "30 D", "1 day", "TRADES", False),
    ("1 Y of 1 min bars (too many bars)", "AAPL", "1 Y", "1 min", "TRADES", False),
    ("30 sec bars, 1 D", "AAPL", "1 D", "30 secs", "TRADES", False),
    ("5 Y of daily bars (over 1000?)", "AAPL", "5 Y", "1 day", "TRADES", False),
    ("1 Y of weekly bars", "AAPL", "1 Y", "1 week", "TRADES", False),
    ("1 Y of monthly bars", "AAPL", "1 Y", "1 month", "TRADES", False),
    ("BID", "AAPL", "1 W", "1 day", "BID", False),
    ("ASK", "AAPL", "1 W", "1 day", "ASK", False),
    ("BID_ASK", "AAPL", "1 W", "1 day", "BID_ASK", False),
    ("ADJUSTED_LAST", "AAPL", "1 W", "1 day", "ADJUSTED_LAST", False),
    ("HISTORICAL_VOLATILITY", "AAPL", "1 W", "1 day", "HISTORICAL_VOLATILITY", False),
    ("5 D hourly, regular hours only (future)", "MES", "5 D", "1 hour", "TRADES", True),
    ("5 D hourly, regular hours only (stock)", "AAPL", "5 D", "1 hour", "TRADES", True),
    ("5 D hourly TRADES, index", "SPX:IND", "5 D", "1 hour", "TRADES", False),
    ("the same request twice, back to back (1/2)", "MES", "1 M", "1 day", "TRADES", False),
    ("the same request twice, back to back (2/2)", "MES", "1 M", "1 day", "TRADES", False),
)


async def raw_history_edges(ib: Any, errors: list[tuple[int, str]], _symbols: list[str]) -> None:
    """Refused requests, limits, other `what` values and a repeat request, one line each."""
    cache: dict[str, Contract] = {}
    for label, token, duration, size, what, rth in HISTORY_EDGES:
        if token not in cache:
            symbol, _, sec_type = token.partition(":")
            cache[token] = (await contracts.resolve_underlying(ib, symbol, sec_type or None)).contract  # type: ignore[assignment]
        c = cache[token]
        try:
            bars, secs, late = await timed(ib.reqHistoricalDataAsync(c, "", duration, size, what, rth), RAW_WAIT)
        except ValueError as exc:  # ib_async refuses a malformed duration before sending anything
            show(f"{label}: {duration} / {size}: ib_async raised ValueError: {exc}")
            continue
        show(f"{label}: {c.localSymbol or c.symbol} {duration} / {size} / {what} / rth={rth}: {'no reply' if late else len(bars or [])} bar(s) in {secs:.2f}s")
        for bar in (bars or [])[:1] + (bars or [])[1:][-1:]:
            show(
                f"    {type(bar.date).__name__} {bar.date!s} o={bar.open} h={bar.high} l={bar.low} c={bar.close} v={bar.volume} n={bar.barCount} avg={bar.average}"
            )
        flush_errors(errors)
    listed = await ib.reqContractDetailsAsync(Contract(secType="FUT", symbol="MES", exchange="CME", includeExpired=True))
    today = date.today().strftime("%Y%m%d")
    expired = [d.contract for d in listed if d.contract and d.contract.lastTradeDateOrContractMonth[:8] < today]
    old = max(expired, key=lambda c: c.lastTradeDateOrContractMonth, default=None)  # the most recently expired month
    if old is not None:
        bars, secs, late = await timed(ib.reqHistoricalDataAsync(old, "", "1 W", "1 day", "TRADES", False), RAW_WAIT)
        show(f"latest expired {old.localSymbol} 1 W / 1 day: {'no reply' if late else len(bars or [])} bar(s) in {secs:.2f}s")
        flush_errors(errors)
    else:
        show("latest expired MES month: TWS listed none")


# The hosted IBKR connector's step and period values, as the TWS strings they become.
IBKR_STEPS = (
    ("THIRTY_SECS", "30 secs"),
    ("ONE_MIN", "1 min"),
    ("TWO_MINS", "2 mins"),
    ("FIVE_MINS", "5 mins"),
    ("TEN_MINS", "10 mins"),
    ("FIFTEEN_MINS", "15 mins"),
    ("THIRTY_MINS", "30 mins"),
    ("ONE_HOUR", "1 hour"),
    ("TWO_HOURS", "2 hours"),
    ("FOUR_HOURS", "4 hours"),
    ("ONE_DAY", "1 day"),
    ("ONE_WEEK", "1 week"),
    ("ONE_MONTH", "1 month"),
)
IBKR_PERIODS = (
    ("ONE_DAY", "1 D"),
    ("TWO_DAYS", "2 D"),
    ("THREE_DAYS", "3 D"),
    ("ONE_WEEK", "1 W"),
    ("TWO_WEEKS", "2 W"),
    ("ONE_MONTH", "1 M"),
    ("THREE_MONTHS", "3 M"),
    ("SIX_MONTHS", "6 M"),
    ("ONE_YEAR", "1 Y"),
    ("TWO_YEARS", "2 Y"),
    ("FIVE_YEARS", "5 Y"),
)
# (what it tests, duration, bar size, regular hours only): how a bar count could become a duration
STEP_COUNT_ASKS = (
    ("1800 S of 1 min on a Saturday", "1800 S", "1 min", False),
    ("86400 S of 1 hour", "86400 S", "1 hour", False),
    ("10 D of 1 day, all hours", "10 D", "1 day", False),
    ("10 D of 1 day, regular hours", "10 D", "1 day", True),
    ("3 D of 1 hour, regular hours", "3 D", "1 hour", True),
    ("10 W of 1 week", "10 W", "1 week", False),
    ("10 M of 1 month", "10 M", "1 month", False),
    ("400 D of 1 day (over 365 D)", "400 D", "1 day", False),
    ("4 Y of 1 day", "4 Y", "1 day", False),
    ("1 M of 1 day OPTION_IMPLIED_VOLATILITY, regular hours", "1 M", "1 day", True),
)


async def raw_history_ibkr(ib: Any, errors: list[tuple[int, str]], symbols: list[str]) -> None:
    """Every IBKR step and period as a TWS string, and the duration a bar count would need."""
    for token in symbols:
        symbol, _, sec_type = token.partition(":")
        c = (await contracts.resolve_underlying(ib, symbol, sec_type or None)).contract
        name = c.localSymbol or c.symbol
        for step, size in IBKR_STEPS:
            duration = {"1 day": "1 M", "1 week": "1 Y", "1 month": "1 Y"}.get(size, "1 D")
            bars, secs, late = await timed(ib.reqHistoricalDataAsync(c, "", duration, size, "TRADES", False), RAW_WAIT)
            first, last = (bars[0].date, bars[-1].date) if bars else (None, None)
            show(f"{name} step {step} = {size} over {duration}: {'no reply' if late else len(bars or [])} bar(s) in {secs:.2f}s, {first} .. {last}")
            flush_errors(errors)
        for period, duration in IBKR_PERIODS:
            bars, secs, late = await timed(ib.reqHistoricalDataAsync(c, "", duration, "1 day", "TRADES", False), RAW_WAIT)
            show(
                f"{name} period {period} = {duration} of 1 day: {'no reply' if late else len(bars or [])} bar(s) in {secs:.2f}s, from {bars[0].date if bars else None}"
            )
            flush_errors(errors)
        for label, duration, size, rth in STEP_COUNT_ASKS:
            what = "OPTION_IMPLIED_VOLATILITY" if "VOLATILITY" in label else "TRADES"
            bars, secs, late = await timed(ib.reqHistoricalDataAsync(c, "", duration, size, what, rth), RAW_WAIT)
            first, last = (bars[0].date, bars[-1].date) if bars else (None, None)
            show(f"{name} {label}: {'no reply' if late else len(bars or [])} bar(s) in {secs:.2f}s, {first} .. {last}")
            flush_errors(errors)


def greeks_text(ticker: Any) -> str:
    g = ticker.modelGreeks
    if g is None:
        return "modelGreeks none"
    return "modelGreeks " + " ".join(f"{name}={getattr(g, name)}" for name in GREEK_FIELDS)


def quote_text(ticker: Any) -> str:
    others = [name for name in ("bidGreeks", "askGreeks", "lastGreeks") if getattr(ticker, name) is not None]
    return f"bid={ticker.bid} ask={ticker.ask} last={ticker.last} close={ticker.close} type={ticker.marketDataType} {greeks_text(ticker)} also={others}"


def chain_text(chain: Any) -> str:
    exp, strikes = sorted(chain.expirations), sorted(chain.strikes)
    return (
        f"{chain.exchange} class={chain.tradingClass} mult={chain.multiplier} "
        f"{len(exp)} expirations {exp[:6]}{' ...' if len(exp) > 6 else ''} {len(strikes)} strikes {strikes[0]}..{strikes[-1]}"
    )


def pick_expiry(chains: list[Any], today: date) -> tuple[Any, str] | None:
    """The chain and expiry to quote: the first expiry a week or more out, else the nearest unexpired one."""
    pairs = sorted((e, c.tradingClass, c) for c in chains for e in c.expirations if e >= today.strftime("%Y%m%d"))
    if not pairs:
        return None
    week_out = (today + timedelta(days=7)).strftime("%Y%m%d")
    expiry, _, chain = next((p for p in pairs if p[0] >= week_out), pairs[0])
    return chain, expiry


async def raw_option_quotes(ib: Any, errors: list[tuple[int, str]], under: Contract, chain: Any, expiry: str, price: float | None) -> None:
    """Qualify three strikes of calls and puts, then compare a snapshot with a short stream."""
    strikes = sorted(chain.strikes)
    centre = min(range(len(strikes)), key=lambda i: abs(strikes[i] - price)) if price is not None else len(strikes) // 2
    chosen = strikes[max(centre - 1, 0) : centre + 2]
    show(
        f"  quoting {chain.tradingClass} {expiry} strikes {chosen} around {'underlying ' + str(price) if price is not None else 'the middle strike (no underlying price)'}"
    )
    fop = under.secType == "FUT"
    kind = FuturesOption if fop else Option
    wanted = [
        kind(under.symbol, expiry, k, right, chain.exchange, multiplier=chain.multiplier, currency=under.currency, tradingClass=chain.tradingClass)
        for k in chosen
        for right in ("C", "P")
    ]

    whole = kind(under.symbol, expiry, exchange=chain.exchange, currency=under.currency, tradingClass=chain.tradingClass)
    listed, secs, late = await timed(ib.reqContractDetailsAsync(whole), RAW_WAIT)
    show(f"  every contract of that expiry: {'no reply' if late else len(listed or [])} in {secs:.2f}s (chain strike list x 2 = {len(strikes) * 2})")
    flush_errors(errors)

    answers, secs, late = await timed(ib.qualifyContractsAsync(*wanted), RAW_WAIT)
    good = [c for c in answers or [] if isinstance(c, Contract) and c.conId]
    show(f"  qualify: {len(good)} of {len(wanted)} in {secs:.2f}s: {[c.localSymbol for c in good]}")
    flush_errors(errors)
    if not good:
        return

    rows, secs, late = await timed(ib.reqContractDetailsAsync(good[0]), RAW_WAIT)
    for d in rows or []:
        show(
            f"  details {d.contract.localSymbol}: lastTradeDate={d.contract.lastTradeDateOrContractMonth} lastTradeTime={d.lastTradeTime!r} "
            f"timeZone={d.timeZoneId!r} realExpiration={d.realExpirationDate!r} mult={d.contract.multiplier} minTick={d.minTick} "
            f"under={d.underSymbol} {d.underSecType} underIsChosenContract={d.underConId == under.conId}"
        )
    flush_errors(errors)

    tickers, secs, late = await timed(ib.reqTickersAsync(*good), RAW_WAIT)
    show(f"  snapshot: {'no reply' if late else 'answered'} in {secs:.2f}s")
    for t in tickers or []:
        show(f"    {t.contract.localSymbol}: {quote_text(t)}")
    flush_errors(errors)

    await raw_stream(ib, errors, good)


async def raw_stream(ib: Any, errors: list[tuple[int, str]], good: list[Contract]) -> None:
    """Stream the qualified options until model Greeks arrive or STREAM_WAIT passes, then cancel every line."""
    streams = [ib.reqMktData(c, "", False, False) for c in good]
    arrived: dict[int, float] = {}
    start = time.perf_counter()
    try:
        while len(arrived) < len(streams) and time.perf_counter() - start < STREAM_WAIT:
            await asyncio.sleep(0.25)
            for i, t in enumerate(streams):
                if i not in arrived and t.modelGreeks is not None:
                    arrived[i] = time.perf_counter() - start
    finally:
        for c in good:
            ib.cancelMktData(c)
    show(f"  stream: modelGreeks on {len(arrived)} of {len(streams)} within {STREAM_WAIT:g}s")
    for i, t in enumerate(streams):
        show(f"    {t.contract.localSymbol}: greeks after {f'{arrived[i]:.2f}s' if i in arrived else 'never'}; {quote_text(t)}")
    flush_errors(errors)

    # Generic tick 101 is option open interest. Asked on its own stream so a refusal cannot hide the Greeks answer above.
    t = ib.reqMktData(good[0], "101", False, False)
    try:
        await asyncio.sleep(5)
    finally:
        ib.cancelMktData(good[0])
    show(f"  open interest (tick 101) {good[0].localSymbol}: call={t.callOpenInterest} put={t.putOpenInterest}")
    flush_errors(errors)


async def underlying_price(ib: Any, under: Contract) -> tuple[float | None, str]:
    """Last, else mid, else close, with which one and how long it took.

    Bounded: on paper TWS 2026-12-19 (a Saturday) an MES snapshot never answered.
    """
    ticker, secs, late = await timed(marketdata.get_ticker(ib, under), RAW_WAIT)
    if late or ticker is None:
        return None, f"no reply in {secs:.1f}s"
    quote = marketdata.ticker_to_dict(ticker)
    present = [key for key in ("last", "mid", "close") if quote[key] is not None]
    price = quote[present[0]] if present else None
    return price, f"{quote['data']}, present {present} in {secs:.2f}s"


async def chain_underlyings(ib: Any, root: str, fut: bool) -> list[Contract]:
    """Up to three futures months (the class equal to the root preferred), or the stock itself."""
    if not fut:
        return [(await contracts.resolve_underlying(ib, root)).contract]
    months = await contracts.futures_details(ib, root)
    return [d.contract for d in ([d for d in months if d.contract.tradingClass == root] or months)[:3]]


def show_chains(chains: list[Any], under: Contract, today: str) -> None:
    for c in sorted(chains, key=lambda c: (min(c.expirations or [""]), c.tradingClass)):
        exp = sorted(c.expirations)
        past = [e for e in exp if e < today]
        show(
            f"  {c.exchange} class={c.tradingClass} mult={c.multiplier!r} underlying is this future={c.underlyingConId == under.conId} "
            f"{len(exp)} exp {exp[:8]}{' ...' if len(exp) > 8 else ''} past={len(past)} today={today in exp} {len(c.strikes)} strikes"
        )


async def raw_chain(ib: Any, errors: list[tuple[int, str]], symbols: list[str]) -> None:
    """Issue 15: chain layout per future, timing, and which listed (expiry, strike) pairs are real."""
    today = date.today().strftime("%Y%m%d")
    for symbol in symbols:
        root = contracts.normalize_symbol(symbol)
        fut = contracts.detect_sec_type(root) == "FUT"
        unders = await chain_underlyings(ib, root, fut)
        front_chains: list[Any] = []
        for n, under in enumerate(unders):
            name = under.localSymbol or under.symbol
            for attempt in ("first", "repeat"):
                chains, secs, late = await timed(ib.reqSecDefOptParamsAsync(under.symbol, under.exchange if fut else "", under.secType, under.conId), RAW_WAIT)
                chains = chains or []
                show(f"{name} chains ({attempt}): {'no reply' if late else len(chains)} in {secs:.2f}s, exchanges {sorted({c.exchange for c in chains})}")
                chains = [c for c in chains if fut or c.exchange == "SMART"]
            show_chains(chains, under, today)
            flush_errors(errors)
            front_chains = chains if n == 0 else front_chains
        if unders:
            await raw_real_strikes(ib, errors, unders[0], front_chains, fut)
        show()


async def raw_real_strikes(ib: Any, errors: list[tuple[int, str]], under: Contract, chains: list[Any], fut: bool) -> None:
    """For the six nearest (class, expiry) pairs: one contract-details request each, real strikes against listed."""
    kind = FuturesOption if fut else Option
    pairs = sorted((e, c.tradingClass, c) for c in chains for e in c.expirations if e >= date.today().strftime("%Y%m%d"))[:6]
    for expiry, tc, chain in pairs:
        whole = kind(under.symbol, expiry, exchange=chain.exchange, currency=under.currency, tradingClass=tc)
        for attempt in ("first", "repeat"):
            rows, secs, late = await timed(ib.reqContractDetailsAsync(whole), RAW_WAIT)
            rows = rows or []
            kinds = sorted({d.contract.secType for d in rows if d.contract})
            opts = [d for d in rows if d.contract and d.contract.secType == whole.secType]
            strikes = {d.contract.strike for d in opts}
            listed = set(chain.strikes)
            mults = sorted({d.contract.multiplier for d in opts})
            unders = {d.underConId for d in opts}
            show(
                f"  {tc} {expiry} ({attempt}): {'no reply' if late else len(rows)} rows in {secs:.2f}s secTypes={kinds} "
                f"real strikes {len(strikes)} of {len(listed)} listed, not listed {len(strikes - listed)}, mult {mults}, "
                f"underlyings {len(unders)} (chosen future among them={under.conId in unders})"
            )
        if opts:
            d = opts[0]
            show(
                f"    first: {d.contract.localSymbol} lastTrade={d.contract.lastTradeDateOrContractMonth} lastTradeTime={d.lastTradeTime!r} "
                f"timeZone={d.timeZoneId!r} realExpiration={d.realExpirationDate!r} contractMonth={d.contractMonth!r} exch={d.contract.exchange} cur={d.contract.currency}"
            )
        flush_errors(errors)
    if pairs:
        month = pairs[0][0][:6]
        found, secs, late = await timed(ib.reqOptionStrikesAsync(under, month), RAW_WAIT)
        show(f"  reqOptionStrikes({month}): {'no reply' if late else len(found or [])} listing(s) in {secs:.2f}s")
        for s in found or []:
            show(f"    {s.expiration} {s.tradingClass} mult={s.multiplier} {len(s.strikes)} strikes on chosen={s.underlyingConId == under.conId}")
        flush_errors(errors)


async def raw_options(ib: Any, errors: list[tuple[int, str]], symbols: list[str]) -> None:
    """Option chains per trading class for each symbol (two months of a future), then quotes for one expiry."""
    today = date.today()
    for symbol in symbols:
        root = contracts.normalize_symbol(symbol)
        if contracts.detect_sec_type(root) == "FUT":
            months = await contracts.futures_details(ib, root)
            unders = [d.contract for d in ([d for d in months if d.contract.tradingClass == root] or months)[:2]]
        else:
            unders = [(await contracts.resolve_underlying(ib, root)).contract]
        for n, under in enumerate(unders):
            name = under.localSymbol or under.symbol
            price, data = await underlying_price(ib, under)
            show(f"{name} ({under.secType} {under.exchange}, last trade {under.lastTradeDateOrContractMonth or 'n/a'}): underlying price {price} ({data})")
            exchange = under.exchange if under.secType == "FUT" else ""
            chains, secs, late = await timed(ib.reqSecDefOptParamsAsync(under.symbol, exchange, under.secType, under.conId), RAW_WAIT)
            chains = sorted(chains or [], key=lambda c: (c.exchange, c.tradingClass))
            show(f"  chains: {'no reply' if late else len(chains)} in {secs:.2f}s on exchanges {sorted({c.exchange for c in chains})}")
            if under.secType != "FUT":
                chains = [c for c in chains if c.exchange == "SMART"]
            for chain in chains:
                show(f"    {chain_text(chain)}")
            flush_errors(errors)
            picked = pick_expiry(chains, today)
            if n == 0 and picked:
                await raw_option_quotes(ib, errors, under, picked[0], picked[1], price)
        show()


async def details_timed(ib: Any, wanted: list[Contract], together: bool) -> tuple[list[int], float]:
    """Contract-details rows per request and the total seconds, sent together or one at a time."""
    start = time.perf_counter()
    if together:
        answers = await asyncio.wait_for(asyncio.gather(*(ib.reqContractDetailsAsync(c) for c in wanted)), RAW_WAIT * 2)
    else:
        answers = [await asyncio.wait_for(ib.reqContractDetailsAsync(c), RAW_WAIT) for c in wanted]
    return [len(a) for a in answers], time.perf_counter() - start


async def raw_ids(ib: Any, errors: list[tuple[int, str]], symbols: list[str]) -> None:
    """Contract ids and descriptions for get_option_chain: what option contract details cost, whole expiry against strike window."""
    today = date.today().strftime("%Y%m%d")
    for symbol in symbols:
        root = contracts.normalize_symbol(symbol)
        fut = contracts.detect_sec_type(root) == "FUT"
        kind = FuturesOption if fut else Option
        unders = await chain_underlyings(ib, root, fut)
        chains = [c for u in unders for c in await contracts._option_chains_on(ib, u)]
        pairs = sorted((e, c.tradingClass, c) for c in chains for e in c.expirations if e >= today)[:8]
        show(f"{root} ({'FOP' if fut else 'OPT'}): {len(pairs)} nearest listings {[f'{tc} {e}' for e, tc, _ in pairs]}")

        def whole(e: str, tc: str, ch: Any) -> Contract:
            return kind(root, e, exchange=ch.exchange, currency="USD", tradingClass=tc)  # noqa: B023 — only called within this iteration

        def window(e: str, tc: str, ch: Any) -> list[Contract]:
            ks = sorted(ch.strikes)
            mid = len(ks) // 2  # the probe centres on the middle strike: no price is needed to time the requests
            return [kind(root, e, k, "", ch.exchange, currency="USD", tradingClass=tc) for k in ks[max(mid - 10, 0) : mid + 11]]  # noqa: B023 — only called within this iteration

        try:
            for label, wanted, together in (
                ("whole expiry, one at a time, 2 listings", [whole(*p) for p in pairs[0:2]], False),
                ("whole expiry, together, 4 listings", [whole(*p) for p in pairs[2:6]], True),
                ("whole expiry repeated (first listing)", [whole(*pairs[0])], False),
                ("21-strike window, together (no right)", window(*pairs[6]) if len(pairs) > 6 else [], True),
                ("21-strike window, one at a time (no right)", window(*pairs[7]) if len(pairs) > 7 else [], False),
                ("21-strike window repeated, together", window(*pairs[6]) if len(pairs) > 6 else [], True),
                ("six 21-strike windows together (126 requests)", [c for p in pairs[0:6] for c in window(*p)], True),
            ):
                if not wanted:
                    continue
                counts, secs = await details_timed(ib, wanted, together)
                show(f"  {label}: {len(wanted)} request(s), rows {counts if len(counts) <= 6 else f'{sum(counts)} in all'}, {secs:.2f}s")
                flush_errors(errors)
        except TimeoutError:
            show(f"  stopped: a request got no reply within {RAW_WAIT:g}s")
            flush_errors(errors)
        show()


PORTFOLIO_FIELDS = ("position", "marketPrice", "marketValue", "averageCost", "unrealizedPNL", "realizedPNL")
POSITION_CONTRACT_FIELDS = (
    "conId",
    "symbol",
    "secType",
    "lastTradeDateOrContractMonth",
    "strike",
    "right",
    "multiplier",
    "exchange",
    "primaryExchange",
    "currency",
    "localSymbol",
    "tradingClass",
)
OPTION_TYPES = ("OPT", "FOP")
SNAPSHOT_WAIT = 13.0  # a TWS snapshot ends itself after about 11 s
QUOTE_FIELDS = ("bid", "ask", "last", "close")
WATCH_SECONDS = 15.0
BOOK_STREAM_WAIT = 30.0
PNL_WAIT = 6.0


def shape(value: Any) -> str:
    """A value's type and whether it is filled, empty or zero. Never the value."""
    kind = type(value).__name__
    if value is None or value == "":
        return f"{kind} empty"
    if value != value:  # noqa: PLR0124 - NaN is the only value unequal to itself
        return f"{kind} NaN"
    if not isinstance(value, str | bool) and value == 0:
        return f"{kind} zero"
    return f"{kind} filled"


def shapes(obj: Any, names: tuple[str, ...]) -> str:
    return ", ".join(f"{name} {shape(getattr(obj, name, None))}" for name in names)


def near(a: float, b: float) -> bool:
    """Equal allowing for rounding to cents."""
    return math.isclose(a, b, rel_tol=1e-4, abs_tol=0.02)


def unit_text(item: Any) -> str:
    """How quantity, price, value, cost and P&L relate, as true or false. No figure is printed."""
    figures = [marketdata.price(getattr(item, name)) for name in PORTFOLIO_FIELDS[:5]]
    if any(f is None or f == 0 for f in figures):
        return "units: not computable, a figure is empty or zero"
    qty, price, value, cost, pnl = (f for f in figures if f is not None)
    mult = float(item.contract.multiplier or 1)
    checks = {
        "marketValue = position x marketPrice x multiplier": near(value, qty * price * mult),
        "marketValue = position x marketPrice": near(value, qty * price),
        "unrealizedPNL = marketValue - position x averageCost": near(pnl, value - qty * cost),
        "unrealizedPNL = marketValue - position x averageCost x multiplier": near(pnl, value - qty * cost * mult),
        "averageCost / (marketPrice x multiplier) within 0.5 to 2": 0.5 <= cost / (price * mult) <= 2,  # noqa: PLR2004
        "averageCost / marketPrice within 0.5 to 2": 0.5 <= cost / price <= 2,  # noqa: PLR2004
    }
    return "units: " + "; ".join(f"{name}: {answer}" for name, answer in checks.items())


def quote_shape(ticker: Any) -> str:
    """Which quote fields a ticker holds and how it was served. No prices."""
    held = [name for name in QUOTE_FIELDS if marketdata.clean(getattr(ticker, name, None)) is not None]
    return f"data {marketdata.data_mode(ticker, server.conn.settings.market_data_type)}, holds {held}, modelGreeks {ticker.modelGreeks is not None}"


async def position_details(ib: Any, errors: list[tuple[int, str]], contract: Contract) -> Contract | None:
    """Contract details for a position's contract exactly as TWS sent it, then for an option's underlying. Returns the detailed contract."""
    rows, secs, late = await timed(ib.reqContractDetailsAsync(contract), RAW_WAIT)
    show(f"    contract details for the contract as received: {'no reply' if late else len(rows or [])} row(s) in {secs:.2f}s")
    flush_errors(errors)
    if not rows or len(rows) != 1 or rows[0].contract is None:
        return None
    d = rows[0]
    full: Contract = d.contract
    show(
        f"      exchange {shape(full.exchange)}, multiplier equals the position's: {full.multiplier == contract.multiplier}, "
        f"priceMagnifier is 1: {d.priceMagnifier == 1}, underConId {shape(d.underConId)}, underSecType {d.underSecType!r}, "
        f"underSymbol equals symbol: {d.underSymbol == full.symbol}, lastTradeTime {shape(d.lastTradeTime)}, timeZoneId {shape(d.timeZoneId)}, "
        f"last trade date is today or later: {full.lastTradeDateOrContractMonth[:8] >= date.today().strftime('%Y%m%d') if full.lastTradeDateOrContractMonth else None}"
    )
    if full.secType in OPTION_TYPES and d.underConId:
        under, secs, late = await timed(ib.reqContractDetailsAsync(Contract(conId=d.underConId)), RAW_WAIT)
        show(f"      underlying by underConId alone: {'no reply' if late else len(under or [])} row(s) in {secs:.2f}s (one more request)")
        for u in under or []:
            ratio = float(full.multiplier) / float(u.contract.multiplier) if full.multiplier and u.contract.multiplier else None
            show(
                f"        underlying secType {u.contract.secType}, multiplier {shape(u.contract.multiplier)}, exchange {shape(u.contract.exchange)}, "
                f"option multiplier / underlying multiplier = {ratio}, underlying symbol equals the option's: {u.contract.symbol == full.symbol}, "
                f"underSymbol is the underlying's local symbol: {d.underSymbol == u.contract.localSymbol}, "
                f"same trading class as the option: {u.contract.tradingClass == full.tradingClass}"
            )
            tickers, secs, late = await timed(ib.reqTickersAsync(u.contract), SNAPSHOT_WAIT)
            show(f"        underlying snapshot: {'no reply' if late or not tickers else quote_shape(tickers[0])} in {secs:.2f}s")
        flush_errors(errors)
    return full


async def position_snapshot(ib: Any, errors: list[tuple[int, str]], item: Any, full: Contract | None) -> None:
    """Our own snapshot against the portfolio's market price, as a percentage difference per quote field."""
    for label, contract in (("as received", item.contract), ("from contract details", full)):
        if contract is None:
            continue
        tickers, secs, late = await timed(ib.reqTickersAsync(contract), SNAPSHOT_WAIT)
        if late or not tickers:
            show(f"    snapshot, contract {label}: no reply in {secs:.1f}s")
            flush_errors(errors)
            continue
        quote = marketdata.ticker_to_dict(tickers[0], server.conn.settings.market_data_type)
        ours = marketdata.price(item.marketPrice)
        gaps = [
            f"{key} {abs(ours - quote[key]) / abs(quote[key]) * 100:.3f}%" if ours is not None and quote[key] else f"{key} none"
            for key in ("bid", "ask", "mid", "last", "close")
        ]
        show(f"    snapshot, contract {label}: answered in {secs:.2f}s, {quote_shape(tickers[0])}; portfolio marketPrice differs from {', '.join(gaps)}")
        flush_errors(errors)


async def book_greeks(ib: Any, errors: list[tuple[int, str]], options: list[Contract]) -> None:
    """Model Greeks for every option in the book: one snapshot of them all, then a short stream. Counts and timings only."""
    if not options:
        show("option Greeks: the book holds no option, so nothing to time")
        return
    tickers, secs, late = await timed(ib.reqTickersAsync(*options), RAW_WAIT)
    got = [t for t in tickers or [] if t.modelGreeks is not None]
    quoted = [t for t in tickers or [] if marketdata.clean(t.bid) is not None and marketdata.clean(t.ask) is not None]
    show(
        f"option Greeks, one snapshot of {len(options)} option(s): {'no reply' if late else 'answered'} in {secs:.2f}s, "
        f"modelGreeks on {len(got)}, bid and ask on {len(quoted)}, data {sorted({marketdata.data_mode(t, 1) for t in tickers or []})}"
    )
    flush_errors(errors)
    streams = [ib.reqMktData(c, "", False, False) for c in options]
    arrived: dict[int, float] = {}
    quoted_at: dict[int, float] = {}
    start = time.perf_counter()
    try:
        while len(arrived) < len(streams) and time.perf_counter() - start < BOOK_STREAM_WAIT:
            await asyncio.sleep(0.25)
            for i, t in enumerate(streams):
                if i not in arrived and t.modelGreeks is not None:
                    arrived[i] = time.perf_counter() - start
                if i not in quoted_at and any(marketdata.clean(getattr(t, name)) is not None for name in QUOTE_FIELDS):
                    quoted_at[i] = time.perf_counter() - start
    finally:
        for c in options:
            ib.cancelMktData(c)
    show(
        f"option Greeks, stream: modelGreeks on {len(arrived)} of {len(streams)} within {BOOK_STREAM_WAIT:g}s, after {sorted(round(s, 1) for s in arrived.values())}s; "
        f"a first quote field on {len(quoted_at)}, after {sorted(round(s, 1) for s in quoted_at.values())}s"
    )
    for held, count in Counter(quote_shape(t) for t in streams).items():
        show(f"    {count} stream(s): {held}")
    flush_errors(errors)


async def position_pnl(ib: Any, errors: list[tuple[int, str]], chosen: str, items: list[Any]) -> None:
    """Daily P&L per position. The hosted connector returns it; portfolio items do not carry it, so this is a per-position subscription."""
    start = time.perf_counter()
    subs = [ib.reqPnLSingle(chosen, "", item.contract.conId) for item in items]
    filled: dict[int, float] = {}
    try:
        while len(filled) < len(subs) and time.perf_counter() - start < PNL_WAIT:
            await asyncio.sleep(0.1)
            for i, sub in enumerate(subs):
                if i not in filled and marketdata.price(sub.dailyPnL) is not None:
                    filled[i] = time.perf_counter() - start
    finally:
        for item in items:
            ib.cancelPnLSingle(chosen, "", item.contract.conId)
    show(
        f"daily P&L (reqPnLSingle, one subscription per position, cancelled after): dailyPnL on {len(filled)} of {len(subs)} within {PNL_WAIT:g}s, after {sorted(round(t, 2) for t in filled.values())}s"
    )
    for n, (item, sub) in enumerate(zip(items, subs, strict=True), 1):
        same = {
            "position": sub.position == item.position,
            "value = marketValue": _both_near(sub.value, item.marketValue),
            "unrealizedPnL = unrealizedPNL": _both_near(sub.unrealizedPnL, item.unrealizedPNL),
            "dailyPnL = unrealizedPnL": _both_near(sub.dailyPnL, sub.unrealizedPnL),
        }
        show(
            f"  item {n} ({item.contract.secType}): {shapes(sub, ('dailyPnL', 'unrealizedPnL', 'realizedPnL', 'position', 'value'))}; equal to the portfolio item: {same}"
        )
    flush_errors(errors)


def _both_near(a: Any, b: Any) -> bool | None:
    """Whether two figures agree to within 0.5 %, or None when either is missing. They are read at different moments."""
    x, y = marketdata.price(a), marketdata.price(b)
    return None if x is None or y is None else math.isclose(x, y, rel_tol=0.005, abs_tol=0.5)


def empty_rows(rows: list[Any]) -> int:
    """Rows TWS sent with a zero or missing quantity. ib_async drops these from its cache, so they are counted from the messages."""
    return sum(1 for row in rows if not row.position)


async def raw_positions(ib: Any, errors: list[tuple[int, str]], args: list[str]) -> None:  # noqa: PLR0915 - one probe, eight questions
    """Issue 17: what the portfolio items and the positions request hold. Shapes, counts, timings and true/false only.

    No conId, account id, symbol, quantity, cost, value or P&L is printed. The account-updates
    subscription is the one account._stream_account shares; no second request is sent.
    """
    watch = float(args[0]) if args and args[0].replace(".", "", 1).isdigit() else WATCH_SECONDS
    chosen = pick_account(ib, None, server.conn.settings.account)
    began = time.perf_counter()
    pushed: list[tuple[float, Any]] = []
    value_messages: list[float] = []
    position_messages: list[Any] = []
    ib.updatePortfolioEvent += lambda item: pushed.append((time.perf_counter() - began, item))
    ib.accountValueEvent += lambda _value: value_messages.append(time.perf_counter() - began)
    ib.positionEvent += position_messages.append

    show(f"portfolio before any request: {len(ib.portfolio())} item(s) (the connection fetches nothing at startup)")
    _, secs, late = await timed(_stream_account(ib, chosen), RAW_WAIT)
    items = ib.portfolio(chosen)
    show(
        f"account updates through account._stream_account: {'no reply' if late else 'download ended'} in {secs:.2f}s; "
        f"{len(pushed)} portfolio message(s), {empty_rows([i for _, i in pushed])} with a zero or missing quantity; "
        f"ib_async keeps {len(items)} item(s); {len(value_messages)} account value message(s)"
    )
    show(f"  sec types {dict(Counter(i.contract.secType for i in items))}; every item carries the streamed account: {all(i.account == chosen for i in items)}")
    show(f"  ib.portfolio() with no account returns the same rows: {len(ib.portfolio()) == len(items)}")
    flush_errors(errors)

    detailed: dict[int, Contract | None] = {}
    for n, item in enumerate(items, 1):
        c = item.contract
        show(f"  item {n} ({c.secType}): {shapes(item, PORTFOLIO_FIELDS)}")
        show(f"    contract: {shapes(c, POSITION_CONTRACT_FIELDS)}")
        show(f"    {unit_text(item)}")
        detailed[c.conId] = await position_details(ib, errors, c)
        await position_snapshot(ib, errors, item, detailed[c.conId])

    await position_pnl(ib, errors, chosen, items)

    for attempt in ("first", "repeat"):
        position_messages.clear()
        rows, secs, late = await timed(ib.reqPositionsAsync(), RAW_WAIT)
        rows = [r for r in rows or [] if r.account == chosen]
        show(
            f"positions request ({attempt}): {'no reply' if late else len(rows)} row(s) in {secs:.2f}s, sec types {dict(Counter(r.contract.secType for r in rows))}, "
            f"{empty_rows(position_messages)} of {len(position_messages)} message(s) with a zero or missing quantity"
        )
        flush_errors(errors)
    by_id = {i.contract.conId: i for i in items}
    show(f"  same contracts as the portfolio: {sorted(by_id) == sorted(r.contract.conId for r in rows)}")
    for n, row in enumerate(rows, 1):
        match = by_id.get(row.contract.conId)
        show(f"  position {n} ({row.contract.secType}): position {shape(row.position)}, avgCost {shape(row.avgCost)}")
        show(f"    contract: {shapes(row.contract, POSITION_CONTRACT_FIELDS)}")
        if match is not None:
            show(
                f"    equals the portfolio item: position {row.position == match.position}, avgCost = averageCost {near(float(row.avgCost), float(match.averageCost))}"
            )

    options = [full for full in detailed.values() if full is not None and full.secType in OPTION_TYPES]
    await book_greeks(ib, errors, options)

    _, secs, late = await timed(_stream_account(ib, chosen), REPEAT_WAIT)
    show(f"second account._stream_account call: {'no reply' if late else 'returned'} in {secs:.3f}s (no new request is sent)")
    mark, values_before = len(pushed), len(value_messages)
    started = time.perf_counter() - began
    await asyncio.sleep(watch)
    later = pushed[mark:]
    changed = sum(1 for _, i in later if (old := by_id.get(i.contract.conId)) is not None and i.marketPrice != old.marketPrice)
    show(
        f"subscription left open for {watch:g}s: {len(later)} portfolio message(s) at {[round(t - started, 1) for t, _ in later]}s, "
        f"{changed} with a market price different from the download's, {len(value_messages) - values_before} account value message(s); "
        f"ib_async now keeps {len(ib.portfolio(chosen))} item(s)"
    )
    flush_errors(errors)


RAW = {
    "balances": raw_balances,
    "history": raw_history,
    "history_edges": raw_history_edges,
    "history_ibkr": raw_history_ibkr,
    "options": raw_options,
    "chain": raw_chain,
    "ids": raw_ids,
    "positions": raw_positions,
}


async def raw(what: str, symbols: list[str]) -> int:
    logging.disable(logging.INFO)
    ib = await server.conn.get()
    errors: list[tuple[int, str]] = []
    ib.errorEvent += lambda _req, code, msg, _contract: errors.append((code, msg))
    now = datetime.now(UTC)
    show(f"raw {what} at {now:%Y-%m-%d %H:%M} UTC ({now.astimezone():%a %H:%M %Z}), ib_async {ib_async_version}, port {PORT}")
    await RAW[what](ib, errors, symbols or list(RAW_SYMBOLS))
    return 0


async def call_tool(name: str, args: dict[str, Any]) -> int:
    async with Client(server.mcp) as client:
        result = await client.call_tool(name, args)
    for item in result.content:
        show(str(getattr(item, "text", item)))
    if result.is_error:
        show("IS_ERROR")
    return 1 if result.is_error else 0


async def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "preflight"
    try:
        if mode == "preflight":
            return await preflight()
        if mode == "tool" and len(sys.argv) > 2:
            return await call_tool(sys.argv[2], json.loads(sys.argv[3]) if len(sys.argv) > 3 else {})
        if mode == "raw" and len(sys.argv) > 2 and sys.argv[2] in RAW:
            return await raw(sys.argv[2], sys.argv[3:])
        sys.exit(__doc__)
    finally:
        server.conn.disconnect()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
