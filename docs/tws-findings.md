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

## Account positions

Probed on 2026-12-31 at about 00:30 New York time with `raw positions`
([issue 17](https://github.com/westonplatter/ngv-tws-mcp/issues/17)): futures
were trading, stock options were closed. The book was futures only: one
futures option at the start, then two futures and four futures options after
more positions appeared during the session (not from this server, which
sends no order). No stock, no stock
option, no short stock. The probe prints shapes, counts, timings and
true-or-false relations only, so no figure from the book is recorded here.

| Question                         | Finding                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  | What the code should do                                                                                                                                                                                                                                                     |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1. Portfolio items               | Before any request `ib.portfolio()` is empty. After the shared account-updates download (`account._stream_account`, 0.02 to 0.12 s in four runs) every item held `position`, `marketPrice`, `marketValue`, `averageCost`, `unrealizedPNL` and `realizedPNL`, all `Decimal`, and the account id: 6 of 6 rows, futures and futures options alike.                                                                                                                                                                                                                          | Read price, value and unrealized P&L from the portfolio items. No second pricing path is needed for them.                                                                                                                                                                   |
| 2. Unit of average cost          | Per contract with the multiplier included, for a future and for a futures option. `unrealizedPNL = marketValue - position x averageCost` held on 6 of 6 rows, and `marketValue = position x marketPrice x multiplier` on 6 of 6. The positions request's `avgCost` equalled it on every row.                                                                                                                                                                                                                                                                             | Divide by the contract's multiplier for a per-unit price. See the connector comparison below.                                                                                                                                                                               |
| 3. Is the contract complete      | Yes, from both sources: `conId`, `symbol`, `secType`, last trade date, `multiplier` (a string), `exchange`, `currency`, `localSymbol` and `tradingClass` are filled; `primaryExchange` is empty; a future has strike 0.0 and an empty right. A contract-details request for the contract exactly as received returned one row each time, in 0.00 to 0.65 s.                                                                                                                                                                                                              | Use the contract as it arrives; no exchange needs filling in.                                                                                                                                                                                                               |
| 4. Delayed instruments           | Not answered: every instrument in the book was served live. For the two futures the portfolio price was within 0.02 % of the live bid, ask and last (four comparisons). For the one option whose snapshot answered it lay within 1.5 % of bid and ask, nearest the mid, with no last. TWS refreshes the portfolio price only every 180 s (question 8).                                                                                                                                                                                                                   | Nothing yet. Needs a position in an instrument TWS serves delayed.                                                                                                                                                                                                          |
| 5. Option to its underlying      | A futures option's `symbol` is the root and equals its future's `symbol` (4 of 4); its `tradingClass` differed from the future's on 4 of 4. Its contract details give `underConId`, `underSecType` FUT and `underSymbol`, which is the future's local symbol (4 of 4). A second request by `underConId` alone returns the future and its multiplier.                                                                                                                                                                                                                     | Group and filter on `symbol` with no request. Two contract-details requests per option reach the underlying's multiplier; one of them repeats per distinct future.                                                                                                          |
| 6. Greeks for every option       | It depends on the market data type asked for, in three runs each. Asked for live (type 1, the server's default) or delayed (type 3), one option of four sent quotes and model Greeks; the other three sent nothing in 30 s and no error code, and one snapshot of all four never answered in 20 s. Asked for delayed frozen (type 4), all four streamed model Greeks in 0.3 to 1.8 s, and one snapshot of all four answered in about 12 s with Greeks, bid and ask on 4 of 4. Under type 4 every ticker was labelled live, including three that type 3 labelled delayed. | Not decided: Weston's call with [issue 16](https://github.com/westonplatter/ngv-tws-mcp/issues/16). A short stream under type 4 fits the time budget; a snapshot takes about 12 s whatever the book. Until then a row with no Greeks is returned with nulls and the reason. |
| 7. Zero-quantity rows            | TWS sent none: 0 of 6 portfolio messages and 0 of 6 position messages per run. `ib_async` 3.1.0 also drops a row with a zero or missing quantity from `portfolio()` and `positions()`, so one could not reach the tool. Whether TWS sends such a row when a position closes or expires is unseen: it needs a trade.                                                                                                                                                                                                                                                      | No filter needed. If one ever appears, it would be in the events only.                                                                                                                                                                                                      |
| 8. Keeping the subscription open | A second `_stream_account` call returned in 0.000 s. With nothing asked, TWS pushed every item again every 180 s (three cycles timed), each time with new prices, and 100 to 160 account values per 200 s. New positions arrived at once, unasked: five messages together, and the cached book went from 1 row to 6.                                                                                                                                                                                                                                                     | Leave it open and read the cache. Say in the note that prices and P&L can be up to three minutes old.                                                                                                                                                                       |
| Positions request                | `reqPositionsAsync` answered in 0.00 to 0.60 s, and again on a repeat. Same contracts, same contract fields, same quantity and cost as the portfolio. It carries no price, value or P&L.                                                                                                                                                                                                                                                                                                                                                                                 | Not needed by the tool: the portfolio items hold everything it returns.                                                                                                                                                                                                     |
| A future's own details           | `underSecType` is IND and `underSymbol` equals the symbol. `priceMagnifier` was 1 on every row.                                                                                                                                                                                                                                                                                                                                                                                                                                                                          | A future is its own underlying. A magnified root is unseen (see below).                                                                                                                                                                                                     |
| Daily P&L                        | Portfolio items carry none. `reqPnLSingle` takes the account and a conId, one subscription per position, and must be cancelled. With futures open it filled `dailyPnL`, `unrealizedPnL`, `position` and `value` on 6 of 6 in 0.1 to 1.1 s (six runs, all six positions asked together); `realizedPnL` stayed unset. Its value was within 0.5 % of the portfolio's on 4 of 6 rows and its unrealized P&L on 1 of 6: it is fresher than the portfolio's 180 s push. A closed market is unseen.                                                                             | Not decided. It is a request the issue and the brief do not list; see "Compared with the hosted IBKR connector".                                                                                                                                                            |
| Market data during the probe     | From about 05:38 to 05:54 UTC every snapshot and stream timed out with no error code, for futures and a stock too, while contract details, the account summary and positions answered at once. Results from that window are left out of this table; the cause is recorded elsewhere in this file. The portfolio items kept their prices throughout.                                                                                                                                                                                                                      | Nothing. One more reason to read prices from the portfolio items.                                                                                                                                                                                                           |
| "Read-Only API" during the probe | Seen both ways in one session: ticked (error 321 on the open-orders read) and unticked (the same read answers with no error). The probe sends no order either way.                                                                                                                                                                                                                                                                                                                                                                                                       | Nothing in code: layers 2 and 3 of the lock do not depend on it. Rerun the preflight before relying on layer 1.                                                                                                                                                             |

### Compared with the hosted IBKR connector

On 2026-12-31 the connector was signed into the same paper account: its six
contract ids and quantities equalled the TWS rows, so values could be compared
in the session. Its `get_account_positions` takes no input and returns
`positions`, a list with ten fields per row. The rows came sorted by
description text. It returns no Greeks, no multiplier, no account id and no
realized P&L.

| Connector field                 | TWS source                                         | Outcome                                                                                    |
| ------------------------------- | -------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| `contract_id` (number)          | `contract.conId`                                   | Same ids, 6 of 6.                                                                          |
| `contract_description` (string) | Built from contract fields                         | 5 of 6 from one rule, the sixth from a second rule seen once. See below.                   |
| `position` (number, signed)     | `position`                                         | Equal, 6 of 6. A short is negative.                                                        |
| `market_price`                  | `marketPrice`                                      | Same unit, per unit of the underlying. Within 3 % on 6 of 6, read minutes apart.           |
| `market_value`                  | `marketValue`                                      | Theirs equals `position x market_price x multiplier`, as ours does.                        |
| `currency`                      | `contract.currency`                                | Equal, 6 of 6.                                                                             |
| `average_price`                 | `averageCost` over the contract's multiplier       | Equal, 6 of 6. It is NOT `averageCost`: theirs is per unit, TWS's includes the multiplier. |
| `unrealized_pnl`                | `unrealizedPNL`                                    | Theirs equals `market_value - position x average_price x multiplier`, 6 of 6.              |
| `daily_pnl`                     | Not on portfolio items; `reqPnLSingle` has it      | Not compared in value. Needs a request the issue does not list: Weston's call.             |
| `asset_class`                   | `contract.secType`                                 | Equal, 6 of 6 (FUT and FOP only).                                                          |
| none                            | Greeks, multiplier, underlying, account, the input | Ours on purpose: the brief asks for contract and position Greeks and a `symbol` filter.    |

**Descriptions.** These differ from the option-chain descriptions above.

- A future: `SYM Mon'YY @EXCHANGE`, 2 of 2. The month was both the contract
  month and the last trade month on these two, so which one the connector
  reads is not proven.
- A futures option: `SYM FOP MonDD'YY STRIKE CALL (CLASS) @EXCHANGE`, with
  `PUT` for a put and the right in capitals. The date is the last trade date
  on 3 of 3 rows whose contract month is their expiry month. On the one row
  whose class settles into a later contract month, the date was that contract
  month with day 01. One observation.
- A stock and a stock option: unseen.

**The tool, built 2026-12-31 without Greeks.** By Weston's decisions that day:

- The ten connector fields come first on every row, under IBKR's names.
  `contract_description` is null, with a note, for a stock, a stock option
  and a magnified root, whose text was never compared.
- `average_cost` is added beside `average_price`: TWS's own figure, per
  contract with the multiplier included, as the Account window shows it.
- `daily_pnl` is included. Each call subscribes with `reqPnLSingle` per
  position, takes the first value and cancels every subscription, whether
  the call succeeds, times out or is cancelled. The wait is
  `TWS_SNAPSHOT_TIMEOUT`. A position with no value in time has a null and a
  note; the call does not fail.
- Price, value and unrealized P&L are the portfolio items', never our own
  quote. The result's note says they refresh about every three minutes.
- `symbol` filters on the root, so `MES` returns MES futures and every
  option on them, and not ES.
- **Order differs from IBKR's on purpose.** IBKR sorts by description text;
  ours is by expiry, nearest first, then root, right and strike, with
  positions that have no expiry last.
- Ours on top: `symbol`, `local_symbol`, `expiry`, `strike`, `right`,
  `trading_class`, `multiplier`, `underlying`, `underlying_multiplier`,
  `account`, `average_cost`, the per-contract Greeks, and the position's
  figures from `greeks.position_greeks`. `asset_class` is TWS's `secType`, so
  no separate `sec_type` is returned.
- Greeks for options are not wired yet: those rows carry nulls and
  `greeks_reason` says so. A future or a stock is delta 1 and is priced by
  its own portfolio price.

Compared again through the built tool, same account, the two read about a
minute apart: contract ids, descriptions, quantities, currency, asset class
and `average_price` equal on 6 of 6 rows; price, value, unrealized and daily
P&L within what a minute's price move allows on 6 of 6. Two futures and four
futures options only.

Not settled by this probe:

- **A stock, a stock option and a short stock.** None in the book. Their
  portfolio rows, the unit of a stock's average cost, and the connector's
  description text for them are unseen.
- **An instrument served delayed** (question 4). Under type 3 three options
  were labelled delayed but sent no price, so nothing could be compared.
- **Why type 4 answers where types 1 and 3 do not** (question 6), and whether
  it holds in the regular session and for stock options.
- **An empty book and several accounts.** Not observable on this login.
- **A closed or expired position** (question 7). Needs a trade, which is
  Weston's to run.
- **A magnified root** such as ZC: whether the portfolio's price and average
  cost are in the chain's units or the contract's.
- **A second currency.** Every row was USD.
- **A dropped stream.** As for balances: after a TWS restart with the socket
  still up, the cache would hold the last rows received.

## Price history

Probed on Saturday 2026-12-19 with every market closed, on MESH7, CLF7, AAPL
and SPX, with `raw history`, `raw history_edges` and `raw history_ibkr`.
Requests that appear in more than one of those runs gave the same bar counts.

| Question                      | Finding                                                                                                                                                                                                                                                                                       | What the code does                                                                                                                                                  |
| ----------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1. Timing                     | Every request that fits under 1,000 bars answered in 0.11 to 0.65 s; one SPX IV request took 4.75 s. One year of 1-minute AAPL bars got no reply in 20 s, then error 162 "query cancelled" when the probe gave up.                                                                            | One request per call under the 15 s timeout. A request that must exceed 1,000 bars is refused before it is sent.                                                    |
| 2. Bar dates                  | Daily, weekly and monthly bars carry a `date`; intraday bars a `datetime` in UTC (`ib_async` converts). An intraday bar is stamped with its start. A weekly or monthly bar is stamped with the last trading day TWS has for it, so the current, unfinished period carries the latest session. | `time` is an ISO date for daily bars and longer, an ISO UTC date-time for intraday bars.                                                                            |
| 3. IV bars for a future       | Yes: MES, CL, AAPL and SPX all answered `OPTION_IMPLIED_VOLATILITY`. CL returned 19 bars where TRADES returned 21. IBKR's documentation lists only ETFs, indices and stocks.                                                                                                                  | IV is offered for every security type.                                                                                                                              |
| 4. IV bar contents            | Open, high, low and close are decimals (0.14 is 14 %). Volume is always 1, the trade count 0. `HISTORICAL_VOLATILITY` looks the same.                                                                                                                                                         | IV bars keep the OHLC keys, as decimals, and have no `volume`.                                                                                                      |
| 5. Volume                     | MIDPOINT, BID and ASK bars carry volume -1. AAPL TRADES volume is in shares (daily volume in the tens of millions). A future's is in contracts. An index has volume 0.                                                                                                                        | -1 becomes null. 0 is passed through for an index; the docstring says an index has no volume.                                                                       |
| 6. Refusals                   | A bar size or `what` TWS does not list, and a duration over 365 D, come back at once as an empty list with error 321 and the reason. No data for a `what` gives an empty list with error 162. `ib_async` raises `ValueError` on a duration it cannot parse, before sending.                   | Inputs are checked first. An empty answer with a TWS error is returned as a readable error carrying TWS's text; an empty answer with no error is an empty bar list. |
| 7. MES, served delayed        | History answered for MES with the last bar at Friday's close. How far it lags in an open market cannot be seen on a Saturday.                                                                                                                                                                 | Nothing yet. Recheck on a trading day.                                                                                                                              |
| 8. Regular hours, future      | Daily bars: 21 either way; regular-hours bars have a later open and about 75 % of the volume; closes are equal. Hourly MES bars: 23 a day for all hours, 8 for regular hours. AAPL: 23 against 7.                                                                                             | `outside_rth`, IBKR's input, chooses. It defaults to false (regular hours), the TWS API default.                                                                    |
| 9. Index                      | SPX answers TRADES and `OPTION_IMPLIED_VOLATILITY`; MIDPOINT is refused with error 162. All hours and regular hours are identical.                                                                                                                                                            | The 162 text is relayed.                                                                                                                                            |
| IBKR's `step` values          | All 13 map to TWS bar sizes and answered on all three instruments: `30 secs` through `4 hours`, `1 day`, `1 week`, `1 month`. TWS's own list spells the last two `1W` and `1M`, and accepts the long forms.                                                                                   | `STEPS` in `marketdata.py`.                                                                                                                                         |
| IBKR's `period` values        | All 11 map to durations that answered: `1 D`, `2 D`, `3 D`, `1 W`, `2 W`, `1 M`, `3 M`, `6 M`, `1 Y`, `2 Y`, `5 Y`. Daily bars returned 1, 2, 3, 5, 10, 21, 64, 127, 251, 501 and 1,255. MESH7 returned 251 for 1, 2 and 5 years: a contract's history starts at its listing.                 | `PERIODS` in `marketdata.py`.                                                                                                                                       |
| Durations for `step_count`    | TWS has no bar-count input. `N D` of daily bars gave N bars and `N W` of weekly bars N; `N M` of monthly bars gave N + 1. Seconds count trading time back from the last bar: 1800 S of 1-minute bars on a Saturday gave Friday's last 30. 86400 S of hourly bars gave 24 to 26.               | The duration is sized to cover the count, and the last `step_count` bars are kept. Up to 86,400 s is sent in seconds, then days, then years past 365 days.          |
| Longest duration in years     | AAPL monthly bars answered up to `68 Y` (553 bars, from 1980) and refused `69 Y`, `70 Y` and `84 Y` at once with error 162 "failed to compute time length". Weekly answered `68 Y`, refused `84 Y`. Probed 2026-12-19.                                                                        | `step_count` asks for at most 50 Y. A short answer says "TWS had X of the N bars" in the note.                                                                      |
| Session length                | Shortest regular session in the contract's liquid hours: AAPL 6.5 h (3.5 h half day), MES 7.5 h (3.75 h), CL 5 h, SPX 6.5 h; trading hours 19 to 23 h. CL regular-hours hourly bars still ran about 7.75 a day: TWS's regular hours are not bounded by liquid hours.                          | Intraday `step_count` past 86,400 s is sized from the shortest session (liquid or trading hours), at least 1 h; 6.5 h if TWS sent none.                             |
| Repeats and expired contracts | The same request twice back to back answered twice. History for MESZ6, expired the day before, answered when the contract was found with `includeExpired`.                                                                                                                                    | Nothing special. Expired months stay out of scope: contract resolution lists unexpired months only.                                                                 |
| Other fields                  | Each bar also carries `average` (WAP) and `barCount` (trades).                                                                                                                                                                                                                                | Left out: neither IBKR's Web API bars nor the brief carry them.                                                                                                     |

Not settled by this probe:

- **Pacing.** IBKR throttles many requests in a short time. Nothing here came
  near it, so the error it gives is unseen. In a later run of about twenty
  requests in a minute, three long weekly requests took 3.2, 6.0 and 12.0 s,
  doubling each time; whether that was pacing or the length is unknown.
- **The year limit.** Whether 68 years is a span or a fixed start date (about 1958) that moves each year, and whether it differs by instrument.
- **An open market.** The lag of delayed history (question 7), and whether the
  last bar of an unfinished day moves between calls.
- **Live subscriptions.** Which instruments answer depends on the account's
  market data; this is the paper account only.

### Compared with the hosted IBKR connector

Not compared. On 2026-12-19 the connector was signed in and its contract
search answered, but every `get_price_history` call returned "Session is
connected from a different IP address or different device", and a price
snapshot returned an empty object. Its market data session appears to be held
by the TWS login on the Mac. Its schema was read; its output was not seen.

| Connector input             | Ours                                                     | Outcome                                                                   |
| --------------------------- | -------------------------------------------------------- | ------------------------------------------------------------------------- |
| `step` (13 values)          | `step`, same values; defaults to `ONE_DAY`               | Same names and values. IBKR requires it.                                  |
| `period` (11 values)        | `period`, same values; `ONE_MONTH` when neither is given | Same names and values. Exactly one of `period` and `step_count`, as IBKR. |
| `step_count`                | `step_count`, 1 to 1,000                                 | Same name. The 1,000 limit is IBKR's Web API's.                           |
| `outside_rth` (required)    | `outside_rth`, default false                             | Same name and meaning.                                                    |
| `security_type`, `exchange` | `security_type` (FUT, STK, IND) and `exchange`, optional | Same names; fewer types.                                                  |
| `contract_id`               | `symbol` and `month`                                     | Ours on purpose: Weston, 2026-12-19, no conId input or output.            |
| `include_corporate_actions` | none                                                     | Left out: TWS history has no corporate actions.                           |
| none                        | `what` (TRADES, MIDPOINT, OPTION_IMPLIED_VOLATILITY)     | Ours on purpose: the brief asks for IV history.                           |

Output fields are unverified. IBKR's Web API history endpoint returns
`data: [{o, h, l, c, v, t}]` with `t` in epoch milliseconds; the connector
reshapes Web API output (balances came back in snake case), so its real bar
names are unknown. Ours are `time`, `open`, `high`, `low`, `close`, `volume`.
Compare them when the connector's market data answers.

## Option chains

Probed on Saturday 2026-12-19 with every market closed (`raw options` and
`raw chain`, MES, CL, ES and AAPL). MESZ6 expired the day before, so MESH7 was
the front MES future. A regular-session run is still owed; the rows marked
"weekend" depend on it.

| Date       | Finding                                                                                                                                                                                                                                                                                                                                                                                | What the code does                                                                                                                                      |
| ---------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 2026-12-19 | A futures option chain is per future: `reqSecDefOptParams` on a future lists only the classes and expirations that settle into it. CLF7 (last trade Dec 21) had none; CLG7 had 17 classes. MESH7 had 14, MESM7 one, MESU7 none.                                                                                                                                                        | With no `month`, the chains of up to 12 futures are requested together and the nearest `max_expiries` kept. With a `month`, that future only.           |
| 2026-12-19 | Class names. MES: `MS{week}{day}` only (MS1A..MS5E, A=Mon to E=Fri); no class named `MES` on any month (MESH7 14 classes, MESM7 `MS3E` only, MESU7 to MESH8 none). The March third Friday was `MS3E` on MESM7. ES: `E{week}{A-D}`, `EW`, `EW1`..`EW4`, `ES` on each quarter. CL: `ML`, `NL`, `WL`, `XL` plus week (Mon to Thu), `LO2`..`LO5` (Fri), `LO` monthly. AAPL: `AAPL`.        | Every class is returned unless `trading_class` is given; an unknown class lists the ones TWS has.                                                       |
| 2026-12-19 | Multipliers come back on the chain as strings: MES "5", ES "50", CL "1000", AAPL "100".                                                                                                                                                                                                                                                                                                | `multiplier` is read from the chain per row, as a number.                                                                                               |
| 2026-12-19 | A futures chain comes back once, on the future's exchange (CME or NYMEX). AAPL came back on 22 exchanges with the same SMART rows repeated.                                                                                                                                                                                                                                            | A stock keeps the SMART chain only; a future keeps what TWS sends.                                                                                      |
| 2026-12-19 | A class can list several expirations and one strike list for all of them. Where a class lists one expiry, a contract-details request for that expiry returned exactly the listed strikes (12 of 12 pairs, MES and ES). Where it lists several, the real strikes were fewer: ES E4A Dec 28 had 304 of 313, ES EW Dec 31 364 of 365, ES E4B Jan 26 23 of 415. AAPL Dec 28 had 52 of 152. | Each window strike is asked for its contracts (two rows down). A row answered in full is `strikes_verified` true and drops strikes with no contract.    |
| 2026-12-19 | Contract details for a whole expiry took 0.1 to 0.4 s the first time, then about 5 s each (pacing). AAPL took 7 to 14 s uncached. `reqOptionStrikes` took 6.6 to 7.9 s per month and never answered for AAPL in 20 s.                                                                                                                                                                  | Whole-expiry requests do not fit the 15 s budget for several rows, so the tool asks per strike instead.                                                 |
| 2026-12-19 | `raw ids`: a contract-details request for one strike with no right answered with the call and the put in about 0.06 s. A 21-strike window took 1.3 to 1.4 s, together or one at a time; six windows (126 requests) took 3.5 s. Through the tool, about 20 per second: AAPL 280 in 13.6 s, NVDA's default 8 to 10 s, ZC 117 in 7.4 s. A strike with no contract answers error 200 only. | Up to 16 in flight across all rows, in the time left after prices (4 s kept where the budget allows); none if under 0.2 s. Late: null ids and a `note`. |
| 2026-12-19 | The tool on paper (weekend): AAPL default 6.9 to 7.0 s, 6 rows, 252 of 252 ids. NVDA 3 rows of 7 strikes 2.8 s. AAPL 20 expiries of 41 strikes 14.0 s: 6 rows complete, 1 partial, 13 with null ids, and the `note`. MES 4.5 s, CL `202702` 4.1 s, ES 5.2 s: no futures price on a weekend, so no strikes and no ids.                                                                  | Default `max_expiries` 6 fits. Futures ids from the tool need an open market: still owed.                                                               |
| 2026-12-19 | Option contract details carry what the connector's descriptions use: symbol, class, expiry, strike, right, multiplier, exchange and `contractMonth`. `contractMonth` is the expiry month, except for classes that settle into a later future: CL's LO on Jan 14 has 202702; ZN's OZN and GC's OG show the next month too.                                                              | `option_description` builds IBKR's text from these fields; see the comparison below.                                                                    |
| 2026-12-19 | `reqSecDefOptParams` took 0.06 to 2.41 s the first time and under 0.02 s on a repeat, for futures and for AAPL. Twelve months requested together (CL, ES, NG, GC, HO, RTY and others) all answered within 2.1 s uncached and 1.1 s cached, with the same chains as one at a time.                                                                                                      | All months at once. A month still silent at the time budget ends the walk there, with a `note`; the unknown-class error still lists the classes.        |
| 2026-12-19 | No chain listed a past date. Today's expiry could not be checked (Saturday).                                                                                                                                                                                                                                                                                                           | Past dates are dropped. Today's stays, `days_to_expiry` 0, even after its last trade time: the chain has no time of day.                                |
| 2026-12-19 | Weekend underlying prices: MES (delayed) sent nothing in 20 s, twice. CL, ES and MESM7 sent close only, after 12 to 14 s. AAPL sent last, mid and close in 0.3 s.                                                                                                                                                                                                                      | The price wait is `TWS_SNAPSHOT_TIMEOUT` (4 s) per future, cut to what the request timeout leaves. No price: no strikes, and the `note` says why.       |
| 2026-12-19 | Option contract details carry `lastTradeTime` and `timeZoneId`: MES and ES 15:00 US/Central, CL 14:30 US/Eastern, AAPL 16:15 US/Eastern. `underSymbol` is the future the chain came from. No field tells a monthly from a weekly.                                                                                                                                                      | Not returned by this tool. See [issue 14](https://github.com/westonplatter/ngv-tws-mcp/issues/14) for expiry times.                                     |
| 2026-12-19 | Option snapshots (weekend) took about 15 s and held close only, bid and ask -1. Model Greeks came on 1 of 18 snapshots and 1 of 18 streams in 10 s, all AAPL. Open interest (tick 101) came for AAPL, not for MES or ES.                                                                                                                                                               | For [issue 16](https://github.com/westonplatter/ngv-tws-mcp/issues/16): rerun in the regular session before relying on any of it.                       |

### Compared with the hosted IBKR connector

On 2026-12-19 the connector was signed into the same paper account. It splits
the chain in two: `get_option_parameters` (expirations for an underlying) and
`get_option_data` (strikes for one expiration). For a futures root it lists
every expiration across all futures months; that list equalled the union of
the TWS chains on MESH7 and MESM7 exactly (20 dates, 14 classes), and the CL
classes matched. AAPL's 25 expirations matched. Its strikes are the real ones
per expiry.

| Connector field                                  | Ours                                                                                                                       | Outcome                                                                               |
| ------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| `expirations[].date` (YYYYMMDD), `trading_class` | same                                                                                                                       | Same.                                                                                 |
| `contracts[].strike` (string, no trailing zeros) | same                                                                                                                       | Same, 29 of 29: chain units over TWS `priceMagnifier` (ZC 442 is 4.42). See below.    |
| `exchange`, `currency`, `current_exchange`       | same                                                                                                                       | Same. `current_exchange` was SMART, CME and NYMEX on both.                            |
| `exchanges`                                      | none                                                                                                                       | Left out: TWS lists 22 venues for AAPL where the connector lists 2.                   |
| `expirations[].regular`                          | same, DERIVED                                                                                                              | Not a TWS field: a rule, 283 of 283 rows from our code (nine roots). See below.       |
| `call_description`, `put_description`            | same                                                                                                                       | Same text, 58 of 58 (eight roots, ZC too). Null where unverified, with a `note`.      |
| `call_contract_id`, `put_contract_id` (number)   | same                                                                                                                       | Same ids, 58 of 58. Null where TWS was late, refused, or sent several.                |
| `expirations[].id`, `current_expiration`         | same                                                                                                                       | Same ids and order, 283 of 283. Current: 18 of 18 same.                               |
| `call_contract_id_ex`, `put_contract_id_ex`      | none                                                                                                                       | Left out (Weston, 2026-12-19).                                                        |
| none                                             | `symbol`, `sec_type`, `note`; per row `days_to_expiry`, `multiplier`, `underlying`, `underlying_price`, `strikes_verified` | Ours on purpose: the brief asks for days to expiry, multiplier and the strike window. |

**Descriptions and contract ids.** Added by Weston's decision on 2026-12-19.
Compared with the connector's `get_option_data` on 96 strikes across AAPL,
NVDA (with class 2NVDA), MES, ES, CL, GC and ZN, calls and puts: 96 of 96
descriptions and 96 of 96 contract ids matched. After the price-magnifier fix,
29 strikes across the same seven roots and ZC: 29 of 29 strike strings, 58 of
58 descriptions, 58 of 58 contract ids. The text, from TWS fields only:

- FOP: `SYM (CLASS) MonDD'YY STRIKE Call Fut.Option(MULT) @EXCHANGE`. When
  `contractMonth` is not the expiry month, `Mon'YY` of `contractMonth` replaces
  the date. `(MULT)` is left out when the multiplier is 100 (seen on GC only).
- OPT: `SYM MON DD 'YY STRIKE Call`, with `(CLASS)` after the symbol when the
  class is not the symbol. Only multiplier 100 was seen; any other multiplier
  gives a null description and a `note`.

**Price magnifier (ZC, 2026-12-19).** ZC's future has `priceMagnifier` 100.
Its chain strikes are in cents (442), and an option contract-details request
must ask 442: TWS answers strike 4.42 with `priceMagnifier` 100, and 4.42
asked gets error 200. The connector shows strike "4.42" and writes 442 in the
description. So the row `strike` is the chain strike over the future's
`priceMagnifier`, and the description uses the details strike times its own
`priceMagnifier`. Prices and chain strikes are both in cents, so the window
centres in one unit. Magnifier 1 changes nothing for the other roots.

**Refusals.** Only error 200 ("no security definition") means a strike has no
contract that date. Errors are matched to the request by its request id, not
by contract. Any other refusal leaves that strike listed with null
ids and descriptions, `strikes_verified` false, and a `note` naming the code.
When TWS sends several contracts for one right, the one asked for is kept only
if exactly one has the chain strike and multiplier; otherwise that side is null
and the `note` says so.

Contract ids are numbers, as in the connector. The tool docstring says they are
for chaining tool calls and are not for display.

**`regular` is DERIVED from exchange naming conventions, not sourced from a
TWS field** (built 2026-12-19, by Weston's decision: build it only if it
matched every row). No TWS field says which expiration is the standard monthly.
`is_regular` decides from the class name and the date only:

- A class whose name holds a digit is never regular.
- Any other futures option class is regular.
- A stock option is regular on the third Friday (day 15 to 21), or on the
  Thursday before it (day 14 to 20) when that Friday is not among the class's
  dates. An exchange holiday moves the expiry a day earlier: AAPL's June 17, 2027.

It rests on exchange class naming and the third-Friday convention, so roots not
compared are unproven. On 2026-12-19, before building, the rule matched 312 of
312 connector rows: AAPL 25, CL 105, ES 67, GC 51, MES 20, NVDA 28, ZN 16. The
built tool's own output then matched 213 of 213 rows, with no mismatch: AAPL
25, CL 31, ES 63, GC 30, MES 20, NVDA 28, ZN 16. Ours has fewer CL, ES and GC
rows because it walks at most 12 futures months. After the ordering fix,
283 of 283 rows matched in id and order: AAPL 25, NVDA 28, MES 20, ES 50, CL
31, GC 30, ZN 16, ZC 39 and NG 44 (the first 50, or all ours, per root). 6E
could not be compared: the connector finds no underlying for it.

**Expiration ids and `current_expiration`.** The connector's id is
`<underlying conId>@<exchange>/<FOP or OPT>/<exchange>/<YYYYMMDD>/<class>/<regular 1 or 0>`.
The underlying is the future, or stock, whose TWS chain lists that date and
class, and both exchanges are the chain's. Ours matched character for
character on 213 of 213 rows (counts above), on 2026-12-19. Ids hold the
underlying's conId: internal identifiers for chaining tool calls, never for
display, and never in a note.

**Order.** The connector lists expirations by date; on a shared date the
regular class comes first, then the class name as plain text. NVDA Jan 15
lists NVDA before 2NVDA; Jan 8 lists 2NVDA before NVDA. ZC Dec 24 lists OCD
(on a later future) before OZC, both regular; Dec 31 lists 5HC before CN1. A
later futures month can list an expiry as early as a nearer one's (ZC's
December 2027 future lists OCD on Dec 24, 2026, beside the March future's
OZC), so order is by date over every month read, never by month first.

The connector's `current_expiration` is the first regular expiration in that
order, else the first expiration (MES: every class name holds a digit, and it
returns the first). It has no class filter, month or cap, so ours is picked
from every listing read, past the `trading_class` filter and the
`max_expiries` cut. Compared on 18 calls (AAPL, NVDA, MES, ES, CL, GC, ZN, ZC
and NG, each plain and with a one-class filter and one expiry): 18 of 18 the
same string. Ours is null, with a `note`, only where it cannot equal IBKR's:

- A `month` is given: only that future is read, and the connector's spans every
  month.
- The walk stopped on a silent month.
- No expiration read is regular and the root has more than 12 futures months,
  so the first expiration of every month was not read.

When a root lists more than 12 futures months and a regular expiration was
read, ours returns the first regular among the nearest 12. That assumes no
unread month lists an earlier regular expiry. ZC shows a later future can list
an earlier date (above); there the early month was within the 12, so the
connector still matched. The fallback to the first expiration makes no such
assumption: it needs every month read.

## Not checked yet

- The roll window: a front future's chain in its last days, and today's
  expiry in the list.
- Option chains for roots other than AAPL, NVDA, MES, ES, CL, ZN, GC, ZC and
  NG; 6E has no connector comparison. Other magnified roots (ZS, ZW) unchecked.
- A refusal other than error 200 for an option contract-details request: only
  seen in the fake.
- Futures option contract ids and descriptions from the tool itself, which
  needs a futures price (an open market). The connector comparison above used
  the same TWS fields.
- Whether model Greeks arrive on an option snapshot, or need a short stream,
  in the regular session (the weekend run above is not enough).
- Parity against the hosted IBKR connector for the built tools not yet compared
  (see [status.md](status.md)).

## Deferred

- **`replaceFA` is outside the order lock.** It writes financial-advisor
  configuration (account groups and allocation profiles) and exists on both
  `IB` and `IB.client` in `ib_async` 3.1.0. The lock in `connection.py` blocks
  the eight order methods only. No tool calls it, it only acts on an advisor
  account, and whether TWS "Read-Only API" refuses it is untested. Blocking it
  means two names in the lock lists, one line in `tests/test_readonly.py`, and
  the same line in the build brief. Deferred by Weston on 2026-12-09.
