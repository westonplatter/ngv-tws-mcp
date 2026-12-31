"""Fake TWS: records how it is called and returns canned, anonymized data."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from ib_async import AccountValue, BarData, BarDataList, Contract, ContractDetails, Ticker
from ib_async.objects import OptionChain, OptionComputation

ACCOUNT = "U1234567"


def _steps(low: float, high: float, step: float) -> list[float]:
    return [round(low + i * step, 4) for i in range(round((high - low) / step) + 1)]


def _chain(exch: str, under: int, tc: str, mult: str, exps: list[str], strikes: list[float]) -> OptionChain:
    return OptionChain(exchange=exch, underlyingConId=under, tradingClass=tc, multiplier=mult, expirations=exps, strikes=strikes)


# Option chains keyed by the underlying's conId, in the shapes paper TWS sent on 2026-12-19:
# one chain per trading class; a futures month's chain holds only the options that settle into
# it, and a front month near its end can have none (CLF7 here); a class may list several
# expirations over one shared strike list; a stock's chain repeats per exchange. MES has no class
# named MES: the third-Friday expiry is MS3E on the next future, as March's was MS3E on MESM7.
# Neighbouring months can share a date (CLG7's LO and CLH7's XL2 both on Jan 14). Strikes are
# made up; the conIds are the anonymized ones in CONTRACT_DETAILS.
# ZC (paper TWS, 2026-12-19): the future's priceMagnifier is 100, so its chains list strikes in cents (442) and its
# prices come in cents (close 441.5), while an option's details give strike 4.42 with priceMagnifier 100. Two
# classes share a date on different futures, and IBKR orders them by class name: Dec 24 lists OCD (on the later
# ZCZ7) before OZC (ZCH7), and Jan 8 CN2 (ZCZ7) before ZC2 (ZCH7). ZC's conIds continue the series at run time.
_MES = _steps(6800, 7600, 25)
_CL = _steps(50, 65, 0.5)
_AAPL = _steps(300, 400, 2.5)
_ZC = _steps(400, 480, 5)
ZCH7, ZCZ7 = 400000001 + 60, 400000001 + 61
CHAINS: dict[int, list[OptionChain]] = {
    400000002: [  # MESZ6
        _chain("CME", 400000002, "MS2E", "5", ["20261211"], _MES),
        _chain("CME", 400000002, "MS2A", "5", ["20261214"], _MES[8:-8]),
    ],
    400000003: [  # MESH7
        _chain("CME", 400000003, "MS4E", "5", ["20261224", "20270122"], _MES),
        _chain("CME", 400000003, "MS3E", "5", ["20270219", "20261218", "20270115"], _MES),
    ],
    400000006: [],  # CLF7: no options left
    400000007: [  # CLG7
        _chain("NYMEX", 400000007, "LO", "1000", ["20270114"], _CL),
        _chain("NYMEX", 400000007, "LO2", "1000", ["20270108"], _CL),
    ],
    400000011: [  # CLH7
        _chain("NYMEX", 400000011, "LO", "1000", ["20270217"], _CL),
        _chain("NYMEX", 400000011, "XL2", "1000", ["20270114"], _CL),
    ],
    345678901: [  # AAPL: the same chain on every exchange
        _chain(exch, 345678901, "AAPL", "100", ["20261211", "20261218", "20261224", "20270115"], _AAPL) for exch in ("CBOE", "SMART", "ISE")
    ],
    ZCH7: [
        _chain("CBOT", ZCH7, "OZC", "5000", ["20261224", "20270122"], _ZC),
        _chain("CBOT", ZCH7, "ZC2", "5000", ["20270108"], _ZC),
    ],
    ZCZ7: [
        _chain("CBOT", ZCZ7, "OCD", "5000", ["20261224"], _ZC),
        _chain("CBOT", ZCZ7, "CN2", "5000", ["20270108"], _ZC),
    ],
}


# Option contract details, in the shape paper TWS sent on 2026-12-19: a request with a strike and no right
# answers with the call and the put; a strike with no contract that date answers with none (error 200 on
# TWS). The contract month is the expiry month, except for classes such as CL's LO, whose month is the
# future's (Jan 14 expiry, 202702). The multiplier is the chain's. Where a class lists several expirations,
# not every listed strike is real on each: AAPL's Dec 11 has whole fives only, and MS2E's 7200 has a call only.
CONTRACT_MONTHS: dict[tuple[str, str], str] = {("LO", "20270114"): "202702", ("LO", "20270217"): "202703", ("OZC", "20261224"): "202703"}
REAL_STRIKES: dict[tuple[str, str], set[float]] = {("AAPL", "20261211"): {k for k in _AAPL if k % 5 == 0}}
ONE_SIDED: dict[tuple[str, str, float], str] = {("MS2E", "20261211", 7200.0): "C"}
# Option conIds are handed out at run time, one per (class, expiry, strike, right), continuing the anonymized
# series 100 past its first value; no literal beyond the scanner's allowlist is needed.
OPTION_IDS: dict[tuple[str, str, float, str], int] = {}
# Every option's details by conId, as handed out, so a contract-details request that gives only a conId can answer.
OPTIONS_BY_ID: dict[int, ContractDetails] = {}


def option_con_id(tc: str, expiry: str, strike: float, right: str) -> int:
    return OPTION_IDS.setdefault((tc, expiry, strike, right), 400000001 + 100 + len(OPTION_IDS))


def _underlying(con_id: int) -> ContractDetails | None:
    return next((d for rows in CONTRACT_DETAILS.values() for d in rows if d.contract and d.contract.conId == con_id), None)


# An option's last trade time and time zone, by exchange, as paper TWS sent them (2026-12-19 and 2026-12-31): MES and
# ES 15:00 US/Central, CL 14:30 US/Eastern, AAPL 16:15 US/Eastern. CBOT was not looked at, so ZC carries none here.
EXPIRY_TIMES: dict[str, tuple[str, str]] = {"CME": ("15:00:00", "US/Central"), "NYMEX": ("14:30:00", "US/Eastern"), "SMART": ("16:15:00", "US/Eastern")}


def option_details(wanted: Contract) -> list[ContractDetails]:
    """The option contracts at one (expiry, strike), from the chains above; of every class listing it when none is named."""
    tc, expiry, strike = wanted.tradingClass, wanted.lastTradeDateOrContractMonth, wanted.strike
    found: list[ContractDetails] = []
    for chains in CHAINS.values():
        for ch in chains:
            if tc not in ("", ch.tradingClass) or ch.exchange != wanted.exchange or expiry not in ch.expirations:
                continue
            if strike not in ch.strikes or strike not in REAL_STRIKES.get((ch.tradingClass, expiry), {strike}):
                continue
            under = _underlying(ch.underlyingConId)
            rights = ONE_SIDED.get((ch.tradingClass, expiry, strike), "CP")
            found += [_option(wanted, ch.multiplier, right, under, tc=ch.tradingClass) for right in rights if wanted.right in ("", right)]
    return found


def _option(wanted: Contract, mult: str, right: str, under: ContractDetails | None, tag: str = "", tc: str = "") -> ContractDetails:  # noqa: PLR0913 - one argument per thing that varies
    """One option's details. The strike is asked for in chain units and answered in IBKR's (divided by the magnifier)."""
    tc, expiry = tc or wanted.tradingClass, wanted.lastTradeDateOrContractMonth
    magnifier = (under.priceMagnifier if under else 0) or 1
    c = Contract(
        secType=wanted.secType,
        symbol=wanted.symbol,
        lastTradeDateOrContractMonth=expiry,
        strike=wanted.strike / magnifier,
        right=right,
        multiplier=mult,
        exchange=wanted.exchange,
        currency="USD",
        localSymbol=f"{tc} {expiry} {right}{wanted.strike:g}",
        tradingClass=tc,
        conId=option_con_id(tc, expiry, wanted.strike, right + tag),
    )
    month = CONTRACT_MONTHS.get((tc, expiry), expiry[:6])
    uc = under.contract if under else None
    at, zone = EXPIRY_TIMES.get(wanted.exchange, ("", ""))
    details = ContractDetails(
        contract=c,
        contractMonth=month,
        underConId=uc.conId if uc else 0,
        underSymbol=uc.localSymbol if uc else "",
        underSecType=uc.secType if uc else "",
        priceMagnifier=magnifier if under else 0,
        lastTradeTime=at,
        timeZoneId=zone,
    )
    OPTIONS_BY_ID[c.conId] = details
    return details


def extra_options(wanted: Contract, extras: list[tuple[str, str]]) -> list[ContractDetails]:
    """More contracts at one (class, expiry, strike), one per (right, multiplier): an adjusted option, or a duplicate."""
    listed = (ch for chains in CHAINS.values() for ch in chains if wanted.tradingClass in ("", ch.tradingClass))
    chain = next(
        (ch for ch in listed if wanted.tradingClass or (ch.exchange == wanted.exchange and wanted.lastTradeDateOrContractMonth in ch.expirations)), None
    )
    under = _underlying(chain.underlyingConId) if chain else None
    tc = chain.tradingClass if chain else ""
    return [_option(wanted, mult, right, under, tag=f"x{mult}", tc=tc) for right, mult in extras if wanted.right in ("", right)]


def _fut(  # noqa: PLR0913 - one argument per contract field
    sym: str, exch: str, local: str, month: str, last: str, mult: str, con_id: int, tc: str | None = None, magnifier: int = 1
) -> ContractDetails:
    c = Contract(secType="FUT", symbol=sym, exchange=exch, localSymbol=local, lastTradeDateOrContractMonth=last, multiplier=mult, currency="USD", conId=con_id)
    c.tradingClass = tc or sym
    return ContractDetails(contract=c, contractMonth=month, longName=f"{sym} future", priceMagnifier=magnifier)


def _cl(local: str, month: str, last: str, con_id: int) -> ContractDetails:
    """A CL month with a session schedule in the shape paper TWS sent on 2026-12-19; the times are made up."""
    details = _fut("CL", "NYMEX", local, month, last, "1000", con_id)
    details.timeZoneId = "US/Eastern"
    details.liquidHours = "20250113:0900-20250113:1400;20250114:0900-20250114:1400;20250118:CLOSED"
    details.tradingHours = "20250112:1800-20250113:1700;20250113:1800-20250114:1700;20250118:CLOSED"
    return details


def _stk(sym: str, exch: str, prim: str, cur: str, con_id: int) -> ContractDetails:
    c = Contract(secType="STK", symbol=sym, exchange=exch, primaryExchange=prim, currency=cur, localSymbol=sym, tradingClass=sym, conId=con_id)
    return ContractDetails(contract=c, longName=f"{sym} stock")


# Canned contract details keyed by (secType, symbol, exchange). Dates are fixed so tests
# pass "today" explicitly; conIds are anonymized. Order is deliberately unsorted, like TWS.
CONTRACT_DETAILS: dict[tuple[str, str, str], list[ContractDetails]] = {
    ("FUT", "MES", "CME"): [
        _fut("MES", "CME", "MESH7", "202703", "20270319", "5", 400000003),
        _fut("MES", "CME", "MESZ6", "202612", "20261218", "5", 400000002),
        _fut("MES", "CME", "MESU6", "202609", "20260918", "5", 400000001),  # expired relative to TODAY
    ],
    ("FUT", "ES", "CME"): [
        _fut("ES", "CME", "ESH7", "202703", "20270319", "50", 400000005),
        _fut("ES", "CME", "ESZ6", "202612", "20261218", "50", 400000004),
    ],
    ("FUT", "CL", "NYMEX"): [
        _cl("CLH7", "202703", "20270222", 400000011),
        _cl("CLG7", "202702", "20270120", 400000007),
        _cl("CLF7", "202701", "20261221", 400000006),
    ],
    ("FUT", "ZC", "CBOT"): [
        _fut("ZC", "CBOT", "ZCZ7", "202712", "20271214", "5000", ZCZ7, magnifier=100),
        _fut("ZC", "CBOT", "ZCH7", "202703", "20270312", "5000", ZCH7, magnifier=100),
    ],
    ("FUT", "NG", "NYMEX"): [_fut("NG", "NYMEX", "NGF27", "202701", "20261228", "10000", 400000008)],
    ("FUT", "SI", "COMEX"): [
        _fut("SI", "COMEX", "SILZ6", "202612", "20261229", "1000", 400000010, tc="SIL"),
        _fut("SI", "COMEX", "SIZ6", "202612", "20261229", "5000", 400000009),
    ],
    ("FUT", "EUR", "CME"): [_fut("EUR", "CME", "6EZ6", "202612", "20261214", "125000", 123456789, tc="6E")],
    ("FUT", "XYZ", "CME"): [_fut("XYZ", "CME", "XYZZ6", "202612", "20261218", "10", 234567890)],
    ("STK", "AAPL", "SMART"): [_stk("AAPL", "SMART", "NASDAQ", "USD", 345678901)],
    ("STK", "DUAL", "SMART"): [_stk("DUAL", "SMART", "NYSE", "USD", 111111111), _stk("DUAL", "SMART", "TSE", "USD", 222222222)],
    ("IND", "SPX", "CBOE"): [ContractDetails(contract=Contract(secType="IND", symbol="SPX", exchange="CBOE", currency="USD", conId=333333333))],
}


class FakeEvent:
    """Just enough of an ib_async event: += and -= a handler, and emit."""

    def __init__(self) -> None:
        self.handlers: list[Callable[..., None]] = []

    def __iadd__(self, handler: Callable[..., None]) -> "FakeEvent":
        self.handlers.append(handler)
        return self

    def __isub__(self, handler: Callable[..., None]) -> "FakeEvent":
        self.handlers.remove(handler)
        return self

    def emit(self, *args: Any) -> None:
        for handler in list(self.handlers):
            handler(*args)


class FakeClient:
    """Stands in for ib_async's low-level Client. Order methods exist so the lock can replace them."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self._reqIdSeq = 1  # like ib_async 3.1.0: the next request's id, taken when the request is sent

    def placeOrder(self, *_a: Any, **_k: Any) -> None:
        self.calls.append("placeOrder")

    def cancelOrder(self, *_a: Any, **_k: Any) -> None:
        self.calls.append("cancelOrder")

    def reqGlobalCancel(self, *_a: Any, **_k: Any) -> None:
        self.calls.append("reqGlobalCancel")

    def exerciseOptions(self, *_a: Any, **_k: Any) -> None:
        self.calls.append("exerciseOptions")


