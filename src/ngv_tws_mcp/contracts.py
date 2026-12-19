"""Futures table, month parsing and contract resolution.

Adding a futures root is one line in FUTURES_EXCHANGES. Multipliers always come
from TWS (contract details or option chains), never from this module.
"""

import asyncio
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from ib_async import Contract, ContractDetails, Future, Index, Stock
from ib_async.contract import FuturesOption, Option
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
# How many futures months get_option_chain reads. Their chain requests go out together: on paper
# TWS (2026-12-19) twelve uncached ones all answered within 2.1 s and twelve cached ones within
# 1.1 s, with the same chains as one at a time. A month still silent at the time budget ends the
# walk there, so a slow TWS shortens the answer instead of timing it out.
MAX_FUTURES_WALKED = 12
# Of the request timeout, the share kept back for building the answer (at most one second).
BUDGET_SPARE = 0.1
# Option contract ids and descriptions come from one contract-details request per strike in the window (both
# rights). On paper TWS (2026-12-19) each took about 0.06 s and 126 sent together (six 21-strike windows) 3.5 s,
# paced by ib_async's 45-requests-a-second throttle; a whole expiry in one request took about 5 s, every time.
# The chain wait leaves at least ID_WAIT seconds for them, and at most IDS_IN_FLIGHT go out at once, so a request
# cut off by the time budget leaves few behind it in the throttle.
ID_WAIT = 4.0
IDS_IN_FLIGHT = 16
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


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_RIGHTS = {"C": "Call", "P": "Put"}


def option_description(d: ContractDetails) -> str | None:
    """An option's description in the hosted IBKR connector's text, built from its TWS contract details; None where unverified.

    Compared with the connector on paper, 2026-12-19 (see docs/tws-findings.md):
    - FOP: "ES (EW3) Jan15'27 6800 Call Fut.Option(50) @CME". When the option's contract month differs from its
      expiry month, the month replaces the date: CL's LO expiring Jan 14 is "CL (LO) Feb'27 ...". The multiplier in
      parentheses is left out when it is 100 (GC: "GC (OG) Jan'27 4000 Call Fut.Option @COMEX").
    - OPT: "AAPL JAN 08 '27 345 Call", with the class in parentheses when it is not the symbol ("NVDA (2NVDA) ...").
      A stock option whose multiplier is not 100 was never seen, so its text is unknown and None is returned.
    """
    c = d.contract
    if c is None or c.right not in _RIGHTS or len(c.lastTradeDateOrContractMonth) < 8:
        return None
    expiry, right = c.lastTradeDateOrContractMonth[:8], _RIGHTS[c.right]
    year, month, day = expiry[2:4], _MONTHS[int(expiry[4:6]) - 1], expiry[6:8]
    multiplier = _as_float(c.multiplier)
    if c.secType == "FOP" and multiplier is not None:
        cm = d.contractMonth or expiry[:6]
        when = f"{month}{day}'{year}" if cm == expiry[:6] else f"{_MONTHS[int(cm[4:6]) - 1]}'{cm[2:4]}"
        size = "" if multiplier == 100 else f"({strike_text(multiplier)})"
        return f"{c.symbol} ({c.tradingClass}) {when} {strike_text(c.strike)} {right} Fut.Option{size} @{c.exchange}"
    if c.secType == "OPT" and multiplier == 100:
        name = c.symbol if c.tradingClass in ("", c.symbol) else f"{c.symbol} ({c.tradingClass})"
        return f"{name} {month.upper()} {day} '{year} {strike_text(c.strike)} {right}"
    return None


def is_regular(sec_type: str, trading_class: str, expiry: str, listed: list[str]) -> bool:
    """IBKR's `regular` (standard monthly) flag, derived: no TWS field carries it.

    The rule, from the class and the date only, matched the hosted IBKR connector on every row compared
    (see docs/tws-findings.md): a class whose name holds a digit is a weekly or a daily, never regular. Any
    other futures option class is regular. A stock option is regular on the month's third Friday (day 15 to
    21), or on the Thursday before it (day 14 to 20) when that Friday is not in listed, the class's dates
    (an exchange holiday moves the expiry a day earlier).
    """
    if any(ch.isdigit() for ch in trading_class):
        return False
    if sec_type == "FOP":
        return True
    day = datetime.strptime(expiry[:8], "%Y%m%d").date()
    if day.weekday() == 4:  # Friday
        return 15 <= day.day <= 21
    if day.weekday() == 3 and 14 <= day.day <= 20:  # Thursday
        return (day + timedelta(days=1)).strftime("%Y%m%d") not in listed
    return False


