"""Snapshots and ticker-to-JSON."""

import asyncio
import math
from typing import Any

from ib_async import Contract, ContractDetails

from ngv_tws_mcp import contracts
from ngv_tws_mcp.config import MARKET_DATA_TYPES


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
