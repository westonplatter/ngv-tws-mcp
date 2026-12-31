"""Account summary, cash balances and positions from TWS account values and portfolio items."""

import asyncio
import math
import weakref
from dataclasses import dataclass, field
from typing import Any

from ib_async import Contract, ContractDetails

from ngv_tws_mcp import contracts, greeks

# Summary tag -> output key. These rows carry the account id and its base currency.
SUMMARY_TAGS: dict[str, str] = {
    "NetLiquidation": "net_liquidation",
    "InitMarginReq": "initial_margin",
    "MaintMarginReq": "maintenance_margin",
    "ExcessLiquidity": "excess_liquidity",
    "AvailableFunds": "available_funds",
    "BuyingPower": "buying_power",
}

# P&L is not a summary tag. Paper TWS (2026-12-09) sends it only as ledger rows,
# tagged "$LEDGER-...", with account "All" and one row per currency plus BASE.
LEDGER_ACCOUNT = "All"
LEDGER_BASE = "BASE"
LEDGER_TAGS: dict[str, str] = {
    "$LEDGER-UnrealizedPnL": "unrealized_pnl",
    "$LEDGER-RealizedPnL": "realized_pnl",
}

# Balances come from the account-updates request, not the summary. Paper TWS (2026-12-19)
# sends settled cash only there, as "SettledCashByDate", and tags those rows with the
# account id. Every tag arrives once per currency and once more as BASE.
# Output keys follow the hosted IBKR connector's get_account_balances where it has the field
# (compared 2026-12-19); accrued_interest and settled_cash_by_date are added on top.
BALANCE_TAGS: dict[str, str] = {
    "$LEDGER-CashBalance": "cash_balance",
    "$LEDGER-AccruedCash": "accrued_interest",
    "$LEDGER-NetLiquidationByCurrency": "net_liquidation_value",
    "$LEDGER-StockMarketValue": "stock_market_value",
    "$LEDGER-UnrealizedPnL": "unrealized_pnl",
    "$LEDGER-RealizedPnL": "realized_pnl",
    "$LEDGER-ExchangeRate": "exchange_rate",
}
SETTLED_TAG = "SettledCashByDate"
BASE_CURRENCY_TAG = "TotalCashValue"  # not a ledger row, so its currency is the base currency's name
BALANCE_KEYS = (
    "cash_balance",
    "settled_cash",
    "settled_cash_by_date",
    "accrued_interest",
    "net_liquidation_value",
    "stock_market_value",
    "unrealized_pnl",
    "realized_pnl",
    "exchange_rate",
)


class AccountError(ValueError):
    """A problem choosing an account or reading its values, worded for Claude to relay."""


@dataclass
class _UpdatesStream:
    """The one account-updates subscription TWS keeps per session: which account, and its download.

    TWS streams account updates for one account at a time. A repeat request for the account
    already streamed got no reply on paper TWS (2026-12-19), so each account is asked for once
    per switch, and its rows count as current only after TWS ends the download.
    """

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    account: str | None = None
    download: asyncio.Future[None] | None = None


# Keyed by the IB object: Connection.get builds a new one on reconnect, which starts afresh.
_streams: weakref.WeakKeyDictionary[Any, _UpdatesStream] = weakref.WeakKeyDictionary()


def _failed(download: asyncio.Future[None]) -> bool:
    return download.done() and (download.cancelled() or download.exception() is not None)


async def _stream_account(ib: Any, chosen: str) -> None:
    """Return once TWS has sent a complete download for chosen and is streaming it, asking only when needed."""
    stream = _streams.setdefault(ib, _UpdatesStream())
    async with stream.lock:
        download = stream.download
        if download is None or stream.account != chosen or _failed(download):
            if download is not None and not download.done():
                # A timed-out call left the download running. A request for another account now
                # would be refused by ib_async, and TWS's end-of-download message does not name
                # the account, so the two could be confused.
                raise AccountError(f"TWS is still sending balances for account {stream.account}. Ask for {chosen} again in a few seconds.")
            download = asyncio.ensure_future(ib.reqAccountUpdatesAsync(chosen))
            stream.account, stream.download = chosen, download
        # Shielded: if the caller times out, the download keeps going and the next call waits for it.
        await asyncio.shield(download)