def _sec_type(x: _Listing) -> str:
    return "FOP" if x.underlying.secType == "FUT" else "OPT"


def _regular(x: _Listing) -> bool:
    return is_regular(_sec_type(x), x.chain.tradingClass, x.expiry, list(x.chain.expirations))


def expiration_id(x: _Listing) -> str:
    """IBKR's expiration id: underlying conId@exchange/sec type/option exchange/date/class/regular (1 or 0).

    Composed as the hosted connector writes it; the underlying is the future, or stock, whose chain lists the
    date. Like the contract ids, it is for chaining tool calls, never for display, and never goes in a note.
    """
    return f"{x.underlying.conId}@{x.chain.exchange}/{_sec_type(x)}/{x.chain.exchange}/{x.expiry[:8]}/{x.chain.tradingClass}/{int(_regular(x))}"


def _current_expiration(every: list[_Listing], nearest_read: bool) -> str | None:
    """The connector's current_expiration, the first regular expiration's id, or None.

    The connector picks it from every class and every futures month, whatever the filters, so every holds all
    the listings read, of any class. The first regular one needs the nearest months read without a gap
    (nearest_read): a later month's options expire later on every root compared. With no regular expiration
    the connector returns the first expiration instead; this never points at one that is not regular, so None.
    """
    if not nearest_read:
        return None
    ordered = sorted(every, key=lambda x: (x.expiry, x.walk, x.chain.tradingClass))
    first = next((x for x in ordered if _regular(x)), None)
    return expiration_id(first) if first else None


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


async def _chains_in_time(ib: Any, unders: list[Contract], seconds: float | None) -> list[list[OptionChain] | None]:
    """Every underlying's chains, requested together; None for each one TWS has not answered within seconds."""
    tasks = [asyncio.ensure_future(_option_chains_on(ib, under)) for under in unders]
    if not tasks:
        return []
    try:
        done, _ = await asyncio.wait(tasks, timeout=seconds)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
    return [task.result() if task in done else None for task in tasks]


def _stopped(under: Contract, seconds: float | None) -> str:
    return f"TWS did not send the option chain for {_name(under)} within {round(seconds or 0, 2):g} seconds"


def _listings(  # noqa: PLR0913 - the walk's inputs and what TWS answered
    sym: str,
    unders: list[Contract],
    answered: list[list[OptionChain] | None],
    wanted: str | None,
    max_expiries: int,
    chain_wait: float | None,
) -> tuple[list[_Listing], list[Contract], str | None, list[_Listing]]:
    """The nearest max_expiries unexpired listings across every month TWS answered for, up to the first silent one.

    Every month is read before the cut, so a later month's expiry on or before the cut date is never missed.
    Also returns every unexpired listing read, of any class, for current_expiration.
    """
    cutoff = today().strftime("%Y%m%d")
    listings: list[_Listing] = []
    every: list[_Listing] = []
    seen: set[str] = set()
    walked: list[Contract] = []
    stopped: str | None = None
    for walk, (under, chains) in enumerate(zip(unders, answered, strict=True)):
        if chains is None:
            stopped = _stopped(under, chain_wait)
            break
        walked.append(under)
        for chain in chains:
            seen.add(chain.tradingClass)
            mine = [_Listing(e, walk, chain, under) for e in chain.expirations if e >= cutoff]
            every += mine
            if wanted is None or chain.tradingClass == wanted:
                listings += mine
    if not listings:
        raise ContractError(_no_listings(sym, walked, wanted, seen, stopped))
    return sorted(listings, key=lambda x: (x.expiry, x.walk, x.chain.tradingClass))[:max_expiries], walked, stopped, every


def _no_listings(sym: str, walked: list[Contract], wanted: str | None, seen: set[str], stopped: str | None) -> str:
    if not walked:
        return f"{stopped}. Try again: a first request for a chain can be slow."
    where = ", ".join(_name(u) for u in walked)
    later = f" {stopped}, so later months were not read." if stopped else ""
    if wanted and wanted in seen:
        return f"{sym} option trading class {wanted} lists only past expirations on {where}.{later} Try a later month."
    if wanted:
        return f"{sym} has no option trading class {wanted} on {where}. Classes listed there: {', '.join(sorted(seen)) or 'none'}.{later}"
    return f"TWS lists no unexpired options for {sym} on {where}.{later} Try a later month."


