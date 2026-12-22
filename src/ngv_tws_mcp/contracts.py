"""Futures table, month parsing and contract resolution.

Adding a futures root is one line in FUTURES_EXCHANGES. Multipliers always come
from TWS contract details, never from this module.
"""

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from ib_async import Contract, ContractDetails, Future, Index, Stock

# IB futures root -> exchange. Verified against paper TWS on 2026-12-09.
FUTURES_EXCHANGES: dict[str, str] = {
    # CME equity index
    "ES": "CME",
    "MES": "CME",
    "NQ": "CME",
    "MNQ": "CME",
    "RTY": "CME",
    "M2K": "CME",
    # CBOT equity index
    "YM": "CBOT",
    "MYM": "CBOT",
    # NYMEX energy
    "CL": "NYMEX",
    "MCL": "NYMEX",
    "NG": "NYMEX",
    "RB": "NYMEX",
    "HO": "NYMEX",
    # COMEX metals
    "GC": "COMEX",
    "MGC": "COMEX",
    "SI": "COMEX",
    "HG": "COMEX",
    # CBOT rates and grains
    "ZT": "CBOT",
    "ZF": "CBOT",
    "ZN": "CBOT",
    "ZB": "CBOT",
    "ZC": "CBOT",
    "ZS": "CBOT",
    "ZW": "CBOT",
    # CME FX (IB roots)
    "EUR": "CME",
    "JPY": "CME",
    "GBP": "CME",
    "AUD": "CME",
    "CAD": "CME",
    "CHF": "CME",
    "M6E": "CME",
}

# Common exchange-style roots -> IB roots.
ALIASES: dict[str, str] = {"6E": "EUR", "6J": "JPY", "6B": "GBP", "6A": "AUD", "6C": "CAD", "6S": "CHF"}

MONTH_CODES: dict[str, int] = {c: i + 1 for i, c in enumerate("FGHJKMNQUVXZ")}
MONTH_NAMES: dict[str, int] = {n: i + 1 for i, n in enumerate(("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"))}
SEC_TYPES = ("FUT", "STK", "IND")
MONTH_HELP = "Use 202603, 2026-03, Mar26, H6, MESH6 or front."

_YYYYMM = re.compile(r"^(\d{4})-?(\d{2})$")
_NAME_YY = re.compile(r"^([A-Z]{3})-?(\d{2}|\d{4})$")
_CODE = re.compile(r"^[A-Z0-9]*?([FGHJKMNQUVXZ])(\d{1,2})$")


class ContractError(ValueError):
    """A contract question TWS cannot answer as asked. The message says what to do instead."""


@dataclass(frozen=True)
class MonthSpec:
    """A parsed month: front, an exact year and month, or a month code with a partial year."""

    front: bool = False
    year: int | None = None
    month: int | None = None
    year_digits: int = 4

    def matches(self, contract_month: str) -> bool:
        if self.front:
            return True
        y, m = int(contract_month[:4]), int(contract_month[4:6])
        if m != self.month or self.year is None:
            return False
        return y % 10**self.year_digits == self.year if self.year_digits < 4 else y == self.year


def today() -> date:
    """Today's date; tests patch this so expiry filtering is deterministic."""
    return date.today()


def normalize_symbol(symbol: str) -> str:
    """Upper-case, drop a leading '/', and map aliases such as 6E to IB roots."""
    s = symbol.strip().upper().lstrip("/")
    return ALIASES.get(s, s)


def detect_sec_type(symbol: str, sec_type: str | None = None) -> str:
    """FUT for a root in the futures table, else STK, unless sec_type says otherwise."""
    if sec_type:
        st = sec_type.strip().upper()
        if st not in SEC_TYPES:
            raise ContractError(f"sec_type must be one of {', '.join(SEC_TYPES)}, not {sec_type!r}")
        return st
    return "FUT" if normalize_symbol(symbol) in FUTURES_EXCHANGES else "STK"


def futures_exchange(root: str, exchange: str | None = None) -> str:
    """The exchange for a futures root; an unknown root needs exchange."""
    if exchange:
        return exchange.upper()
    if root in FUTURES_EXCHANGES:
        return FUTURES_EXCHANGES[root]
    raise ContractError(f"{root} is not in the futures table. Pass exchange (for example CME, CBOT, NYMEX, COMEX), or add it to FUTURES_EXCHANGES.")


def parse_month(text: str | None) -> MonthSpec:
    """Parse 202603, 2026-03, Mar26, H6, MESH6 or front."""
    t = (text or "front").strip().upper()
    if t == "FRONT":
        return MonthSpec(front=True)
    if m := _YYYYMM.match(t):
        return _checked(int(m[1]), int(m[2]), 4, text)
    if (m := _NAME_YY.match(t)) and m[1] in MONTH_NAMES:
        year = int(m[2])
        return _checked(year if year > 99 else 2000 + year, MONTH_NAMES[m[1]], 4, text)
    if m := _CODE.match(t):
        return MonthSpec(year=int(m[2]), month=MONTH_CODES[m[1]], year_digits=len(m[2]))
    raise ContractError(f"Cannot read month {text!r}. {MONTH_HELP}")