class FakeIB:
    """Minimal IB double. Extend with canned data as tools land."""

    def __init__(self) -> None:
        self.client = FakeClient()
        self.connect_args: dict[str, Any] | None = None
        self.market_data_type: int | None = None
        self._connected = False
        self.order_calls: list[str] = []
        self.requests: list[Contract] = []
        self.chain_requests: list[tuple[str, str, str, int]] = []  # every reqSecDefOptParams, in order
        self.accounts: list[str] = [ACCOUNT]
        self.hang: set[str] = set()  # method names that never answer, like TWS with no error code
        self.silent_tickers: set[str] = set()  # local symbols whose snapshot never answers
        self.silent_chains: set[int] = set()  # underlying conIds whose chain request never answers
        self.silent_option_classes: set[str] = set()  # option trading classes whose contract details never answer
        self.option_requests: list[Contract] = []  # every option contract-details request, in order
        self.id_requests: list[int] = []  # every contract-details request that gave only a conId, in order
        self.silent_ids: set[int] = set()  # conIds whose contract details never answer
        self.id_refusals: dict[int, int] = {}  # conId -> error code TWS refuses with
        self.option_refusals: dict[tuple[str, str, float], int] = {}  # (class, expiry, chain strike) -> error code TWS refuses with
        self.option_extras: dict[tuple[str, str, float], list[tuple[str, str]]] = {}  # more contracts there: (right, multiplier)
        self.option_noise: list[tuple[int, int]] = []  # (reqId, code) errors for other requests, sent before each option answer
        self.errorEvent = FakeEvent()
        self.updates_for: list[str] = []  # every account-updates request, in order
        self.streaming: str | None = None  # the one account TWS streams updates for
        self.in_flight: str | None = None  # the account whose download has not ended yet
        self.download_gate: asyncio.Event | None = None  # when set, a download pauses after its first row until the event fires
        self.updates: dict[str, list[AccountValue]] = {}  # rows per account; ACCOUNT falls back to ACCOUNT_UPDATES
        self._values: dict[tuple[str, str, str], AccountValue] = {}  # like ib_async's wrapper: rows stay after a switch
        self.history_asks: list[tuple[str, str, str, str, bool, bool]] = []  # (symbol, duration, bar size, what, useRTH, keepUpToDate)
        self.history: dict[tuple[str, str], list[BarData]] = {}  # overrides HISTORY per (local symbol or symbol, what)
        self.refusals = dict(HISTORY_REFUSALS)  # (local symbol or symbol, what) -> (code, message, contract attached)
        self.history_noise: list[tuple[int, int, str, Contract | None]] = []  # errors for other requests, sent before each answer
        self.option_ticks: dict[str, Ticker] = {}  # what a stream sends for an option, by local symbol; OPTION_TICK otherwise
        self.price_delay = 0.0  # seconds before a stream's prices land
        self.greeks_delay: float | None = 0.0  # seconds before its model Greeks land; None for never
        self.silent_streams: set[str] = set()  # local symbols whose stream never sends a tick
        self.slow_streams: dict[str, float] = {}  # local symbol -> extra seconds before its stream's first tick
        self.streams: list[str] = []  # every streaming line opened, by local symbol, in order
        self.cancelled: list[str] = []  # every streaming line cancelled, by local symbol, in order
        self._live: dict[int, Ticker] = {}  # like ib_async: the streams on one contract share one Ticker

    async def connectAsync(self, host: str, port: int, **kwargs: Any) -> "FakeIB":
        self.connect_args = {"host": host, "port": port, **kwargs}
        self._connected = True
        return self

    def isConnected(self) -> bool:
        return self._connected

    def disconnect(self) -> None:
        self._connected = False

    def reqMarketDataType(self, kind: int) -> None:
        self.market_data_type = kind

    def managedAccounts(self) -> list[str]:
        return list(self.accounts)

    async def accountSummaryAsync(self, account: str = "") -> list[AccountValue]:
        await self._maybe_hang("accountSummaryAsync")
        # Like ib_async: an account argument keeps only that account's rows, dropping the "All" ledger rows.
        return [row for row in ACCOUNT_SUMMARY if not account or row.account == account]

    def reqAccountUpdatesAsync(self, account: str) -> Awaitable[None]:
        # Like ib_async: one account-updates request in flight at a time, refused synchronously.
        if self.in_flight is not None and self.in_flight != account:
            raise ValueError(f"SingletonKey('accountValues') is in flight with ({self.in_flight!r},); one with ({account!r},) must wait for its answer")
        self.updates_for.append(account)
        return self._download(account)

    async def _download(self, account: str) -> None:
        await self._maybe_hang("reqAccountUpdatesAsync")
        if account == self.streaming:
            await asyncio.Event().wait()  # paper TWS 2026-12-19: a repeat request for the streamed account never answers
        # One stream at a time, as IBKR documents; that a request for another account switches it is not verified.
        self.streaming, self.in_flight = account, account
        for i, row in enumerate(self.updates.get(account, ACCOUNT_UPDATES if account == ACCOUNT else [])):
            self._values[(row.account, row.tag, row.currency)] = row
            if i == 0 and self.download_gate is not None:
                await self.download_gate.wait()
            await asyncio.sleep(0)  # rows land one by one, so a partial download is visible
        self.in_flight = None

    def accountValues(self, account: str = "") -> list[AccountValue]:
        return [row for row in self._values.values() if not account or row.account == account]

    async def _maybe_hang(self, name: str) -> None:
        if name in self.hang:
            await asyncio.Event().wait()

    async def reqTickersAsync(self, *wanted: Contract) -> list[Ticker]:
        await self._maybe_hang("reqTickersAsync")
        if any((c.localSymbol or c.symbol) in self.silent_tickers for c in wanted):
            await asyncio.Event().wait()
        return [TICKERS.get(c.localSymbol or c.symbol, Ticker(contract=c)) for c in wanted]

    def reqMktData(self, contract: Contract, genericTickList: str = "", snapshot: bool = False, regulatorySnapshot: bool = False) -> Ticker:
        """A streaming line that fills in after a delay, as on paper TWS (2026-12-31): prices first, model Greeks later or never."""
        assert not snapshot, "the server takes option quotes from a stream"  # noqa: S101  # nosec B101
        if contract.conId in self._live:  # like ib_async: a second request for a live stream gets the same Ticker
            return self._live[contract.conId]
        name = contract.localSymbol or contract.symbol
        self.streams.append(name)
        ticker = self._live[contract.conId] = Ticker(contract=contract)
        source = self.option_ticks.get(name) or TICKERS.get(name) or (OPTION_TICK if contract.secType in ("FOP", "OPT") else Ticker())
        if name not in self.silent_streams:
            loop = asyncio.get_running_loop()
            delay = self.price_delay + self.slow_streams.get(name, 0.0)
            loop.call_later(delay, self._fill, contract.conId, ticker, source, ("bid", "ask", "last", "close", "volume", "marketDataType", "time"))
            if self.greeks_delay is not None:
                loop.call_later(delay + self.greeks_delay, self._fill, contract.conId, ticker, source, ("modelGreeks", "bidGreeks", "askGreeks"))
        return ticker

    def _fill(self, con_id: int, ticker: Ticker, source: Ticker, names: tuple[str, ...]) -> None:
        if self._live.get(con_id) is ticker:  # a cancelled line gets no more ticks
            for name in names:
                setattr(ticker, name, getattr(source, name))

    def cancelMktData(self, contract: Contract) -> bool:
        if self._live.pop(contract.conId, None) is None:
            return False
        self.cancelled.append(contract.localSymbol or contract.symbol)
        return True

    @property
    def open_lines(self) -> list[str]:
        """The streaming lines still open, by local symbol."""
        return [t.contract.localSymbol or t.contract.symbol for t in self._live.values() if t.contract]

    async def reqHistoricalDataAsync(
        self,
        contract: Contract,
        endDateTime: str,
        durationStr: str,
        barSizeSetting: str,
        whatToShow: str,
        useRTH: bool,
        formatDate: int = 1,
        keepUpToDate: bool = False,
    ) -> BarDataList:
        await self._maybe_hang("reqHistoricalDataAsync")
        bars = BarDataList()
        bars.reqId = self.client._reqIdSeq  # like ib_async 3.1.0: the list carries the request's id, even when refused
        self.client._reqIdSeq += 1  # one id sequence for every request, as in ib_async
        name = contract.localSymbol or contract.symbol
        self.history_asks.append((name, durationStr, barSizeSetting, whatToShow, useRTH, keepUpToDate))
        for noise in self.history_noise:
            self.errorEvent.emit(*noise)
        # Like paper TWS 2026-12-19: a refusal is an empty list plus an error event, never an exception.
        if (name, whatToShow) in self.refusals:
            code, message, attached = self.refusals[(name, whatToShow)]
            self.errorEvent.emit(-1, 2106, "HMDS data farm connection is OK:ushmds", None)
            self.errorEvent.emit(bars.reqId, code, message, contract if attached else None)
            return bars
        if (name, whatToShow) in self.history:
            bars.extend(self.history[(name, whatToShow)])
            return bars
        intraday = not barSizeSetting.startswith(("1 day", "1 week", "1 month"))
        bars.extend(HISTORY.get((whatToShow, intraday), []))
        return bars

    def reqContractDetailsAsync(self, contract: Contract) -> Awaitable[list[ContractDetails]]:
        # Like ib_async 3.1.0: the reqId is taken when the request is sent, before anything is awaited.
        req_id = self.client._reqIdSeq
        self.client._reqIdSeq += 1
        return self._contract_details(req_id, contract)

    async def _contract_details(self, req_id: int, contract: Contract) -> list[ContractDetails]:
        await self._maybe_hang("reqContractDetailsAsync")
        if contract.conId and not contract.symbol:
            return await self._details_by_id(req_id, contract)
        if contract.secType not in ("FOP", "OPT"):
            self.requests.append(contract)
            return list(CONTRACT_DETAILS.get((contract.secType, contract.symbol, contract.exchange), []))
        self.option_requests.append(contract)
        if contract.tradingClass in self.silent_option_classes:
            await asyncio.Event().wait()
        for other, code in self.option_noise:
            self.errorEvent.emit(other, code, "an error about another request", None)
        key = (contract.tradingClass, contract.lastTradeDateOrContractMonth, contract.strike)
        if key in self.option_refusals:  # like ib_async with RaiseRequestErrors off: an empty list, whatever the code
            self.errorEvent.emit(req_id, self.option_refusals[key], "refused", contract)
            return []
        found = option_details(contract) + extra_options(contract, self.option_extras.get(key, []))
        if not found:
            self.errorEvent.emit(req_id, 200, "No security definition has been found for the request", contract)
        return found

    async def _details_by_id(self, req_id: int, contract: Contract) -> list[ContractDetails]:
        """By conId alone, as paper TWS answers it (2026-12-31): that one contract, or error 200."""
        self.id_requests.append(contract.conId)
        if contract.conId in self.silent_ids:
            await asyncio.Event().wait()
        if contract.conId in self.id_refusals:
            self.errorEvent.emit(req_id, self.id_refusals[contract.conId], "refused", contract)
            return []
        one = OPTIONS_BY_ID.get(contract.conId) or _underlying(contract.conId)
        if one is None:
            self.errorEvent.emit(req_id, 200, "No security definition has been found for the request", contract)
        return [one] if one else []

    async def reqSecDefOptParamsAsync(self, symbol: str, exchange: str, sec_type: str, con_id: int) -> list[OptionChain]:
        await self._maybe_hang("reqSecDefOptParamsAsync")
        self.chain_requests.append((symbol, exchange, sec_type, con_id))
        if con_id in self.silent_chains:
            await asyncio.Event().wait()
        return list(CHAINS.get(con_id, []))

    # Order methods, present so make_read_only has something to replace.
    def placeOrder(self, *_a: Any, **_k: Any) -> None:
        self.order_calls.append("placeOrder")

    def cancelOrder(self, *_a: Any, **_k: Any) -> None:
        self.order_calls.append("cancelOrder")

    def reqGlobalCancel(self, *_a: Any, **_k: Any) -> None:
        self.order_calls.append("reqGlobalCancel")

    def whatIfOrder(self, *_a: Any, **_k: Any) -> None:
        self.order_calls.append("whatIfOrder")

    async def whatIfOrderAsync(self, *_a: Any, **_k: Any) -> None:
        self.order_calls.append("whatIfOrderAsync")

    def bracketOrder(self, *_a: Any, **_k: Any) -> None:
        self.order_calls.append("bracketOrder")

    def oneCancelsAll(self, *_a: Any, **_k: Any) -> None:
        self.order_calls.append("oneCancelsAll")

    def exerciseOptions(self, *_a: Any, **_k: Any) -> None:
        self.order_calls.append("exerciseOptions")


