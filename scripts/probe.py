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

`raw` shows what TWS itself returns before a tool is written. It prints no conIds
and replaces account ids, so its output can be pasted to whoever is writing the tool.
"""

import asyncio
import json
import logging
import os
import re
import socket
import sys
import time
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
            quote = marketdata.ticker_to_dict(await marketdata.get_ticker(ib, under))
            price = next((quote[key] for key in ("last", "mid", "close") if quote[key] is not None), None)
            show(
                f"{name} ({under.secType} {under.exchange}, last trade {under.lastTradeDateOrContractMonth or 'n/a'}): underlying price {price} ({quote['data']})"
            )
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


RAW = {"balances": raw_balances, "history": raw_history, "history_edges": raw_history_edges, "history_ibkr": raw_history_ibkr, "options": raw_options}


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
