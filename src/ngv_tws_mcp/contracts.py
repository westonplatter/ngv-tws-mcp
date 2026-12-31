"""Futures table, month parsing and contract resolution.

Adding a futures root is one line in FUTURES_EXCHANGES. Multipliers always come
from TWS (contract details or option chains), never from this module.
"""

import asyncio
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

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
# rights). On paper TWS (2026-12-19) one took about 0.06 s alone, but through the tool, 16 in flight, they were
# answered at about 20 a second (AAPL: some 280 in 13.6 s; NVDA's default call 8 to 10 s); a whole expiry in one
# request took about 5 s, every time. The chain wait leaves at least ID_WAIT seconds for them, and at most
# IDS_IN_FLIGHT go out at once, so a request cut off by the time budget leaves few behind it. With less than
# ID_FLOOR seconds left none is sent: the answers could not arrive in time.
ID_WAIT = 4.0
IDS_IN_FLIGHT = 16
ID_FLOOR = 0.2
# TWS's "No security definition has been found for the request": the one refusal that means no contract there.
NO_DEFINITION = 200
MAX_EXPIRIES = 50
MAX_STRIKES_AROUND_ATM = 100
# The most option contracts get_option_quotes takes in one call, strikes times rights (Weston, 2026-12-31). Each is
# one streaming line for a few seconds; on paper TWS forty had their model Greeks 2.75 to 3.1 s after the request.
MAX_QUOTED = 40
RIGHTS: dict[str, tuple[str, ...]] = {"C": ("C",), "CALL": ("C",), "P": ("P",), "PUT": ("P",), "BOTH": ("C", "P")}
# When TWS sends an option no last trade time: 16:00 New York on the expiry date, and the result says approximate.
FALLBACK_CLOSE = (time(16, 0), "America/New_York")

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


@dataclass(frozen=True)
class _Listing:
    """One expiration of one option trading class, on one underlying."""

    expiry: str
    walk: int  # position of its underlying in the futures walk; 0 for a stock
    chain: OptionChain
    underlying: Contract
    magnifier: int = 1  # the underlying's priceMagnifier: chain strikes are this many times IBKR's (ZC: cents, 100)


def strike_text(strike: float) -> str:
    """A strike as the hosted IBKR connector writes it: a string with no trailing zeros (6800, 55.5, 70.75)."""
    return f"{strike:.10f}".rstrip("0").rstrip(".")


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_RIGHTS = {"C": "Call", "P": "Put"}


