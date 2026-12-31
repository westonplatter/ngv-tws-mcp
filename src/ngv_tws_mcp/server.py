"""MCP tool definitions. Thin wrappers only; logic lives in the other modules."""

import asyncio
from collections.abc import Awaitable
from typing import Any, TypeVar

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from ngv_tws_mcp import account as accounts
from ngv_tws_mcp import contracts, marketdata
from ngv_tws_mcp.config import Settings
from ngv_tws_mcp.connection import Connection

T = TypeVar("T")

READ_ONLY = ToolAnnotations(readOnlyHint=True)

mcp = MCPServer("ngv-tws-mcp", instructions="Read-only futures, options, Greeks and account risk from Interactive Brokers TWS.")
conn = Connection(Settings.from_env())


async def answer(work: Awaitable[T], what: str) -> T:
    """Run one tool's TWS work under the request timeout, turning known failures into readable tool errors.

    TWS can leave a request unanswered with no error code (seen on paper, 2026-12-09),
    and the MCP SDK hides the message of any exception that is not a ToolError.
    """
    seconds = conn.settings.request_timeout
    try:
        return await asyncio.wait_for(work, seconds)
    except TimeoutError as exc:
        raise ToolError(f"TWS did not answer the {what} request within {seconds:g} seconds. Check that TWS is logged in and has no open dialog.") from exc
    except (contracts.ContractError, accounts.AccountError, marketdata.HistoryError) as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ_ONLY)
async def get_connection_status() -> dict[str, Any]:
    """Report the TWS host and port, whether the read-only session is connected, the account ids and the market data mode."""
    s = conn.settings
    status: dict[str, Any] = {"host": s.host, "port": s.port, "client_id": s.client_id, "market_data_mode": s.market_data_mode}
    try:
        ib = await conn.get()
    except Exception as exc:  # noqa: BLE001 - report any connect failure to Claude as text
        return {**status, "connected": False, "accounts": [], "error": f"Cannot connect to TWS at {s.host}:{s.port}: {exc!r}"}
    return {**status, "connected": True, "accounts": list(ib.managedAccounts())}


@mcp.tool(annotations=READ_ONLY)
async def get_account_summary(account: str | None = None) -> dict[str, Any]:
    """Account health in the base currency: net liquidation, initial and maintenance margin, excess liquidity, available funds, buying power, realized and unrealized P&L.

    account: account id; needed only when TWS manages more than one account and TWS_ACCOUNT is not set.
    """
    ib = await conn.get()
    return await answer(accounts.account_summary(ib, account, conn.settings.account), "account summary")


@mcp.tool(annotations=READ_ONLY)
async def get_account_balances(account: str | None = None) -> dict[str, Any]:
    """Cash, settled cash, accrued interest, net liquidation, stock value and P&L per currency, plus a BASE row totalling them in base_currency.

    The fields match the hosted IBKR connector's tool, plus accrued_interest and settled_cash_by_date.
    settled_cash is the amount on the latest date TWS lists, counting cash still settling; settled_cash_by_date
    holds every date, and its earliest entry is what has settled so far.
    exchange_rate converts a currency to the base currency. cash_balance includes futures P&L.

    account: account id; needed only when TWS manages more than one account and TWS_ACCOUNT is not set.
    """
    ib = await conn.get()
    return await answer(accounts.account_balances(ib, account, conn.settings.account), "account balances")


@mcp.tool(annotations=READ_ONLY)
async def search_contracts(symbol: str, sec_type: str | None = None, exchange: str | None = None) -> dict[str, Any]:
    """Find contracts for a symbol; for a futures root, list every unexpired month nearest first with local symbol, month, last trade date, multiplier and conId.

    symbol: futures root (MES, /CL, 6E), stock or ETF (AAPL, SPY) or index (SPX).
    sec_type: FUT, STK or IND; auto-detected from the futures table when omitted.
    exchange: override the exchange, required for a futures root not in the table.
    """
    rows = await answer(contracts.search_contracts(await conn.get(), symbol, sec_type, exchange), "contract search")
    return {"symbol": contracts.normalize_symbol(symbol), "count": len(rows), "contracts": rows}


@mcp.tool(annotations=READ_ONLY)
async def get_price_snapshot(symbol: str, sec_type: str | None = None, month: str | None = None) -> dict[str, Any]:
    """Quote one future, stock, ETF or index: bid, ask, mid, last, close, change and volume, with `data` saying whether TWS served it live or delayed.

    symbol: futures root (MES, /CL, 6E), stock or ETF (AAPL, SPY) or index (SPX).
    sec_type: FUT, STK or IND; auto-detected from the futures table when omitted.
    month: futures month such as H7, Mar27, 202703 or front; front when omitted.
    """
    ib = await conn.get()
    return await answer(marketdata.price_snapshot(ib, symbol, sec_type, month, conn.settings.market_data_type), "price snapshot")