def _number(value: str) -> float | None:
    try:
        return float(value)
    except ValueError:
        return None


def _settled_by_date(value: str) -> dict[str, float]:
    """'20250115:100.0;20250116:120.0' -> {'2025-01-15': 100.0, '2025-01-16': 120.0}. Unreadable entries are dropped."""
    dated: dict[str, float] = {}
    for entry in value.split(";"):
        day, _, amount = entry.partition(":")
        number = _number(amount)
        if len(day) == 8 and day.isdigit() and number is not None:
            dated[f"{day[:4]}-{day[4:6]}-{day[6:]}"] = number
    return dated


def pick_account(ib: Any, account: str | None, default: str = "") -> str:
    """The account to report: the argument, else TWS_ACCOUNT, else the only account TWS manages."""
    managed = list(ib.managedAccounts())
    wanted = (account or default or "").strip().upper()
    if wanted:
        if wanted not in managed:
            raise AccountError(f"TWS does not manage account {wanted}. Accounts: {', '.join(managed) or 'none'}.")
        return wanted
    if len(managed) == 1:
        return managed[0]
    raise AccountError(f"TWS manages {len(managed)} accounts ({', '.join(managed) or 'none'}). Pass account, or set TWS_ACCOUNT.")


async def account_summary(ib: Any, account: str | None = None, default: str = "") -> dict[str, Any]:
    """Net liquidation, margin, liquidity, buying power and P&L for one account."""
    chosen = pick_account(ib, account, default)
    # No account argument: ib_async filters on it and would drop the ledger rows (account "All").
    rows = await ib.accountSummaryAsync()
    result: dict[str, Any] = {"account": chosen, "currency": None, **dict.fromkeys([*SUMMARY_TAGS.values(), *LEDGER_TAGS.values()])}
    seen = False
    for row in rows:
        if row.account == chosen and row.tag in SUMMARY_TAGS:
            seen = True
            result[SUMMARY_TAGS[row.tag]] = _number(row.value)
            result["currency"] = result["currency"] or row.currency or None
        elif row.account in (chosen, LEDGER_ACCOUNT) and row.tag in LEDGER_TAGS and row.currency == LEDGER_BASE:
            result[LEDGER_TAGS[row.tag]] = _number(row.value)
    if not seen:
        raise AccountError(f"TWS returned no summary values for account {chosen}.")
    notes = ["TWS refreshes account summary values about every three minutes."]
    if len(ib.managedAccounts()) > 1:
        notes.append("Realized and unrealized P&L cover all managed accounts together.")
    result["note"] = " ".join(notes)
    return result


async def account_balances(ib: Any, account: str | None = None, default: str = "") -> dict[str, Any]:
    """Cash, settled cash, accrued interest and market values for one account: a BASE row, then one row per currency."""
    chosen = pick_account(ib, account, default)
    await _stream_account(ib, chosen)
    base_currency: str | None = None
    by_currency: dict[str, dict[str, Any]] = {}
    for row in ib.accountValues(chosen):
        if row.tag == BASE_CURRENCY_TAG:
            base_currency = row.currency or None
        elif row.tag in BALANCE_TAGS:
            by_currency.setdefault(row.currency, dict.fromkeys(BALANCE_KEYS))[BALANCE_TAGS[row.tag]] = _number(row.value)
        elif row.tag == SETTLED_TAG:
            dated = _settled_by_date(row.value)
            entry = by_currency.setdefault(row.currency, dict.fromkeys(BALANCE_KEYS))
            entry["settled_cash_by_date"] = dated or None
            # The latest date, which is the figure the hosted IBKR connector reported (one comparison, 2026-12-19).
            entry["settled_cash"] = dated[max(dated)] if dated else None
    if not by_currency:
        raise AccountError(f"TWS returned no balance values for account {chosen}.")
    # BASE first, as the hosted IBKR connector orders its rows.
    order = sorted(by_currency, key=lambda currency: (currency != LEDGER_BASE, currency))
    notes = ["TWS pushes balance changes when a position changes, and otherwise every three minutes at most."]
    if len(ib.managedAccounts()) > 1:
        notes.append("TWS streams balances for one account at a time, so asking for a different account than last time starts a new download.")
    return {
        "account": chosen,
        "base_currency": base_currency,
        "balances": [{"currency": currency, **by_currency[currency]} for currency in order],
        "note": " ".join(notes),
    }


