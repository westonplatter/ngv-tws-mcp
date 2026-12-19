"""Account summary and cash balances from TWS account values."""

import asyncio
import weakref
from dataclasses import dataclass, field
from typing import Any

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
