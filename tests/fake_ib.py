"""Fake TWS: records how it is called and returns canned, anonymized data."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from ib_async import AccountValue, BarData, BarDataList, Contract, ContractDetails, Ticker

ACCOUNT = "U1234567"


def _fut(sym: str, exch: str, local: str, month: str, last: str, mult: str, con_id: int, tc: str | None = None) -> ContractDetails:
    c = Contract(secType="FUT", symbol=sym, exchange=exch, localSymbol=local, lastTradeDateOrContractMonth=last, multiplier=mult, currency="USD", conId=con_id)
    c.tradingClass = tc or sym
    return ContractDetails(contract=c, contractMonth=month, longName=f"{sym} future")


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
        _cl("CLG7", "202702", "20270120", 400000007),
        _cl("CLF7", "202701", "20261221", 400000006),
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


class FakeClient:
    """Stands in for ib_async's low-level Client. Order methods exist so the lock can replace them."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def placeOrder(self, *_a: Any, **_k: Any) -> None:
        self.calls.append("placeOrder")

    def cancelOrder(self, *_a: Any, **_k: Any) -> None:
        self.calls.append("cancelOrder")

    def reqGlobalCancel(self, *_a: Any, **_k: Any) -> None:
        self.calls.append("reqGlobalCancel")

    def exerciseOptions(self, *_a: Any, **_k: Any) -> None:
        self.calls.append("exerciseOptions")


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


class FakeIB:
    """Minimal IB double. Extend with canned data as tools land."""

    def __init__(self) -> None:
        self.client = FakeClient()
        self.connect_args: dict[str, Any] | None = None
        self.market_data_type: int | None = None
        self._connected = False
        self.order_calls: list[str] = []
        self.requests: list[Contract] = []
        self.accounts: list[str] = [ACCOUNT]
        self.hang: set[str] = set()  # method names that never answer, like TWS with no error code
        self.updates_for: list[str] = []  # every account-updates request, in order
        self.streaming: str | None = None  # the one account TWS streams updates for
        self.in_flight: str | None = None  # the account whose download has not ended yet
        self.download_gate: asyncio.Event | None = None  # when set, a download pauses after its first row until the event fires
        self.updates: dict[str, list[AccountValue]] = {}  # rows per account; ACCOUNT falls back to ACCOUNT_UPDATES
        self._values: dict[tuple[str, str, str], AccountValue] = {}  # like ib_async's wrapper: rows stay after a switch
        self.errorEvent = FakeEvent()
        self.history_asks: list[tuple[str, str, str, str, bool, bool]] = []  # (symbol, duration, bar size, what, useRTH, keepUpToDate)
        self.history: dict[tuple[str, str], list[BarData]] = {}  # overrides HISTORY per (local symbol or symbol, what)
        self.refusals = dict(HISTORY_REFUSALS)  # (local symbol or symbol, what) -> (code, message, contract attached)
        self.history_noise: list[tuple[int, int, str, Contract | None]] = []  # errors for other requests, sent before each answer
        self._req_id = 20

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
        return [TICKERS.get(c.localSymbol or c.symbol, Ticker(contract=c)) for c in wanted]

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
        self._req_id += 1
        bars = BarDataList()
        bars.reqId = self._req_id  # like ib_async 3.1.0: the list carries the request's id, even when refused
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

    async def reqContractDetailsAsync(self, contract: Contract) -> list[ContractDetails]:
        await self._maybe_hang("reqContractDetailsAsync")
        self.requests.append(contract)
        return list(CONTRACT_DETAILS.get((contract.secType, contract.symbol, contract.exchange), []))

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
}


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
