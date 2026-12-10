"""Account summary from TWS account values."""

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


class AccountError(ValueError):
    """A problem choosing an account or reading its values, worded for Claude to relay."""


def _number(value: str) -> float | None:
    try:
        return float(value)
    except ValueError:
        return None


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
