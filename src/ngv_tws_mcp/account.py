"""Account summary and cash balances from TWS account values."""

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
BALANCE_TAGS: dict[str, str] = {
    "$LEDGER-TotalCashBalance": "cash",
    "$LEDGER-AccruedCash": "accrued_interest",
    "$LEDGER-ExchangeRate": "exchange_rate",
}
SETTLED_TAG = "SettledCashByDate"
BASE_CURRENCY_TAG = "TotalCashValue"  # not a ledger row, so its currency is the base currency's name
BALANCE_KEYS = ("cash", "settled_cash", "settled_cash_by_date", "accrued_interest", "exchange_rate")


class AccountError(ValueError):
    """A problem choosing an account or reading its values, worded for Claude to relay."""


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
    """Cash, settled cash and accrued interest for one account, per currency and in total."""
    chosen = pick_account(ib, account, default)
    # Ask once per session, then read what TWS keeps pushing. A repeat request for an
    # account already subscribed got no reply on paper TWS (2026-12-19).
    if not ib.accountValues(chosen):
        await ib.reqAccountUpdatesAsync(chosen)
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
            entry["settled_cash"] = dated[min(dated)] if dated else None
    if not by_currency:
        raise AccountError(f"TWS returned no balance values for account {chosen}.")
    total = by_currency.pop(LEDGER_BASE, dict.fromkeys(BALANCE_KEYS))
    del total["exchange_rate"]
    notes = ["TWS pushes balance changes when a position changes, and otherwise every three minutes at most."]
    if len(ib.managedAccounts()) > 1:
        notes.append("TWS streams balances for one account at a time, so an account asked for earlier may show old figures.")
    return {
        "account": chosen,
        "base_currency": base_currency,
        "balances": [{"currency": currency, **by_currency[currency]} for currency in sorted(by_currency)],
        "total": {"currency": base_currency, **total},
        "note": " ".join(notes),
    }