# ---- Positions ----
# Probed on paper TWS, 2026-12-31 (docs/tws-findings.md, "Account positions"). After the account-updates
# download every portfolio item holds quantity, price, value, average cost and unrealized P&L. Average
# cost includes the multiplier. Daily P&L is not there: it comes from one reqPnLSingle subscription per
# position. An option's symbol is its root; its contract details name the underlying.

# The hosted IBKR connector's get_account_positions fields, in its order (read 2026-12-31).
IBKR_POSITION_FIELDS = (
    "contract_id",
    "contract_description",
    "position",
    "market_price",
    "market_value",
    "currency",
    "average_price",
    "unrealized_pnl",
    "daily_pnl",
    "asset_class",
)
OPTION_SEC_TYPES = ("FOP", "OPT")
LINEAR_GREEKS: dict[str, Any] = {"iv": None, "delta": 1.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0, "model_price": None, "greeks_source": None}
NO_GREEKS: dict[str, Any] = {"iv": None, "delta": None, "gamma": None, "theta": None, "vega": None, "model_price": None, "greeks_source": None}
GREEKS_NOT_WIRED = "Greeks not wired yet"
POSITIONS_NOTE = (
    "Price, value and unrealized P&L are TWS's own portfolio figures, which TWS refreshes about every three minutes. "
    "Rows are ordered by expiry, then root; positions with no expiry come last. Contract ids are for chaining tool calls, not for display."
)

# One daily-P&L round per session at a time: ib_async hands a second request for the same position
# the first one's subscription, which the first caller then cancels.
_pnl_locks: weakref.WeakKeyDictionary[Any, asyncio.Lock] = weakref.WeakKeyDictionary()


def _figure(value: Any) -> float | None:
    """A TWS figure (Decimal, float or numeric string) as a float; None when TWS sent none or it is not finite."""
    try:
        number = float(value)
    except (TypeError, ValueError, ArithmeticError):
        return None
    return number if math.isfinite(number) else None


def _whole(number: float | None) -> float | int | None:
    """A whole quantity as an int, as the hosted IBKR connector returns it; a fractional one stays a float."""
    return int(number) if number is not None and number == int(number) else number


def _multiplier(text: Any) -> float | None:
    """A contract multiplier, which TWS sends as a string. A stock's is empty and counts as 1."""
    if text in ("", None):
        return 1.0
    number = _figure(text)
    return number if number is not None and number > 0 else None


async def _daily_pnl(ib: Any, chosen: str, con_ids: list[int], seconds: float) -> dict[int, float | None]:
    """Daily P&L per position: subscribe to each, take the first value, cancel every subscription.

    A position TWS sends nothing for within the wait is None; this never raises for a late answer.
    On paper (2026-12-31) six positions all answered within 1.1 s.
    """
    lock = _pnl_locks.setdefault(ib, asyncio.Lock())
    async with lock:
        subscribed: list[int] = []
        entries: dict[int, Any] = {}
        try:
            for con_id in con_ids:
                entries[con_id] = ib.reqPnLSingle(chosen, "", con_id)
                subscribed.append(con_id)
            loop = asyncio.get_running_loop()
            deadline = loop.time() + seconds
            pause = 0.0  # the first look is one turn of the loop away, then every 10 ms
            while any(_figure(entry.dailyPnL) is None for entry in entries.values()) and loop.time() < deadline:
                await asyncio.sleep(min(pause, max(deadline - loop.time(), 0)))
                pause = 0.01
            return {con_id: _figure(entry.dailyPnL) for con_id, entry in entries.items()}
        finally:
            for con_id in subscribed:
                ib.cancelPnLSingle(chosen, "", con_id)


