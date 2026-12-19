# What paper TWS actually does

Findings from probing paper TWS (port 7497) with `scripts/probe.py`. Each entry
says what was seen, when, and what the code does about it. Account ids and
conIds are left out on purpose; see [ibkr-sample-data.md](ibkr-sample-data.md).

Setup on every date below: `ib_async` 3.1.0, a paper account, TWS "Read-Only
API" ticked from 2026-12-09 evening.

## Connection and the lock

| Date       | Finding                                                                                                                                        | What the code does                                                                    |
| ---------- | ---------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| 2026-12-09 | API settings are per login: the paper login had no API socket until it was enabled there.                                                      | `get_connection_status` reports the refused connection as text.                       |
| 2026-12-09 | The startup positions and account-updates fetch timed out on a newly created paper account, adding the whole connect timeout to every connect. | `connection.py` connects with `StartupFetch(0)`; tools request what they need.        |
| 2026-12-09 | On that new account, account summary and positions requests got no reply and no error code for 20 s. Hours later both answered in under 0.1 s. | Every tool runs under `TWS_REQUEST_TIMEOUT` (15 s) and returns a readable error.      |
| 2026-12-09 | With "Read-Only API" ticked, a read of this client's open orders is refused with error 321 and never completes. Completed orders still answer. | The preflight uses that error to confirm the TWS layer of the lock. No order is sent. |
| 2026-12-09 | The MCP SDK replaces any ordinary exception with a bare "Error executing tool"; only `ToolError` keeps its message.                            | `server.answer()` converts contract errors and timeouts to `ToolError`.               |

## Contracts

| Date       | Finding                                                                                                           | What the code does                                                   |
| ---------- | ----------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------- |
| 2026-12-09 | Contract details arrive unsorted and can hold more than one trading class per root (SI and SIL under SI).         | Sorted by last trade date; the class equal to the root is preferred. |
| 2026-12-09 | The contract month is not the last trade month: CLF7 is January 2027 and last trades in December 2026.            | Months match on `contractMonth`, never on the last trade date.       |
| 2026-12-09 | Local symbols may carry a two-digit year (NGF27). A stock's multiplier is an empty string.                        | Month codes accept one or two year digits; multiplier is null.       |
| 2026-12-09 | An unknown symbol gives error 200 and an empty list, not an exception. A bare SPY on SMART matches many listings. | Empty and ambiguous results become readable errors.                  |
| 2026-12-09 | All 31 roots and 6 aliases in the futures table resolve on their listed exchange.                                 | `FUTURES_EXCHANGES` in `contracts.py`.                               |

## Price snapshots

| Date       | Finding                                                                                                                                         | What the code does                                                 |
| ---------- | ----------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| 2026-12-09 | Live or delayed is decided per instrument, not per session. Asked for live, TWS served MES and SPX delayed (warning 2186) and CL and AAPL live. | `data` comes from the ticker's own market data type.               |
| 2026-12-09 | `reqTickersAsync` answered in 0.0 to 1.1 s for a future, a stock and an index, in the evening session.                                          | One snapshot per call; no streaming needed for prices.             |
| 2026-12-09 | An index has last and close but no bid, ask or volume. Missing fields are `None` in `ib_async` 3.1.0.                                           | Missing values are null (`None`, NaN and -1 all count as missing). |

## Account summary

