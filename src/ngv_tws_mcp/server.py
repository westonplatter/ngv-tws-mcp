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


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