# Snapshot tickers keyed by local symbol (or symbol). Shapes copied from paper TWS 2026-12-09:
# asked for live data, TWS served MES and SPX delayed (type 3) and AAPL live (type 1);
# an index has no bid, ask or volume; a contract with no data comes back all None.
_AT = datetime(2026, 12, 10, 2, 39, 47, tzinfo=UTC)
TICKERS: dict[str, Ticker] = {
    "MESZ6": Ticker(bid=7206.25, ask=7206.5, last=7206.25, close=7264.25, volume=225211.0, marketDataType=3, time=_AT),
    "AAPL": Ticker(bid=348.2, ask=348.94, last=348.57, close=352.27, volume=74288.0, marketDataType=1, time=_AT),
    "SPX": Ticker(last=7258.07, close=7257.08, marketDataType=3, time=_AT),
    "ESZ6": Ticker(bid=float("nan"), ask=-1.0, last=float("nan"), close=7264.0, marketDataType=1, time=_AT),
    # Market closed (paper TWS, Saturday 2026-12-19): CL came back with a close and nothing else.
    "CLG7": Ticker(close=57.2, marketDataType=1, time=_AT),
    "ZCH7": Ticker(close=441.5, marketDataType=1, time=_AT),  # cents, like the chain's strikes
    "ZCZ7": Ticker(close=452.0, marketDataType=1, time=_AT),
}