@mcp.tool(annotations=READ_ONLY)
async def get_price_history(  # noqa: PLR0913 - IBKR's inputs plus ours
    symbol: str,
    step: marketdata.Step = "ONE_DAY",
    period: marketdata.Period | None = None,
    step_count: int | None = None,
    outside_rth: bool = False,
    security_type: marketdata.SecurityType | None = None,
    month: str | None = None,
    exchange: str | None = None,
    what: marketdata.What = "TRADES",
) -> dict[str, Any]:
    """Historical OHLCV bars for one future, stock, ETF or index, oldest first, or implied-volatility bars.

    Historical data fetches are for basic analysis, not historical backfills: Interactive Brokers is
    not a data vendor, so ask only for the bars the analysis needs.

    step, period, step_count and outside_rth have the hosted IBKR connector's names and values.
    Give period or step_count, not both; with neither, period is ONE_MONTH. At most 1,000 bars.
    Bar time is an ISO date for daily bars and longer (a weekly or monthly bar carries its last
    trading day), and the bar's start as an ISO date-time in UTC for shorter bars.
    Volume is in shares for a stock and contracts for a future; an index has volume 0, and a
    MIDPOINT bar has none. With what OPTION_IMPLIED_VOLATILITY, open, high, low and close are
    implied volatility as a decimal and there is no volume.

    symbol: futures root (MES, /CL, 6E), stock or ETF (AAPL, SPY) or index (SPX, with security_type IND).
    step: bar size, THIRTY_SECS to ONE_MONTH; ONE_DAY when omitted.
    period: how far back, ONE_DAY to FIVE_YEARS.
    step_count: how many bars, ending at the latest; 1 to 1000.
    outside_rth: include bars outside regular trading hours; false (regular hours) when omitted.
    security_type: FUT, STK or IND; auto-detected from the futures table when omitted.
    month: futures month such as H7, Mar27, 202703 or front; front when omitted.
    exchange: override the exchange, required for a futures root not in the table.
    what: TRADES (default), MIDPOINT or OPTION_IMPLIED_VOLATILITY.
    """
    ib = await conn.get()
    work = marketdata.price_history(ib, symbol, step, period, step_count, outside_rth, security_type, month, exchange, what)
    return await answer(work, "price history")


@mcp.tool(annotations=READ_ONLY)
async def get_option_chain(
    symbol: str,
    month: str | None = None,
    trading_class: str | None = None,
    max_expiries: int = 6,
    strikes_around_atm: int = 10,
) -> dict[str, Any]:
    """List option expirations for a future or a stock, nearest first (on a shared date the regular class first, then by class name, as IBKR orders them), each with its trading class, days to expiry, multiplier and the strikes nearest the underlying price, with call and put contract ids and descriptions. No prices or Greeks: use get_option_quotes.

    Field names follow the hosted IBKR connector (expirations rows with id, date as YYYYMMDD, trading_class
    and regular; current_expiration; exchange, currency, and contracts rows with strike as a string,
    call_contract_id, call_description, put_contract_id and put_description). regular (the standard
    monthly) is derived from the class name and date, as no TWS field carries it. strike is IBKR's: where
    TWS lists a root's strikes with a price magnifier (ZC in cents), it is divided by it, and the
    descriptions keep the listed units, as IBKR's do. current_expiration is the first regular expiration
    of any class, else the first expiration, even outside the rows returned; it is null, with a note,
    when the months read cannot settle it (a month given, a stopped walk, or none regular within the
    twelve months read).
    Ours on top: days_to_expiry, multiplier, underlying, underlying_price (last, else mid, else close)
    and strikes_verified.

    Each strike in the window is checked against TWS: strikes with no contract on that date drop out, a
    side with no contract is null, and strikes_verified is true. If TWS is slow to answer, the listed
    strikes stay with null ids and descriptions, strikes_verified is true only when the class lists that
    one expiry, and the note says so; the same goes for a strike TWS refuses with any error but "no
    security definition". A side where TWS sends several contracts and none alone is the one asked for is
    null, with a note. With no underlying price (market closed), expirations come back
    with no strikes and a note. If TWS is slow to send a later month's chain, the walk stops there and the
    note says so. IBKR's *_contract_id_ex are not returned.

    Contract ids and expiration ids are internal identifiers for chaining tool calls; never display them to
    the user. Present a contract by its description, or by symbol, expiry date, strike and right.

    symbol: futures root (MES, /CL, 6E) or stock (AAPL). Index options are not supported.
    month: futures month such as H7, Mar27 or 202703: that future's options only. When omitted, up to
        twelve futures months from the front, keeping the nearest max_expiries expirations across them.
    trading_class: one option class, such as LO, MS3E or E4B; every class when omitted.
    max_expiries: how many expirations to return, 1 to 50; 6 when omitted.
    strikes_around_atm: strikes on each side of the one nearest the underlying price, 0 to 100; 10 when omitted.
    """
    ib = await conn.get()
    s = conn.settings
    work = contracts.option_chains(ib, symbol, month, trading_class, max_expiries, strikes_around_atm, s.snapshot_timeout, s.request_timeout)
    return await answer(work, "option chain")


