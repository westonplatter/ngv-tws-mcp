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