def option_tick(  # noqa: PLR0913 - one argument per tick field
    bid: float | None,
    ask: float | None,
    close: float | None,
    greeks: OptionComputation | None = None,
    last: float | None = None,
    kind: int = 1,
    bid_iv: float | None = None,
    ask_iv: float | None = None,
) -> Ticker:
    """One option's tick. bid_iv and ask_iv become bid and ask computations that carry only an implied volatility."""
    sides = {
        f"{side}Greeks": OptionComputation(
            tickAttrib=0, impliedVol=iv, delta=None, optPrice=None, pvDividend=None, gamma=None, vega=None, theta=None, undPrice=None
        )
        for side, iv in (("bid", bid_iv), ("ask", ask_iv))
        if iv is not None
    }
    return Ticker(bid=bid, ask=ask, last=last, close=close, modelGreeks=greeks, marketDataType=kind, time=_AT, **sides)


# What a stream sent for a futures option in an open market on paper TWS (2026-12-31): a bid, an ask and a close, no
# last, model Greeks carrying TWS's own underlying price, and bid and ask computations beside them. The numbers are made up.
MODEL_GREEKS = OptionComputation(
    tickAttrib=0, impliedVol=0.125, delta=0.52, optPrice=51.6, pvDividend=0.0, gamma=0.0032, vega=3.96, theta=-3.84, undPrice=7206.0
)
OPTION_TICK = option_tick(50.0, 52.5, 61.75, MODEL_GREEKS, bid_iv=0.121, ask_iv=0.129)
# A stock option with the market closed, as AAPL's were: a close, bid and ask -1, and no model Greeks.
CLOSED_TICK = option_tick(-1.0, -1.0, 5.3)