def _option_at(x: _Listing, strike: float) -> Contract:
    """Both rights of one strike of a listing, as a contract-details request."""
    kind = FuturesOption if x.underlying.secType == "FUT" else Option
    return kind(x.underlying.symbol, x.expiry, strike, "", x.chain.exchange, currency=x.underlying.currency, tradingClass=x.chain.tradingClass)


async def _details_within(ib: Any, wanted: list[Contract], seconds: float | None) -> list[list[ContractDetails] | None]:
    """Contract details for each request, at most IDS_IN_FLIGHT at once; None for each one not answered within seconds."""
    answers: list[list[ContractDetails] | None] = [None] * len(wanted)
    queue = iter(enumerate(wanted))

    async def worker() -> None:
        for i, contract in queue:
            answers[i] = list(await ib.reqContractDetailsAsync(contract))

    workers = [asyncio.ensure_future(worker()) for _ in range(min(IDS_IN_FLIGHT, len(wanted)))]
    if workers:
        try:
            done, _ = await asyncio.wait(workers, timeout=seconds)
        finally:
            for w in workers:
                if not w.done():
                    w.cancel()
        for w in done:
            w.result()  # a worker that failed raises here
    return answers


def _contract_row(x: _Listing, strike: float, details: list[ContractDetails] | None) -> dict[str, Any] | None:
    """One strike in IBKR's contracts[] shape. None when TWS answered with no contract at that strike on that date.

    details None means TWS did not answer in time: the listed strike stays, with null ids and descriptions.
    """
    row: dict[str, Any] = {"strike": strike_text(strike)}
    found: dict[str, list[ContractDetails]] = {"C": [], "P": []}
    for d in details or []:
        c = d.contract
        if c and c.right in found and c.lastTradeDateOrContractMonth[:8] == x.expiry[:8] and c.tradingClass == x.chain.tradingClass:
            found[c.right].append(d)
    if details is not None and not (found["C"] or found["P"]):
        return None
    for right, side in (("C", "call"), ("P", "put")):
        only = found[right][0] if len(found[right]) == 1 else None  # never pick one of several matches
        row[f"{side}_contract_id"] = only.contract.conId if only and only.contract else None
        row[f"{side}_description"] = option_description(only) if only else None
    return row


def _chain_note(  # noqa: PLR0913 - one sentence per thing the caller should know
    unpriced: list[str], price_wait: float, rows: list[dict[str, Any]], stopped: str | None, unanswered: list[str], id_wait: float
) -> str | None:
    notes = [f"{stopped}, so the walk stopped there; later expirations may be missing."] if stopped else []
    if unpriced:
        notes.append(
            f"TWS sent no price for {', '.join(unpriced)} within {round(price_wait, 2):g} seconds (the market may be closed), "
            "so those expirations list no strikes. The strike window is never centred on a guess."
        )
    if unanswered:
        notes.append(
            f"TWS did not send every option contract for {', '.join(unanswered)} within {round(id_wait, 2):g} seconds, "
            "so the strikes it did not answer for are listed ones with null contract ids and descriptions."
        )
    if any(not row["strikes_verified"] and row["contracts"] for row in rows):
        notes.append(
            "Where strikes_verified is false, the class lists several expirations and shares one strike list across them; some strikes may have no contract on that date."
        )
    if any(c[f"{side}_contract_id"] and not c[f"{side}_description"] for row in rows for c in row["contracts"] for side in ("call", "put")):
        notes.append("A null description beside a contract id means IBKR's text for that kind of contract has not been verified, so none is given.")
    return " ".join(notes) or None


def _current_note(month: str | None, stopped: str | None) -> str:
    if month:
        return "current_expiration is null: IBKR picks it across every futures month, and only the chosen month was read."
    if stopped:
        return "current_expiration is null: IBKR picks it across every futures month, and the walk stopped."
    return "current_expiration is null: no expiration read is regular, and this tool never points at one that is not (IBKR returns the first expiration here)."


