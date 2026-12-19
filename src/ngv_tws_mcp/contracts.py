"""Futures table, month parsing and contract resolution.

Adding a futures root is one line in FUTURES_EXCHANGES. Multipliers always come
from TWS (contract details or option chains), never from this module.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from ib_async import Contract, ContractDetails, Future, Index, Stock
from ib_async.objects import OptionChain

from ngv_tws_mcp import marketdata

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
# How many futures months get_option_chain walks to fill max_expiries. One chain request
# took 0.06 to 2.4 s on paper TWS (2026-12-19), so twelve stays inside the request timeout.
MAX_FUTURES_WALKED = 12
MAX_EXPIRIES = 50
MAX_STRIKES_AROUND_ATM = 100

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
    assert c is not None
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


@dataclass(frozen=True)
class _Listing:
    """One expiration of one option trading class, on one underlying."""

    expiry: str
    walk: int  # position of its underlying in the futures walk; 0 for a stock
    chain: OptionChain
    underlying: Contract


def strike_text(strike: float) -> str:
    """A strike as the hosted IBKR connector writes it: a string with no trailing zeros (6800, 55.5, 70.75)."""
    return f"{strike:.10f}".rstrip("0").rstrip(".")


def strike_window(strikes: list[float], price: float | None, each_side: int) -> list[float]:
    """The listed strike nearest price and each_side strikes on either side; none without a price."""
    if price is None or not strikes:
        return []
    ordered = sorted(strikes)
    centre = min(range(len(ordered)), key=lambda i: (abs(ordered[i] - price), ordered[i]))
    return ordered[max(centre - each_side, 0) : centre + each_side + 1]


def _check_count(name: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise ContractError(f"{name} must be between {low} and {high}, not {value}.")


async def _option_chains_on(ib: Any, under: Contract) -> list[OptionChain]:
    """TWS's chains for one future or stock. A stock's chain repeats per exchange; only SMART is kept."""
    exchange = under.exchange if under.secType == "FUT" else ""
    chains = list(await ib.reqSecDefOptParamsAsync(under.symbol, exchange, under.secType, under.conId))
    return chains if under.secType == "FUT" else [c for c in chains if c.exchange == "SMART"]


async def _underlyings(ib: Any, sym: str, month: str | None) -> list[Contract]:
    """The stock, the chosen futures month, or (month omitted) the futures months to walk, nearest first."""
    if detect_sec_type(sym) != "FUT":
        details = await resolve_underlying(ib, sym)
        return [details.contract] if details.contract else []
    months = await futures_details(ib, sym)
    if month:
        chosen = pick_month(months, sym, month).contract
        return [chosen] if chosen else []
    pool = [d for d in months if d.contract and d.contract.tradingClass == sym] or months
    return [d.contract for d in pool[:MAX_FUTURES_WALKED] if d.contract]


def _name(contract: Contract) -> str:
    return contract.localSymbol or contract.symbol


async def _listings(ib: Any, sym: str, unders: list[Contract], wanted: str | None, max_expiries: int) -> tuple[list[_Listing], list[Contract]]:
    """Walk the underlyings in order, collecting unexpired listings until max_expiries is reached."""
    cutoff = today().strftime("%Y%m%d")
    listings: list[_Listing] = []
    seen: set[str] = set()
    walked: list[Contract] = []
    for walk, under in enumerate(unders):
        walked.append(under)
        for chain in await _option_chains_on(ib, under):
            seen.add(chain.tradingClass)
            if wanted is None or chain.tradingClass == wanted:
                listings += [_Listing(e, walk, chain, under) for e in chain.expirations if e >= cutoff]
        if len(listings) >= max_expiries:
            break
    where = ", ".join(_name(u) for u in walked)
    if not listings and wanted:
        classes = ", ".join(sorted(seen)) or "none"
        raise ContractError(f"{sym} has no option trading class {wanted} on {where}. Classes listed there: {classes}.")
    if not listings:
        raise ContractError(f"TWS lists no unexpired options for {sym} on {where}. Try a later month.")
    return sorted(listings, key=lambda x: (x.expiry, x.walk, x.chain.tradingClass))[:max_expiries], walked


def _chain_note(unpriced: list[str], price_wait: float, rows: list[dict[str, Any]]) -> str | None:
    notes = []
    if unpriced:
        notes.append(
            f"TWS sent no price for {', '.join(unpriced)} within {price_wait:g} seconds (the market may be closed), "
            "so those expirations list no strikes. The strike window is never centred on a guess."
        )
    if any(not row["strikes_verified"] and row["contracts"] for row in rows):
        notes.append(
            "Where strikes_verified is false, the class lists several expirations and shares one strike list across them; some strikes may have no contract on that date."
        )
    return " ".join(notes) or None


async def option_chains(  # noqa: PLR0913 - the session, the tool's five inputs and the price wait
    ib: Any,
    symbol: str,
    month: str | None = None,
    trading_class: str | None = None,
    max_expiries: int = 6,
    strikes_around_atm: int = 10,
    price_wait: float = 4.0,
) -> dict[str, Any]:
    """Expirations of a future's or a stock's options, nearest first, with strikes around the underlying price.

    Paper TWS (2026-12-19) lists a futures option chain per futures month: a month's chain holds only
    the options that settle into it, and the front month's can be empty. With month omitted the walk
    moves to later months until max_expiries is filled. A chain's strike list is shared across its
    expirations, so strikes are verified for an expiry only when its class lists that one expiry.
    """
    _check_count("max_expiries", max_expiries, 1, MAX_EXPIRIES)
    _check_count("strikes_around_atm", strikes_around_atm, 0, MAX_STRIKES_AROUND_ATM)
    sym = normalize_symbol(symbol)
    wanted = trading_class.strip().upper() if trading_class else None
    listings, walked = await _listings(ib, sym, await _underlyings(ib, sym, month), wanted, max_expiries)

    priced = sorted({x.walk for x in listings})
    prices = dict(zip(priced, await marketdata.prices_within(ib, [walked[w] for w in priced], price_wait), strict=True))
    rows = [
        {
            "date": x.expiry,
            "trading_class": x.chain.tradingClass,
            "days_to_expiry": (datetime.strptime(x.expiry[:8], "%Y%m%d").date() - today()).days,
            "multiplier": _as_float(x.chain.multiplier),
            "underlying": _name(x.underlying),
            "underlying_price": prices[x.walk],
            "strikes_verified": len(set(x.chain.expirations)) == 1,
            "contracts": [{"strike": strike_text(k)} for k in strike_window(x.chain.strikes, prices[x.walk], strikes_around_atm)],
        }
        for x in listings
    ]
    first = listings[0]
    result: dict[str, Any] = {
        "symbol": sym,
        "sec_type": "FOP" if first.underlying.secType == "FUT" else "OPT",
        "exchange": first.chain.exchange,
        "current_exchange": first.chain.exchange,
        "currency": first.underlying.currency,
        "expirations": rows,
    }
    note = _chain_note([_name(walked[w]) for w in priced if prices[w] is None], price_wait, rows)
    if note:
        result["note"] = note
    return result