def _av(tag: str, value: str, currency: str = "USD", account: str = ACCOUNT) -> AccountValue:
    return AccountValue(account=account, tag=tag, value=value, currency=currency, modelCode="")


# Account summary rows in the shape paper TWS sent on 2026-12-09: summary tags carry the
# account id; "$LEDGER-" rows carry account "All", once per currency and once as BASE;
# some values are text. The numbers are made up.
ACCOUNT_SUMMARY: list[AccountValue] = [
    _av("AccountType", "INDIVIDUAL", ""),
    _av("Cushion", "0.95", ""),
    _av("NetLiquidation", "1000000.00"),
    _av("InitMarginReq", "30000.00"),
    _av("MaintMarginReq", "25000.00"),
    _av("ExcessLiquidity", "975000.00"),
    _av("AvailableFunds", "970000.00"),
    _av("BuyingPower", "3880000.00"),
    _av("TotalCashValue", "990000.00"),
    _av("$LEDGER-Currency", "USD", "USD", "All"),
    _av("$LEDGER-UnrealizedPnL", "-111.00", "USD", "All"),
    _av("$LEDGER-RealizedPnL", "11.00", "USD", "All"),
    _av("$LEDGER-Currency", "BASE", "BASE", "All"),
    _av("$LEDGER-UnrealizedPnL", "-250.50", "BASE", "All"),
    _av("$LEDGER-RealizedPnL", "40.25", "BASE", "All"),
]