async def _one_detail(ib: Any, contract: Contract) -> ContractDetails | None:
    """The contract's details when TWS answers with exactly one row, else None."""
    rows = await ib.reqContractDetailsAsync(contract)
    return rows[0] if len(rows) == 1 and rows[0].contract is not None else None


async def _position_details(ib: Any, items: list[Any]) -> tuple[dict[int, ContractDetails | None], dict[int, ContractDetails | None]]:
    """Contract details per held contract, and per option underlying, each asked for once and all together.

    A position's contract arrives complete (paper TWS 2026-12-31), so it is sent back as received.
    An underlying is asked for by its conId alone.
    """
    own_rows = await asyncio.gather(*(_one_detail(ib, item.contract) for item in items))
    own = {item.contract.conId: row for item, row in zip(items, own_rows, strict=True)}
    under_ids = sorted({d.underConId for d in own.values() if d is not None and d.contract.secType in OPTION_SEC_TYPES and d.underConId})
    under_rows = await asyncio.gather(*(_one_detail(ib, Contract(conId=con_id)) for con_id in under_ids))
    return own, dict(zip(under_ids, under_rows, strict=True))


async def _option_greeks(ib: Any, options: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:  # noqa: ARG001 - the seam's inputs
    """THE GREEKS SEAM. Per-contract Greeks for the option rows, keyed by contract_id.

    Stage 2 wires this to the option-quote path: each entry holds iv, delta, gamma, theta, vega,
    model_price, greeks_source and underlying_price, plus a `reason` when there are none. Until
    then it returns nothing, so every option row carries null Greeks and says why. Nothing is made up.
    """
    return {}


def risk_position(row: dict[str, Any]) -> greeks.Position:
    """One output row as the position the risk maths takes. Rows group by root, currency and underlying multiplier."""
    return greeks.Position(
        label=row["local_symbol"] or row["symbol"],
        underlying=row["symbol"] or None,
        sec_type=row["asset_class"],
        currency=row["currency"],
        quantity=row["position"],
        multiplier=row["multiplier"],
        underlying_multiplier=row["underlying_multiplier"],
        underlying_price=row["underlying_price"],
        delta=row["delta"],
        gamma=row["gamma"],
        theta=row["theta"],
        vega=row["vega"],
        reason=row["greeks_reason"],
    )


def _row(item: Any, details: ContractDetails | None, under: ContractDetails | None, daily: float | None, pnl_wait: float) -> dict[str, Any]:
    """One portfolio item as an output row: IBKR's ten fields first, then ours. Greeks are attached afterwards."""
    c = item.contract
    notes: list[str] = []
    option = c.secType in OPTION_SEC_TYPES
    multiplier = _multiplier(details.contract.multiplier if details is not None else c.multiplier)
    cost = _figure(item.averageCost)
    price = _figure(item.marketPrice)
    description = contracts.position_description(details) if details is not None else None
    if details is None:
        notes.append("TWS sent no single contract-details row for this contract, so the description and the underlying are missing.")
    elif description is None:
        notes.append(f"No description: IBKR's text for a position of type {c.secType} has not been compared.")
    if daily is None:
        notes.append(f"TWS sent no daily P&L within {pnl_wait:g} s.")
    if option:
        underlying = (details.underSymbol or None) if details is not None else None
        under_multiplier = _multiplier(under.contract.multiplier) if under is not None else None
        if details is not None and under is None:
            notes.append("TWS sent no contract details for the underlying, so its multiplier is missing.")
    else:
        underlying, under_multiplier = c.localSymbol or c.symbol, multiplier
    expiry = c.lastTradeDateOrContractMonth[:8] or None
    return {
        "contract_id": c.conId,
        "contract_description": description,
        "position": _whole(_figure(item.position)),
        "market_price": price,
        "market_value": _figure(item.marketValue),
        "currency": c.currency,
        "average_price": cost / multiplier if cost is not None and multiplier else None,
        "unrealized_pnl": _figure(item.unrealizedPNL),
        "daily_pnl": daily,
        "asset_class": c.secType,
        "symbol": c.symbol,
        "local_symbol": c.localSymbol or None,
        "expiry": expiry,
        "strike": c.strike if option else None,
        "right": (c.right or None) if option else None,
        "trading_class": c.tradingClass or None,
        "multiplier": multiplier,
        "underlying": underlying,
        "underlying_multiplier": under_multiplier,
        "account": item.account,
        "average_cost": cost,
        # A future or a stock is its own underlying, priced by the portfolio; an option's underlying price comes with its Greeks.
        "underlying_price": None if option else price,
        **(NO_GREEKS if option else LINEAR_GREEKS),
        "greeks_reason": None,
        "note": " ".join(notes) or None,
    }


def _attach_greeks(row: dict[str, Any], found: dict[str, Any] | None) -> None:
    """Put per-contract Greeks on an option row, then the whole position's figures from greeks.position_greeks on any row."""
    if row["asset_class"] in OPTION_SEC_TYPES:
        found = found or {"reason": GREEKS_NOT_WIRED}
        for key in (*NO_GREEKS, "underlying_price"):
            row[key] = found.get(key)
        row["greeks_reason"] = found.get("reason")
    whole = greeks.position_greeks(risk_position(row))
    row["position_delta"], row["position_gamma"] = whole.delta, whole.gamma
    row["dollar_delta"], row["dollar_theta"], row["dollar_vega"] = whole.dollar_delta, whole.dollar_theta, whole.dollar_vega
    row["greeks_reason"] = whole.reason
    note = row.pop("note")
    row["note"] = note  # last, after the Greeks


def _position_order(row: dict[str, Any]) -> tuple[bool, str, str, str, float, str]:
    """Nearest expiry first, then root, right and strike; positions with no expiry (stocks) last, by symbol."""
    return (row["expiry"] is None, row["expiry"] or "", row["symbol"], row["right"] or "", row["strike"] or 0.0, row["local_symbol"] or "")


async def account_positions(ib: Any, symbol: str | None = None, account: str | None = None, default: str = "", pnl_wait: float = 4.0) -> dict[str, Any]:
    """Every open position of one account: IBKR's fields, then the contract, its underlying and Greeks.

    symbol keeps one root: its futures or shares and every option on them. Price, value, cost and
    unrealized P&L are the portfolio items of the shared account-updates subscription; nothing here
    re-prices them.
    """
    chosen = pick_account(ib, account, default)
    await _stream_account(ib, chosen)
    held = [item for item in ib.portfolio(chosen) if _figure(item.position)]
    root = contracts.normalize_symbol(symbol) if symbol and symbol.strip() else None
    items = [item for item in held if root is None or item.contract.symbol.upper() == root]
    ids = [item.contract.conId for item in items]
    (own, unders), daily = await asyncio.gather(_position_details(ib, items), _daily_pnl(ib, chosen, ids, pnl_wait))
    rows: list[dict[str, Any]] = []
    for item in items:
        details = own[item.contract.conId]
        under = unders.get(details.underConId) if details is not None else None
        rows.append(_row(item, details, under, daily[item.contract.conId], pnl_wait))
    found = await _option_greeks(ib, [row for row in rows if row["asset_class"] in OPTION_SEC_TYPES])
    for row in rows:
        _attach_greeks(row, found.get(row["contract_id"]))
    rows.sort(key=_position_order)
    notes = [POSITIONS_NOTE]
    if root is not None and not rows:
        roots = sorted({item.contract.symbol for item in held})
        notes.append(f"No position with root {root}. Roots held: {', '.join(roots) or 'none'}.")
    return {"account": chosen, "count": len(rows), "positions": rows, "note": " ".join(notes)}