def _checked(year: int, month: int, digits: int, text: str | None) -> MonthSpec:
    if not 1 <= month <= 12:
        raise ContractError(f"Cannot read month {text!r}. {MONTH_HELP}")
    return MonthSpec(year=year, month=month, year_digits=digits)


def _as_float(value: str) -> float | None:
    try:
        return float(value) if value else None
    except ValueError:
        return None


def details_to_dict(d: ContractDetails) -> dict[str, Any]:
    """One contract as JSON. multiplier is null when TWS gives none (stocks)."""
    c = d.contract
    assert c is not None  # nosec B101 — narrows the type for TWS details, which always carry a contract
    return {
        "symbol": c.symbol,
        "local_symbol": c.localSymbol,
        "sec_type": c.secType,
        "exchange": c.exchange,
        "primary_exchange": c.primaryExchange or None,
        "currency": c.currency,
        "trading_class": c.tradingClass,
        "contract_month": d.contractMonth or None,
        "last_trade_date": c.lastTradeDateOrContractMonth or None,
        "multiplier": _as_float(c.multiplier),
        "con_id": c.conId,
        "long_name": d.longName,
    }


async def futures_details(ib: Any, root: str, exchange: str | None = None, as_of: date | None = None) -> list[ContractDetails]:
    """Every unexpired month of a futures root, nearest first."""
    exch = futures_exchange(root, exchange)
    details = await ib.reqContractDetailsAsync(Future(root, exchange=exch))
    cutoff = (as_of or today()).strftime("%Y%m%d")
    live = [d for d in details if d.contract and d.contract.lastTradeDateOrContractMonth[:8] >= cutoff]
    if not live:
        raise ContractError(f"TWS lists no unexpired {root} futures on {exch}. Check the root, or pass the right exchange.")
    return sorted(live, key=lambda d: (d.contract.lastTradeDateOrContractMonth, d.contract.tradingClass))  # type: ignore[union-attr]


def pick_month(details: list[ContractDetails], root: str, month: str | None) -> ContractDetails:
    """Choose one contract by month. Prefers the trading class named after the root."""
    spec = parse_month(month)
    same_class = [d for d in details if d.contract and d.contract.tradingClass == root]
    pool = same_class or details
    matches = [d for d in pool if d.contractMonth and spec.matches(d.contractMonth)]
    if not matches:
        listed = ", ".join(f"{d.contract.localSymbol} ({d.contractMonth})" for d in pool[:8] if d.contract)
        raise ContractError(f"{root} has no contract for {month}. Listed: {listed}{', ...' if len(pool) > 8 else ''}")
    first = matches[0].contractMonth
    same_month = [d for d in matches if d.contractMonth == first]
    if len(same_month) > 1:
        names = ", ".join(f"{d.contract.localSymbol} (class {d.contract.tradingClass})" for d in same_month if d.contract)
        raise ContractError(f"{root} {month} matches several contracts: {names}. Pass a more specific month.")
    return same_month[0]


def _non_future(symbol: str, sec_type: str, exchange: str | None) -> Contract:
    if sec_type == "IND":
        return Index(symbol, exchange or "CBOE", "USD")
    return Stock(symbol, exchange or "SMART", "USD")


async def search_contracts(ib: Any, symbol: str, sec_type: str | None = None, exchange: str | None = None) -> list[dict[str, Any]]:
    """Matching contracts. For a futures root, every unexpired month, nearest first."""
    sym = normalize_symbol(symbol)
    st = detect_sec_type(sym, sec_type)
    if st == "FUT":
        return [details_to_dict(d) for d in await futures_details(ib, sym, exchange)]
    details = await ib.reqContractDetailsAsync(_non_future(sym, st, exchange))
    if not details:
        raise ContractError(
            f"TWS has no {st} contract for {sym} on {exchange or ('CBOE' if st == 'IND' else 'SMART')} in USD. Check the symbol, or pass sec_type or exchange."
        )
    return [details_to_dict(d) for d in details]


async def resolve_underlying(ib: Any, symbol: str, sec_type: str | None = None, month: str | None = None, exchange: str | None = None) -> ContractDetails:
    """Exactly one contract for a symbol: the chosen futures month, or the single stock or index match."""
    sym = normalize_symbol(symbol)
    st = detect_sec_type(sym, sec_type)
    if st == "FUT":
        return pick_month(await futures_details(ib, sym, exchange), sym, month)
    details = await ib.reqContractDetailsAsync(_non_future(sym, st, exchange))
    if not details:
        raise ContractError(f"TWS has no {st} contract for {sym}. Check the symbol, or pass sec_type or exchange.")
    if len(details) > 1:
        names = ", ".join(f"{d.contract.symbol} {d.contract.primaryExchange or d.contract.exchange} {d.contract.currency}" for d in details[:8] if d.contract)
        raise ContractError(f"{sym} is ambiguous: {names}. Pass exchange.")
    return details[0]