# Account-updates rows in the shape paper TWS sent on 2026-12-19: every row carries the
# account id; "$LEDGER-" tags and "SettledCashByDate" arrive once per currency and once as
# BASE; settled cash is a dated list. Paper held USD only: the EUR rows are an assumed
# second currency. The numbers are made up, and each currency times its rate sums to BASE.
ACCOUNT_UPDATES: list[AccountValue] = [
    _av("AccountReady", "true", ""),
    _av("TotalCashValue", "990000.00"),
    _av("AccruedCash", "272.00"),
    _av("$LEDGER-Currency", "USD"),
    _av("$LEDGER-CashBalance", "979000.00"),
    _av("$LEDGER-TotalCashBalance", "979000.00"),
    _av("$LEDGER-AccruedCash", "250.00"),
    _av("$LEDGER-StockMarketValue", "0.00"),
    _av("$LEDGER-NetLiquidationByCurrency", "979250.0000"),
    _av("$LEDGER-UnrealizedPnL", "-250.50"),
    _av("$LEDGER-RealizedPnL", "40.25"),
    _av("$LEDGER-ExchangeRate", "1.00"),
    _av("SettledCashByDate", "20250115:970000.00;20250116:979000.00"),
    _av("SettledCashByDate-S", "20250115:970000.00"),
    _av("$LEDGER-Currency", "EUR", "EUR"),
    _av("$LEDGER-CashBalance", "10000.00", "EUR"),
    _av("$LEDGER-TotalCashBalance", "10000.00", "EUR"),
    _av("$LEDGER-AccruedCash", "20.00", "EUR"),
    _av("$LEDGER-StockMarketValue", "0.00", "EUR"),
    _av("$LEDGER-NetLiquidationByCurrency", "10020.0000", "EUR"),
    _av("$LEDGER-UnrealizedPnL", "0.00", "EUR"),
    _av("$LEDGER-RealizedPnL", "0.00", "EUR"),
    _av("$LEDGER-ExchangeRate", "1.10", "EUR"),
    _av("SettledCashByDate", "20250115:10000.00", "EUR"),
    _av("$LEDGER-Currency", "BASE", "BASE"),
    _av("$LEDGER-CashBalance", "990000.00", "BASE"),
    _av("$LEDGER-TotalCashBalance", "990000.00", "BASE"),
    _av("$LEDGER-AccruedCash", "272.00", "BASE"),
    _av("$LEDGER-StockMarketValue", "0.00", "BASE"),
    _av("$LEDGER-NetLiquidationByCurrency", "990272.0000", "BASE"),
    _av("$LEDGER-UnrealizedPnL", "-250.50", "BASE"),
    _av("$LEDGER-RealizedPnL", "40.25", "BASE"),
    _av("$LEDGER-ExchangeRate", "1.00", "BASE"),
    _av("SettledCashByDate", "20250115:981000.00;20250116:990000.00", "BASE"),
]