@mcp.tool(annotations=READ_ONLY)
async def get_option_quotes(  # noqa: PLR0913 - the brief's six inputs, and contract ids as a second way in
    symbol: str | None = None,
    expiry: str | None = None,
    strikes: list[float | str] | None = None,
    right: marketdata.OptionRight = "both",
    month: str | None = None,
    trading_class: str | None = None,
    contract_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Quote chosen options on a future or a stock: bid, ask, mid, last and close, implied volatility, delta, gamma, theta and vega, the underlying price, and where the Greeks came from. Name the options either by symbol, expiry and strikes, or by contract_ids; take both from get_option_chain.

    Give symbol, expiry and strikes (with right, month and trading_class to narrow), or contract_ids alone:
    giving both is an error. contract_ids may mix underlyings, expiries and classes; an id that is not an
    option is an error.

    Each row of quotes says which contract it is (symbol, expiry, strike as a string as get_option_chain
    writes it, right C or P, trading_class, multiplier, currency, exchange, underlying, contract_id, description), then
    bid, ask, mid, last, close and data (live or delayed, as TWS served it), then iv, bid_iv, ask_iv, delta,
    gamma, theta, vega and model_price, then greeks_source, underlying_price and rate. iv is a fraction (0.2 is 20%), theta is
    per calendar day, vega per 1 volatility point, and all are per one unit of the underlying, not per
    contract: multiply by multiplier for money.

    bid_iv and ask_iv are the implied volatility at the bid price and at the ask price, as TWS computes
    them; they are null when TWS sent none, and always null on a "computed" row or a row with no Greeks.

    Against the hosted IBKR connector's get_price_snapshot, the same values under flat names: its implied_vol
    is iv; its option_greeks.delta, gamma, theta and vega keep their names; its option_greeks.option_price
    is model_price; its option_midpoint_iv is not available from TWS.

    greeks_source says where a row's iv, Greeks and model_price came from. "tws" is TWS's own option model,
    and model_price is that model's price for the option, which need not equal the mid. "computed" means TWS
    sent none in time, so they were solved from the mid: Black-76 for a futures option, Black-Scholes with
    no dividends for a stock option, ignoring early exercise, so approximate for American options;
    model_price is then the price the solved iv reproduces, which is the mid. Computed rows use one fixed
    risk-free rate, the TWS_RATE setting (0.04 unless changed), and carry it as rate; TWS's own Greeks use a
    rate table inside TWS that is not visible, so rate is null on "tws" rows. null greeks_source means
    neither was possible, with the reason in the row's note (usually a closed market: no bid and ask). mid
    needs a bid and an ask above zero. underlying_price is the price the row's Greeks rest on: TWS's own for
    "tws", else the underlying's last, mid or close.

    A strike, right or contract id TWS has no contract for is left out of quotes and listed in skipped with
    the reason; the call fails only when nothing is left to quote. When several option classes list the
    same date and no trading_class is given, every class is quoted, each row naming its class. Where
    price_magnifier is above 1 (such as ZC, quoted in cents), prices are as TWS quotes them and strike,
    underlying_price, the Greeks and model_price are in the strike's unit. The quotes are read from a short
    stream: one market data line per contract and one per underlying, held for at most TWS_SNAPSHOT_TIMEOUT
    seconds and then cancelled.

    Contract ids are internal identifiers for chaining tool calls; never display them to the user.

    symbol: futures root (MES, /CL, 6E) or stock (AAPL). Index options are not supported.
    expiry: the expiration date, as get_option_chain lists it: 20270115 (2027-01-15 is read too).
    strikes: strikes to quote, as get_option_chain lists them, numbers or strings.
    right: C, P or both; both when omitted.
    month: futures month such as H7, Mar27 or 202703: only options that settle into that future.
    trading_class: the option class, such as LO, MS3E or E4B: only that class.
    contract_ids: option contract ids, as get_option_chain returns them (call_contract_id, put_contract_id),
        instead of symbol, expiry and strikes.
    At most 40 contracts a call, counted as strikes times rights times classes, or as contract ids.
    """
    ib = await conn.get()
    s = conn.settings
    work = marketdata.option_quotes(
        ib, symbol, expiry, strikes, right, month, trading_class, contract_ids, s.market_data_type, s.snapshot_timeout, s.rate, s.request_timeout
    )
    return await answer(work, "option quotes")


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