def option_description(d: ContractDetails) -> str | None:
    """An option's description in the hosted IBKR connector's text, built from its TWS contract details; None where unverified.

    The strike in the text is in the chain's units: the contract's strike times its priceMagnifier (ZC's 4.42 with
    magnifier 100 reads 442, as the chain lists it: "ZC (5HC) Dec31'26 442 Call Fut.Option(5000) @CBOT").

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
    strike = strike_text(round(c.strike * (d.priceMagnifier or 1), 8))
    if c.secType == "FOP" and multiplier is not None:
        cm = d.contractMonth or expiry[:6]
        when = f"{month}{day}'{year}" if cm == expiry[:6] else f"{_MONTHS[int(cm[4:6]) - 1]}'{cm[2:4]}"
        size = "" if multiplier == 100 else f"({strike_text(multiplier)})"
        return f"{c.symbol} ({c.tradingClass}) {when} {strike} {right} Fut.Option{size} @{c.exchange}"
    if c.secType == "OPT" and multiplier == 100:
        name = c.symbol if c.tradingClass in ("", c.symbol) else f"{c.symbol} ({c.tradingClass})"
        return f"{name} {month.upper()} {day} '{year} {strike} {right}"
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


def _order(x: _Listing) -> tuple[str, bool, str, int]:
    """IBKR's order: by date; on a shared date the regular class first, then by class name as a plain string.

    Seen on the connector: NVDA's Jan 15 lists NVDA (regular) before 2NVDA, its Jan 8 2NVDA before NVDA (neither
    regular); ZC's Dec 24 OCD before OZC (both regular), Dec 31 5HC before CN1. The walk breaks any further tie.
    """
    return (x.expiry, not _regular(x), x.chain.tradingClass, x.walk)


def expiration_id(x: _Listing) -> str:
    """IBKR's expiration id: underlying conId@exchange/sec type/option exchange/date/class/regular (1 or 0).

    Composed as the hosted connector writes it; the underlying is the future, or stock, whose chain lists the
    date. Like the contract ids, it is for chaining tool calls, never for display, and never goes in a note.
    """
    return f"{x.underlying.conId}@{x.chain.exchange}/{_sec_type(x)}/{x.chain.exchange}/{x.expiry[:8]}/{x.chain.tradingClass}/{int(_regular(x))}"


def _current_expiration(every: list[_Listing], nearest_read: bool, all_read: bool) -> str | None:
    """The connector's current_expiration: the first regular expiration's id, else (none regular) the first one's.

    The connector picks it from every class and every futures month, whatever the filters, in its own order
    (_order), so every holds all the listings read, of any class. The first regular one needs the nearest
    months read without a gap (nearest_read). When more months are listed than walked, it rests on the
    assumption that no unread month lists an earlier regular expiry; ZC shows a later future can list an
    earlier date, so this can be wrong (see docs/tws-findings.md). The fallback makes no such assumption:
    with none regular, the first expiration counts only when every month was read (all_read). Otherwise None.
    """
    if not nearest_read or not every:
        return None
    ordered = sorted(every, key=_order)
    first = next((x for x in ordered if _regular(x)), ordered[0] if all_read else None)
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


async def _underlyings(ib: Any, sym: str, month: str | None) -> tuple[list[ContractDetails], bool]:
    """The stock, the chosen futures month, or (month omitted) the futures months to walk, nearest first.

    The flag says whether these are every underlying the root's options can settle into.
    """
    if detect_sec_type(sym) != "FUT":
        return [await resolve_underlying(ib, sym)], True
    months = await futures_details(ib, sym)
    if month:
        return [pick_month(months, sym, month)], False
    pool = [d for d in months if d.contract and d.contract.tradingClass == sym] or months
    return pool[:MAX_FUTURES_WALKED], len(pool) <= MAX_FUTURES_WALKED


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
    magnifiers: list[int],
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
    for walk, (under, magnifier, chains) in enumerate(zip(unders, magnifiers, answered, strict=True)):
        if chains is None:
            stopped = _stopped(under, chain_wait)
            break
        walked.append(under)
        for chain in chains:
            seen.add(chain.tradingClass)
            mine = [_Listing(e, walk, chain, under, magnifier) for e in chain.expirations if e >= cutoff]
            every += mine
            if wanted is None or chain.tradingClass == wanted:
                listings += mine
    if not listings:
        raise ContractError(_no_listings(sym, walked, wanted, seen, stopped))
    return sorted(listings, key=_order)[:max_expiries], walked, stopped, every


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


def option_for(under: Contract, expiry: str, strike: float, right: str = "", exchange: str | None = None, trading_class: str = "") -> Contract:  # noqa: PLR0913 - one argument per contract field
    """One option on a future (FOP) or a stock (OPT), as a request to TWS.

    strike is in the chain's units, the ones TWS must be asked in (ZC: 442, not IBKR's 4.42). An empty right
    asks for the call and the put, an empty trading_class for every class listing that date. exchange defaults
    to the future's own, or SMART for a stock. The multiplier is left for TWS to fill in.
    """
    fut = under.secType == "FUT"
    kind = FuturesOption if fut else Option
    return kind(under.symbol, expiry, strike, right, exchange or (under.exchange if fut else "SMART"), currency=under.currency, tradingClass=trading_class)


def _option_at(x: _Listing, strike: float) -> Contract:
    """Both rights of one strike of a listing, as a contract-details request."""
    return option_for(x.underlying, x.expiry, strike, "", x.chain.exchange, x.chain.tradingClass)


def _next_req_id(ib: Any) -> int | None:
    """The reqId ib_async gives the next request, or None if it cannot be read.

    Contract details carry no reqId, so a refusal is matched to its request this way: reqContractDetailsAsync
    takes the id from `client._reqIdSeq` before it returns (ib_async 3.1.0, pinned in uv.lock; a test checks the
    attribute). Without it an empty answer cannot be told from a refusal and counts as unanswered.
    """
    seq = getattr(getattr(ib, "client", None), "_reqIdSeq", None)
    return seq if isinstance(seq, int) else None


async def _details_within(ib: Any, wanted: list[Contract], seconds: float | None) -> tuple[list[list[ContractDetails] | None], dict[int, set[int]]]:
    """Contract details for each request, at most IDS_IN_FLIGHT at once, and the error codes of the refused ones.

    None for each request not answered within seconds. With RaiseRequestErrors off, ib_async settles a refused
    request with an empty list whatever the code. Errors are matched to requests by reqId, and only NO_DEFINITION
    (or an empty answer with no error) means no contract there. Any other refusal is None too, and its codes are
    returned by request index. With less than ID_FLOOR seconds nothing is sent.
    """
    answers: list[list[ContractDetails] | None] = [None] * len(wanted)
    req_ids: list[int | None] = [None] * len(wanted)
    errors: dict[int, set[int]] = {}
    queue = iter(enumerate(wanted))

    def on_error(req_id: int, code: int, _message: str, _about: Contract | None) -> None:
        errors.setdefault(req_id, set()).add(code)

    async def worker() -> None:
        for i, contract in queue:
            req_ids[i] = _next_req_id(ib)
            answers[i] = list(await ib.reqContractDetailsAsync(contract))

    if seconds is not None and seconds < ID_FLOOR:
        return answers, {}
    workers = [asyncio.ensure_future(worker()) for _ in range(min(IDS_IN_FLIGHT, len(wanted)))]
    if workers:
        ib.errorEvent += on_error
        try:
            done, _ = await asyncio.wait(workers, timeout=seconds)
        finally:
            ib.errorEvent -= on_error
            for w in workers:
                if not w.done():
                    w.cancel()
        for w in done:
            w.result()  # a worker that failed raises here
    return answers, _refusals(answers, req_ids, errors)


def _refusals(answers: list[list[ContractDetails] | None], req_ids: list[int | None], errors: dict[int, set[int]]) -> dict[int, set[int]]:
    """Turn each empty answer that is not a NO_DEFINITION into None, and return its error codes by request index."""
    refused: dict[int, set[int]] = {}
    for i, answer in enumerate(answers):
        req_id = req_ids[i]
        codes = None if req_id is None else errors.get(req_id, set())
        if answer == [] and (codes is None or (codes and NO_DEFINITION not in codes)):
            answers[i], refused[i] = None, codes or set()
    return refused


def _one(matches: list[ContractDetails], strike: float, multiplier: str) -> ContractDetails | None:
    """The contract for one right: the only match, or of several the one whose strike (in chain units) and multiplier
    are the ones asked for, when exactly one is. None rather than a guess."""
    if len(matches) <= 1:
        return matches[0] if matches else None
    exact = [
        d
        for d in matches
        if d.contract
        and abs(d.contract.strike * (d.priceMagnifier or 1) - strike) <= 1e-9 * max(abs(strike), 1.0)
        and _as_float(d.contract.multiplier) == _as_float(multiplier)
    ]
    return exact[0] if len(exact) == 1 else None


def _contract_row(x: _Listing, strike: float, details: list[ContractDetails] | None) -> tuple[dict[str, Any] | None, list[str]]:
    """One strike in IBKR's contracts[] shape, and the sides left null because several contracts matched.

    The row is None when TWS answered with no contract at that strike on that date. details None means TWS did not
    answer (late, or refused): the listed strike stays, with null ids and descriptions. strike is in the chain's
    units; the row's strike is IBKR's, the chain's divided by the underlying's price magnifier (ZC: 442 is "4.42").
    """
    row: dict[str, Any] = {"strike": strike_text(round(strike / x.magnifier, 8))}
    found: dict[str, list[ContractDetails]] = {"C": [], "P": []}
    for d in details or []:
        c = d.contract
        if c and c.right in found and c.lastTradeDateOrContractMonth[:8] == x.expiry[:8] and c.tradingClass == x.chain.tradingClass:
            found[c.right].append(d)
    if details is not None and not (found["C"] or found["P"]):
        return None, []
    ambiguous: list[str] = []
    for right, side in (("C", "call"), ("P", "put")):
        only = _one(found[right], strike, x.chain.multiplier)
        if only is None and found[right]:
            ambiguous.append(f"{x.chain.tradingClass} {x.expiry} {row['strike']} {side}")
        row[f"{side}_contract_id"] = only.contract.conId if only and only.contract else None
        row[f"{side}_description"] = option_description(only) if only else None
    return row, ambiguous


def option_expiry(d: ContractDetails) -> tuple[datetime, bool]:
    """When an option stops trading, and whether TWS gave the time of day.

    Paper TWS (2026-12-19 and 2026-12-31) sends lastTradeTime and timeZoneId on option contract details: 15:00
    US/Central for MES and ES, 14:30 US/Eastern for CL, 16:15 US/Eastern for AAPL. Without a usable time or zone
    the moment is FALLBACK_CLOSE on the expiry date and the flag is False.
    """
    c = d.contract
    assert c is not None  # nosec B101 — narrows the type for TWS details, which always carry a contract
    day = datetime.strptime(c.lastTradeDateOrContractMonth[:8], "%Y%m%d").date()
    try:
        return datetime.combine(day, time.fromisoformat(d.lastTradeTime), ZoneInfo(d.timeZoneId)), True
    except (ValueError, KeyError, TypeError):  # no time, no zone, or one zoneinfo does not know
        return datetime.combine(day, FALLBACK_CLOSE[0], ZoneInfo(FALLBACK_CLOSE[1])), False


def parse_expiry(text: str) -> str:
    """An option expiry as YYYYMMDD, from 20270115 (the chain's date) or 2027-01-15."""
    digits = str(text).strip().replace("-", "")
    try:
        if len(digits) != 8:
            raise ValueError(text)
        return datetime.strptime(digits, "%Y%m%d").strftime("%Y%m%d")
    except ValueError:
        raise ContractError(f"Cannot read expiry {text!r}. Use the date get_option_chain lists, such as 20270115.") from None


def parse_strikes(strikes: Any) -> list[float]:
    """The strikes asked for, as numbers, ascending and without repeats. Takes numbers or the chain's strings."""
    if isinstance(strikes, (str, int, float)):
        strikes = [strikes]
    try:
        values = sorted({float(k) for k in strikes})
    except (TypeError, ValueError):
        raise ContractError(f"Cannot read strikes {strikes!r}. Give a list of numbers, such as [7350, 7375].") from None
    if not values or any(k <= 0 or k != k or k == float("inf") for k in values):
        raise ContractError("Give at least one strike, each a positive number, from the ones get_option_chain lists.")
    return values


def parse_right(right: str | None) -> tuple[str, ...]:
    """("C",), ("P",) or both, from C, P, call, put or both (the default)."""
    key = (right or "both").strip().upper()
    if key not in RIGHTS:
        raise ContractError(f"right must be C, P or both, not {right!r}.")
    return RIGHTS[key]


@dataclass(frozen=True)
class OptionSet:
    """What one get_option_quotes request resolved to: the contracts TWS has, and the ones it does not."""

    found: list[ContractDetails]  # by class, then strike, calls before puts; or in the order the ids were given
    underlyings: dict[int, Contract]  # by an option's underConId: the future or stock it settles into, where TWS lists it
    skipped: list[dict[str, Any]]  # what was asked for and not found (strike and right, or contract_id), with the reason


@dataclass
class _Picked:
    """The contracts kept so far, the ones dropped, and why nothing may be left."""

    found: list[ContractDetails]
    skipped: list[dict[str, Any]]
    late: bool = False
    codes: tuple[int, ...] = ()


def _skip(picked: _Picked, strike: float, rights: tuple[str, ...], reason: str) -> None:
    picked.skipped += [{"strike": strike_text(strike), "right": right, "reason": reason} for right in rights]


async def _option_root(ib: Any, sym: str, month: str | None) -> tuple[Contract, int, list[ContractDetails], ContractDetails | None]:
    """A contract to build option requests on, its price magnifier, the root's futures months, and the month asked for."""
    if detect_sec_type(sym) != "FUT":
        details = await resolve_underlying(ib, sym)
        assert details.contract is not None  # nosec B101 — narrows the type; resolve_underlying returns a contract
        return details.contract, int(details.priceMagnifier or 1), [], None
    months = await futures_details(ib, sym)
    chosen = pick_month(months, sym, month) if month else None
    first = chosen or ([d for d in months if d.contract and d.contract.tradingClass == sym] or months)[0]
    assert first.contract is not None  # nosec B101 — narrows the type; futures_details keeps only rows with a contract
    return first.contract, int(first.priceMagnifier or 1), months, chosen


def _is_option(d: ContractDetails, expiry: str, month: ContractDetails | None) -> bool:
    """Whether TWS's answer is an option of that date and, when a futures month was asked for, one that settles into it."""
    c = d.contract
    if c is None or c.right not in ("C", "P") or c.lastTradeDateOrContractMonth[:8] != expiry:
        return False
    return month is None or month.contract is None or d.underConId == month.contract.conId


def _pick_strike(picked: _Picked, strike: float, rights: tuple[str, ...], rows: list[ContractDetails]) -> None:
    """Keep the one contract per right and class at a strike. Every class listing it is kept; several in one class are skipped."""
    for right in rights:
        side = [d for d in rows if d.contract and d.contract.right == right]
        if not side:
            _skip(picked, strike, (right,), "TWS lists no contract at that strike on that date.")
        for tc in sorted({d.contract.tradingClass for d in side if d.contract}):
            same = [d for d in side if d.contract and d.contract.tradingClass == tc]
            if len(same) > 1:
                _skip(picked, strike, (right,), f"TWS lists several contracts at that strike and date in class {tc}; none is chosen for you.")
            else:
                picked.found += same


def _nothing_found(sym: str, expiry: str, wanted: str, month: ContractDetails | None, picked: _Picked, seconds: float | None) -> str:
    what = f"{sym} {wanted} options".replace("  ", " ")
    if picked.late:
        return f"TWS did not send the {what} expiring {expiry} within {round(seconds or 0, 2):g} seconds. Try again, or ask for fewer strikes."
    if picked.codes:
        return f"TWS refused the requests for {what} expiring {expiry} (error {', '.join(str(c) for c in picked.codes)})."
    strikes = ", ".join(dict.fromkeys(row["strike"] for row in picked.skipped))
    on = f" that settle into {_name(month.contract)}" if month and month.contract else ""
    return f"TWS lists no {what} expiring {expiry}{on} at strike {strikes}. Use get_option_chain for the expirations and strikes it does list."


def _too_many(found: list[ContractDetails]) -> str:
    classes = sorted({d.contract.tradingClass for d in found if d.contract})
    return (
        f"That is {len(found)} contracts across the option classes {', '.join(classes)}; one call quotes at most {MAX_QUOTED}. "
        "Pass trading_class, or ask for fewer strikes or one right."
    )


async def resolve_options(  # noqa: PLR0913 - the session, the tool's six inputs and the time allowed
    ib: Any,
    symbol: str,
    expiry: str,
    strikes: Any,
    right: str | None = "both",
    month: str | None = None,
    trading_class: str | None = None,
    seconds: float | None = None,
) -> OptionSet:
    """The option contracts for chosen strikes of one expiry, checked against TWS, for get_option_quotes.

    strikes are the ones get_option_chain returns: IBKR's units, which for a root with a price magnifier are
    the chain's divided by it (ZC 4.42; TWS is asked 442). One contract-details request goes out per strike,
    for both rights or the one asked for. A strike TWS answers with no contract (error 200), or does not
    answer within seconds, or refuses, is named in skipped and never fails the call; the call fails, with a
    readable message, only when nothing is left to quote, or more than MAX_QUOTED contracts are asked for.

    month keeps only the options that settle into that future. With no trading_class, a date that more than
    one class lists (CL's LO and XL2 on one day) returns the contracts of every class, each counted against
    MAX_QUOTED.
    """
    sym = normalize_symbol(symbol)
    rights, date_, ks = parse_right(right), parse_expiry(expiry), parse_strikes(strikes)
    if len(ks) * len(rights) > MAX_QUOTED:
        raise ContractError(
            f"{len(ks)} strikes of {'calls and puts' if len(rights) > 1 else 'one right'} is {len(ks) * len(rights)} contracts; "
            f"one call quotes at most {MAX_QUOTED}. Ask for fewer strikes, or one right."
        )
    wanted = trading_class.strip().upper() if trading_class else ""
    root, magnifier, months, chosen = await _option_root(ib, sym, month)
    asks = [option_for(root, date_, round(k * magnifier, 8), rights[0] if len(rights) == 1 else "", trading_class=wanted) for k in ks]
    answers, refused = await _details_within(ib, asks, seconds)
    picked = _Picked([], [], codes=tuple(sorted({code for codes in refused.values() for code in codes})))
    for i, (k, rows) in enumerate(zip(ks, answers, strict=True)):
        if rows is None and i in refused:
            _skip(picked, k, rights, f"TWS refused the request for this strike (error {', '.join(str(c) for c in sorted(refused[i])) or 'no code'}).")
        elif rows is None:
            picked.late = True
            _skip(picked, k, rights, "TWS did not answer for this strike in time.")
        else:
            _pick_strike(picked, k, rights, [d for d in rows if _is_option(d, date_, chosen)])
    if not picked.found:
        raise ContractError(_nothing_found(sym, date_, wanted, chosen, picked, seconds))
    if len(picked.found) > MAX_QUOTED:
        raise ContractError(_too_many(picked.found))
    found = sorted(picked.found, key=lambda d: (d.contract.tradingClass, d.contract.strike, d.contract.right) if d.contract else ("", 0.0, ""))
    return OptionSet(found, _settle_into(root, months, found), picked.skipped)


def _settle_into(root: Contract, months: list[ContractDetails], found: list[ContractDetails]) -> dict[int, Contract]:
    """Each option's underlying by underConId: the futures they settle into (not always the one asked on), or the stock."""
    if root.secType != "FUT":
        return {d.underConId: root for d in found}
    by_id = {d.contract.conId: d.contract for d in months if d.contract}
    return {d.underConId: by_id[d.underConId] for d in found if d.underConId in by_id}


def parse_contract_ids(contract_ids: Any) -> list[int]:
    """The contract ids asked for, as whole numbers, in the order given and without repeats."""
    if isinstance(contract_ids, (str, int)):
        contract_ids = [contract_ids]
    try:
        ids = list(dict.fromkeys(int(str(i).strip()) for i in contract_ids))
    except (TypeError, ValueError):
        raise ContractError("Cannot read contract_ids. Give a list of option contract ids, as get_option_chain returns them.") from None
    if not ids or any(i <= 0 for i in ids):
        raise ContractError("Give at least one contract id, each a positive whole number, as get_option_chain returns them.")
    if len(ids) > MAX_QUOTED:
        raise ContractError(f"{len(ids)} contract ids were given; one call quotes at most {MAX_QUOTED}.")
    return ids


def _id_gap(con_id: int, rows: list[ContractDetails] | None, codes: set[int] | None) -> str | None:
    """Why a contract id cannot be quoted, or None when it is an option. An id that is something else raises."""
    if rows is None and codes is not None:
        return f"TWS refused the request for this contract id (error {', '.join(str(c) for c in sorted(codes)) or 'no code'})."
    if rows is None:
        return "TWS did not answer for this contract id in time."
    c = rows[0].contract if rows else None
    if c is None:
        return "TWS lists no contract with that id."
    if c.secType not in ("OPT", "FOP") or c.right not in ("C", "P"):
        raise ContractError(f"Contract id {con_id} is {_name(c)} ({c.secType}), not an option. Give option contract ids, as get_option_chain returns them.")
    return None


async def resolve_option_ids(ib: Any, contract_ids: Any, seconds: float | None = None) -> OptionSet:
    """The option contracts behind chosen contract ids, and the underlying of each, for get_option_quotes and held positions.

    Paper TWS (2026-12-31): a contract-details request that gives only a conId answers with that one contract,
    for an option, a future and a stock alike, and an id TWS does not know answers with error 200. An option's
    details name its underlying (underConId, underSymbol, underSecType) and carry priceMagnifier.

    The ids may belong to different underlyings and expiries. An id that is not an option (OPT or FOP) fails
    the call, since the caller picked the wrong thing. An id TWS does not know, refuses, or does not answer for
    within seconds is named in skipped; the call fails only when nothing is left. An underlying TWS does not
    send in time is left out of underlyings, and the quotes then rest on TWS's own underlying price.
    """
    ids = parse_contract_ids(contract_ids)
    loop = asyncio.get_running_loop()
    end = None if seconds is None else loop.time() + seconds
    answers, refused = await _details_within(ib, [Contract(conId=i) for i in ids], seconds)
    picked = _Picked([], [], codes=tuple(sorted({code for codes in refused.values() for code in codes})))
    for i, (con_id, rows) in enumerate(zip(ids, answers, strict=True)):
        picked.late = picked.late or (rows is None and i not in refused)
        reason = _id_gap(con_id, rows, refused.get(i))
        if reason is None and rows:
            picked.found.append(rows[0])
        else:
            picked.skipped.append({"contract_id": con_id, "reason": reason})
    if not picked.found:
        if picked.late:
            raise ContractError(f"TWS did not send the contracts for those ids within {round(seconds or 0, 2):g} seconds. Try again.")
        if picked.codes:
            raise ContractError(f"TWS refused the requests for those contract ids (error {', '.join(str(c) for c in picked.codes)}).")
        raise ContractError("TWS lists no contract for any of those ids. Use the contract ids get_option_chain returns.")
    under_ids = list(dict.fromkeys(d.underConId for d in picked.found if d.underConId))
    left = None if end is None else max(end - loop.time(), 0.0)
    unders, _ = await _details_within(ib, [Contract(conId=i) for i in under_ids], left)
    underlyings = {i: rows[0].contract for i, rows in zip(under_ids, unders, strict=True) if rows and rows[0].contract}
    return OptionSet(picked.found, underlyings, picked.skipped)


@dataclass
class _Gaps:
    """What the contract-details fan-out left unsettled, by class and date, for the note."""

    late: list[str]
    refused: list[str]
    codes: set[int]
    ambiguous: list[str]


def _chain_note(  # noqa: PLR0913 - one sentence per thing the caller should know
    unpriced: list[str], price_wait: float, rows: list[dict[str, Any]], stopped: str | None, gaps: _Gaps, id_wait: float
) -> str | None:
    notes = [f"{stopped}, so the walk stopped there; later expirations may be missing."] if stopped else []
    if unpriced:
        notes.append(
            f"TWS sent no price for {', '.join(unpriced)} within {round(price_wait, 2):g} seconds (the market may be closed), "
            "so those expirations list no strikes. The strike window is never centred on a guess."
        )
    if gaps.late:
        notes.append(
            f"TWS did not send every option contract for {', '.join(gaps.late)} within {round(id_wait, 2):g} seconds, "
            "so the strikes it did not answer for are listed ones with null contract ids and descriptions."
        )
    if gaps.refused:
        codes = ", ".join(str(c) for c in sorted(gaps.codes)) or "no code"
        notes.append(
            f"TWS refused some option contract requests for {', '.join(gaps.refused)} (error {codes}), "
            "so those strikes are listed ones with null contract ids and descriptions."
        )
    if gaps.ambiguous:
        notes.append(
            f"TWS sent several contracts for {', '.join(gaps.ambiguous)}, none of them alone the one asked for, so that side is null rather than a guess."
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
    return (
        f"current_expiration is null: no expiration read is regular, and IBKR picks it across every futures month, "
        f"and more than {MAX_FUTURES_WALKED} months are listed."
    )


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
    """Expirations of a future's or a stock's options, in IBKR's order, with strikes around the underlying price.

    Paper TWS (2026-12-19) lists a futures option chain per futures month: a month's chain holds only
    the options that settle into it, and the front month's can be empty. With month omitted, the chains
    of up to MAX_FUTURES_WALKED months are requested together and the nearest max_expiries listings kept,
    ordered as IBKR orders them: by date, then by class name. A chain's strike list is shared across its
    expirations, so each strike in the window is then asked for its real contracts (one contract-details
    request per strike, both rights): those give the call and put contract ids and descriptions, strikes
    with no contract on that date drop out, and the row's strikes_verified becomes true. Where those
    answers are late or refused the listed strikes stay, with null ids and descriptions, and
    strikes_verified is true only when the class lists that one expiry.

    The window is centred in the chain's units, which are the underlying price's; each row's strike is
    IBKR's, the chain's divided by the underlying's price magnifier from TWS (ZC's chain lists cents).

    budget is the caller's timeout in seconds. The chain requests stop in time to leave room for the
    price wait and the contract requests, and neither runs past the budget: a slow TWS gives fewer rows,
    no strikes or null ids, with a note, rather than a timeout. With no budget nothing is cut short.

    Each row carries IBKR's expiration id and regular flag (derived by is_regular). current_expiration is
    picked as IBKR does, across every class read and past the max_expiries cut: the first regular
    expiration, else the first expiration. It is None, with a note, where the months read cannot settle
    it: a month given, a stopped walk, or none regular when the walk did not reach every month.
    Expiration and contract ids are internal identifiers for chaining tool calls, not for display.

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
    under_details, all_months = await _underlyings(ib, sym, month)
    under_details = [d for d in under_details if d.contract]
    unders = [d.contract for d in under_details if d.contract]
    chain_wait = None if deadline is None else left() - min(price_wait + ID_WAIT, left() / 2)
    answered = await _chains_in_time(ib, unders, chain_wait)
    magnifiers = [int(d.priceMagnifier or 1) for d in under_details]
    listings, walked, stopped, every = _listings(sym, unders, magnifiers, answered, wanted, max_expiries, chain_wait)

    price_wait = min(price_wait, left())
    priced = sorted({x.walk for x in listings})
    prices = dict(zip(priced, await marketdata.prices_within(ib, [walked[w] for w in priced], price_wait), strict=True))

    windows = [strike_window(x.chain.strikes, prices[x.walk], strikes_around_atm) for x in listings]
    id_wait = left()
    flat, refused = await _details_within(
        ib, [_option_at(x, k) for x, ks in zip(listings, windows, strict=True) for k in ks], None if deadline is None else id_wait
    )
    rows: list[dict[str, Any]] = []
    gaps = _Gaps([], [], set(), [])
    start = 0
    for x, ks in zip(listings, windows, strict=True):
        details = flat[start : start + len(ks)]
        mine = [refused[i] for i in range(start, start + len(ks)) if i in refused]
        start += len(ks)
        strikes: list[dict[str, Any]] = []
        for k, d in zip(ks, details, strict=True):
            row, ambiguous = _contract_row(x, k, d)
            gaps.ambiguous += ambiguous
            if row is not None:
                strikes.append(row)
        complete = bool(ks) and all(d is not None for d in details)
        where = f"{x.chain.tradingClass} {x.expiry}"
        if mine:
            gaps.refused.append(where)
            gaps.codes.update(*mine)
        if ks and sum(d is None for d in details) > len(mine):
            gaps.late.append(where)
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
        "current_expiration": _current_expiration(every, month is None and stopped is None, all_months and stopped is None),
    }
    current_note = None if result["current_expiration"] else _current_note(month, stopped)
    note = " ".join(
        n for n in (_chain_note([_name(walked[w]) for w in priced if prices[w] is None], price_wait, rows, stopped, gaps, id_wait), current_note) if n
    )
    if note:
        result["note"] = note
    return result