def _bars(start: date | datetime, step: timedelta, closes: list[float], volume: float, spread: float) -> list[BarData]:
    """Bars in the shape paper TWS sent on 2026-12-19; prices and dates are made up. Weekend days are skipped for daily bars."""
    out: list[BarData] = []
    when = start
    for close in closes:
        while step >= timedelta(days=1) and when.weekday() >= 5:
            when += timedelta(days=1)
        out.append(
            BarData(date=when, open=close - spread / 2, high=close + spread, low=close - spread, close=close, volume=volume, average=close, barCount=100)
        )
        when += step
    return out


# Canned history keyed by (whatToShow, intraday). Shapes as paper TWS sent them on 2026-12-19:
# daily bars carry a date and intraday bars a UTC datetime at the bar's start; MIDPOINT volume
# is -1; implied-volatility bars hold decimals, volume 1 and bar count 0.
_DAILY = [6000.0 + 5 * i for i in range(25)]
HISTORY: dict[tuple[str, bool], list[BarData]] = {
    ("TRADES", False): _bars(date(2025, 1, 2), timedelta(days=1), _DAILY, 1000000.0, 20.0),
    ("TRADES", True): _bars(datetime(2025, 1, 15, 14, 0, tzinfo=UTC), timedelta(hours=1), [6050.0 + i for i in range(8)], 20000.0, 2.0),
    ("MIDPOINT", False): _bars(date(2025, 1, 2), timedelta(days=1), _DAILY, -1.0, 20.0),
    ("OPTION_IMPLIED_VOLATILITY", False): [
        BarData(date=date(2025, 1, 15), open=0.18, high=0.21, low=0.16, close=0.2, volume=1.0, average=0.19, barCount=0),
        BarData(date=date(2025, 1, 16), open=0.2, high=0.22, low=0.17, close=0.19, volume=1.0, average=0.2, barCount=0),
    ],
}
# (local symbol or symbol, whatToShow) -> the error paper TWS sent with an empty list, and whether it named the contract
HISTORY_REFUSALS: dict[tuple[str, str], tuple[int, str, bool]] = {
    ("SPX", "MIDPOINT"): (162, "Historical Market Data Service error message:No historical market data for SPX/IND@CBOE MidPoint 1d", True),
}