| Date       | Finding                                                                                                                                                                     | What the code does                                                                                                       |
| ---------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| 2026-12-09 | `accountSummaryAsync` returned 74 rows in 0.1 s: about 24 summary tags carrying the account id, and "$LEDGER-" rows with account "All", once per currency and once as BASE. | `account.py` reads six summary tags and two ledger tags.                                                                 |
| 2026-12-09 | Realized and unrealized P&L are not summary tags; they exist only as `$LEDGER-UnrealizedPnL` and `$LEDGER-RealizedPnL`.                                                     | P&L is read from the BASE ledger rows.                                                                                   |
| 2026-12-09 | Passing an account to `accountSummaryAsync` makes `ib_async` drop the "All" ledger rows, so P&L came back empty. An unknown account returns no rows and no error.           | The request is sent with no account and filtered in `account.py`; an unknown account is a readable error.                |
| 2026-12-09 | A second call answered in 0.000 s: `ib_async` keeps one subscription and serves its cache.                                                                                  | The result carries a note that values refresh about every three minutes (IBKR's documented interval, not measured here). |
| 2026-12-09 | Not checked: more than one managed account, so whether ledger rows are per account is unknown.                                                                              | With several accounts the result says P&L covers all of them.                                                            |

## Account balances

Probed on Saturday 2026-12-19 with every market closed. The paper book holds USD only.

| Date       | Finding                                                                                                                                                                                                               | What the code does                                                                                                                                                                                                                                                                                                                 |
| ---------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 2026-12-19 | The account summary sends 25 `$LEDGER-` tags per currency and again as BASE. Three are cash: `CashBalance`, `TotalCashBalance` and `FxCashBalance`. `AccruedCash` is there too, as a ledger tag and as a summary tag. | `cash_balance` is `CashBalance` and `accrued_interest` is `AccruedCash`, each per currency.                                                                                                                                                                                                                                        |
| 2026-12-19 | `CashBalance` and `TotalCashBalance` were equal. `FuturesPNL` was 0.00 although the book holds futures, so the probe could not tell them apart. IBKR's documentation describes both as including futures P&L.         | `CashBalance` is read, because the hosted connector's field is `cash_balance`. Which of the two it reads is not proven.                                                                                                                                                                                                            |
| 2026-12-19 | The account summary sends no settled cash at all, in any currency or as a summary tag, although `ib_async` asks for `SettledCash`.                                                                                    | Balances are not read from the summary.                                                                                                                                                                                                                                                                                            |
| 2026-12-19 | Account updates (`reqAccountUpdatesAsync`) answered in under 0.1 s with 189 values: the same 25 ledger tags, tagged with the account id instead of "All", plus `SettledCashByDate` per currency and as BASE.          | `account_balances` reads every figure from the account-updates rows of the chosen account.                                                                                                                                                                                                                                         |
| 2026-12-19 | `SettledCashByDate` is a list, `date:amount;date:amount`. The first date was the probe date. The last amount equalled total cash. Variants ending `-S`, `-C` and `-P` split it by account segment.                    | `settled_cash` is the amount on the latest date, to match the hosted connector; `settled_cash_by_date` returns the whole list.                                                                                                                                                                                                     |
| 2026-12-19 | A second account-updates request for the same account got no reply in 5 s and in 20 s, with no error code. The first request leaves a subscription that TWS keeps updating.                                           | The session remembers which account it streams and whether that download ended. It asks again only for a different account or after a failed request, and serves rows only after the download ends. Concurrent calls wait for one download; a call after a timeout waits for the same download instead of reading a partial cache. |
| 2026-12-19 | `$LEDGER-ExchangeRate` arrives per currency and was 1.00 for USD and for BASE. With one currency, amount times rate equals BASE trivially.                                                                            | Each row carries `exchange_rate`; the BASE row is returned first. The sum is tested against the fake only.                                                                                                                                                                                                                         |
| 2026-12-19 | The paper account id has a three-letter prefix, which the probe's masking and the data scan both missed.                                                                                                              | The data scan now uses the probe's pattern: U, F and I ids, and D plus one or two letters, with 6 to 9 digits. `probe.py tool` masks account ids as `raw` does.                                                                                                                                                                    |

### Compared with the hosted IBKR connector

On 2026-12-19 the connector was signed into the same paper account, so values
could be compared as well as names. Its `get_account_balances` takes no input
and returns `balances`: a `BASE` row, then one row per currency. Its fields are
the ones IBKR's Web API ledger endpoint documents.

| Connector field                                                                 | Ours                                                       | Outcome                                                                 |
| ------------------------------------------------------------------------------- | ---------------------------------------------------------- | ----------------------------------------------------------------------- |
| `cash_balance`                                                                  | was `cash`                                                 | Closed: renamed. Values equal.                                          |
| `exchange_rate`                                                                 | `exchange_rate`                                            | Same.                                                                   |
| `BASE` row first in `balances`                                                  | was a separate `total`                                     | Closed: the BASE row is in `balances`, first.                           |
| `net_liquidation_value`, `stock_market_value`, `unrealized_pnl`, `realized_pnl` | were absent                                                | Closed: read from the same ledger rows. Values equal.                   |
| `settled_cash`                                                                  | `settled_cash`                                             | Closed on one comparison: ours is the latest date TWS lists. See below. |
| none                                                                            | `accrued_interest`                                         | Ours on purpose: the brief asks for it.                                 |
| none                                                                            | `settled_cash_by_date`                                     | Ours on purpose: it is what TWS sends.                                  |
| none                                                                            | `account`, `base_currency`, `note`, the `account` argument | Ours on purpose: TWS can manage several accounts.                       |

**Settled cash.** TWS listed two dates: a lower amount on the probe date and
a higher one on the next business day, equal to the cash balance. The
connector reported the higher one. IBKR's Web API documentation says only
"total settled cash", and its examples also show it equal to the cash balance.

`settled_cash` is therefore the amount on the latest date, which matched the
connector, and `settled_cash_by_date` keeps the rest. This rests on one
comparison. Whether the connector reads the last date, the cash balance, or a
source TWS does not expose is not known. To settle it: with a stock trade
settling on paper, on a weekday, read both tools and see which TWS entry the
connector follows.

Not settled by this probe:

- **A second currency.** Whether TWS sends rows for a currency with a zero
  balance, and whether the per-currency amounts times their rates add up to
  BASE. The fake's EUR rows are an assumption.
- **Several accounts.** Not observable: the paper login manages one account.
  IBKR documents one account-updates subscription at a time, and that a
  request for another account replaces the first. The code relies on neither
  being true to stay safe. Asking for an account other than the one streamed
  sends a new request and waits for its download to end, so an earlier
  account's cached rows are never served as current. If TWS does not answer a
  switch, the call fails with the usual timeout. If a download is still running
  from a timed-out call, a call for another account fails with an error asking
  to retry. Unverified: whether TWS answers a switch, and whether switching
  back to an account it streamed earlier answers or, like a repeat request,
  never does. A tag TWS sent for an account earlier and omits after a switch
  back would stay in the cache. The fake models IBKR's documented behaviour.
- **A dropped stream with the socket still up.** After TWS error 1101 or a
  daily restart, the subscription can end while the connection stays open, so
  the tool would serve the last values it received. Not exercised.
- **Open futures P&L.** Probe again on a trading day to see whether
  `CashBalance` and `TotalCashBalance` differ.
- **A live account.** Weston, 2026-12-19: confirm on the production connection
  to a real trading account that account updates answer the same way, with
  the same tags, before relying on this tool there.
- **How often TWS pushes updates.** The result's note repeats IBKR's
  documented rule (on a position change, otherwise every three minutes at
  most). Not measured.

## Not checked yet

- Whether model Greeks arrive on an option snapshot, or need a short stream.
- Weekly option trading class names for MES and CL.
- Snapshot behaviour when a market is fully closed (weekend).
- Parity against the hosted IBKR connector: deferred until it is authenticated.

## Deferred

- **`replaceFA` is outside the order lock.** It writes financial-advisor
  configuration (account groups and allocation profiles) and exists on both
  `IB` and `IB.client` in `ib_async` 3.1.0. The lock in `connection.py` blocks
  the eight order methods only. No tool calls it, it only acts on an advisor
  account, and whether TWS "Read-Only API" refuses it is untested. Blocking it
  means two names in the lock lists, one line in `tests/test_readonly.py`, and
  the same line in the build brief. Deferred by Weston on 2026-12-09.