async def option_chains(  # noqa: PLR0913 - the session, the tool's five inputs, the price wait and the time budget
    ib: Any,
    symbol: str,
    month: str | None = None,
    trading_class: str | None = None,
    max_expiries: int = 6,
    strikes_around_atm: int = 10,
    price_wait: float = 4.0,
    budget: float | None = None,
) -> dict[str, Any]:
    """Expirations of a future's or a stock's options, nearest first, with strikes around the underlying price.

    Paper TWS (2026-12-19) lists a futures option chain per futures month: a month's chain holds only
    the options that settle into it, and the front month's can be empty. With month omitted, the chains
    of up to MAX_FUTURES_WALKED months are requested together and the nearest max_expiries listings kept.
    A chain's strike list is shared across its expirations, so each strike in the window is then asked
    for its real contracts (one contract-details request per strike, both rights): those give the call
    and put contract ids and descriptions, strikes with no contract on that date drop out, and the row's
    strikes_verified becomes true. Where those answers are late the listed strikes stay, with null ids
    and descriptions, and strikes_verified is true only when the class lists that one expiry.

    budget is the caller's timeout in seconds. The chain requests stop in time to leave room for the
    price wait and the contract requests, and neither runs past the budget: a slow TWS gives fewer rows,
    no strikes or null ids, with a note, rather than a timeout. With no budget nothing is cut short.

    Each row carries IBKR's expiration id and regular flag (derived by is_regular), and current_expiration
    is picked as IBKR does, across every class read and past the max_expiries cut, but only ever a regular
    one: where IBKR would return a non-regular expiration it is None, with a note. Expiration and contract
    ids are internal identifiers for chaining tool calls, not for display.

    A row stays listed through its expiry date, with days_to_expiry 0, even after that day's last trade
    time: the chain carries no time of day, and reading it would take a contract-details request per expiry.
    """
    _check_count("max_expiries", max_expiries, 1, MAX_EXPIRIES)
    _check_count("strikes_around_atm", strikes_around_atm, 0, MAX_STRIKES_AROUND_ATM)
    loop = asyncio.get_running_loop()
    deadline = None if budget is None else loop.time() + budget - min(budget * BUDGET_SPARE, 1.0)

    def left() -> float:
        return float("inf") if deadline is None else max(deadline - loop.time(), 0.0)

    sym = normalize_symbol(symbol)
    wanted = trading_class.strip().upper() if trading_class else None
    unders = await _underlyings(ib, sym, month)
    chain_wait = None if deadline is None else left() - min(price_wait + ID_WAIT, left() / 2)
    answered = await _chains_in_time(ib, unders, chain_wait)
    listings, walked, stopped, every = _listings(sym, unders, answered, wanted, max_expiries, chain_wait)

    price_wait = min(price_wait, left())
    priced = sorted({x.walk for x in listings})
    prices = dict(zip(priced, await marketdata.prices_within(ib, [walked[w] for w in priced], price_wait), strict=True))

    windows = [strike_window(x.chain.strikes, prices[x.walk], strikes_around_atm) for x in listings]
    id_wait = left()
    flat = await _details_within(ib, [_option_at(x, k) for x, ks in zip(listings, windows, strict=True) for k in ks], None if deadline is None else id_wait)
    rows: list[dict[str, Any]] = []
    unanswered: list[str] = []
    for x, ks in zip(listings, windows, strict=True):
        details, flat = flat[: len(ks)], flat[len(ks) :]
        strikes = [row for k, d in zip(ks, details, strict=True) if (row := _contract_row(x, k, d)) is not None]
        complete = bool(ks) and all(d is not None for d in details)
        if ks and not complete:
            unanswered.append(f"{x.chain.tradingClass} {x.expiry}")
        rows.append(
            {
                "id": expiration_id(x),
                "date": x.expiry,
                "trading_class": x.chain.tradingClass,
                "regular": _regular(x),
                "days_to_expiry": (datetime.strptime(x.expiry[:8], "%Y%m%d").date() - today()).days,
                "multiplier": _as_float(x.chain.multiplier),
                "underlying": _name(x.underlying),
                "underlying_price": prices[x.walk],
                "strikes_verified": complete or len(set(x.chain.expirations)) == 1,
                "contracts": strikes,
            }
        )
    first = listings[0]
    result: dict[str, Any] = {
        "symbol": sym,
        "sec_type": "FOP" if first.underlying.secType == "FUT" else "OPT",
        "exchange": first.chain.exchange,
        "current_exchange": first.chain.exchange,
        "currency": first.underlying.currency,
        "expirations": rows,
        "current_expiration": _current_expiration(every, month is None and stopped is None),
    }
    current_note = None if result["current_expiration"] else _current_note(month, stopped)
    note = " ".join(
        n for n in (_chain_note([_name(walked[w]) for w in priced if prices[w] is None], price_wait, rows, stopped, unanswered, id_wait), current_note) if n
    )
    if note:
        result["note"] = note
    return result
