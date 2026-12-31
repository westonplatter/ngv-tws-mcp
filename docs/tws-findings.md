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

## Option quotes

Probed on Thursday 2026-12-31 between 00:25 and 01:30 New York time (`raw
options`, `raw quotes`, and one-off timing scripts): futures and futures
options were in their overnight session, US stock options were closed. MES,
CL, ES and ZC options stand for the open market, AAPL options for the closed
one. The stock-option regular session is still owed.

Nothing here was measured between 00:38 and 00:54: paper TWS had no market
data then (see "When TWS goes silent" below). The snapshot and stream
timings were taken before that window and again after it, and agreed.

**Market data type.** Every result is under data type 1 (live), the
server's default, unless its row says otherwise: the tickers reported type 1,
or no type at all on a line that never ticked. The one exception is the
frozen-data row (type 2).

Every instrument was served live (data type 1): MES, CL, ES, ZC, GC, NQ, ZN,
6E, NG, RTY, YM, SI and AAPL, and their options. Asking for delayed data
(`TWS_MARKET_DATA_TYPE=3`) still served live. MES was served delayed on
2026-12-09 and is not any more, so **no delayed case could be observed**.

| Question                            | Finding                                                                                                                                                                                                                                                                                                                                                                                                                             | What the code does                                                                                                                                                                                                   |
| ----------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1. Greeks on a snapshot, open       | Yes, on 18 of 18 (MES, CL, ES, six each), but `reqTickersAsync` returned only after 12.2 to 12.8 s: TWS ends a snapshot about 11 s after it starts. The ticks themselves land early: read as the snapshot fills, prices came in 0.2 to 0.9 s and model Greeks in 0.7 to 1.4 s. On one later run MES options read this way had no model Greeks after 8 s.                                                                            | No snapshot for options: waiting for its end does not fit the 15 s budget, and reading it early breaks the next call (two rows down).                                                                                |
| 1. Greeks on a snapshot, closed     | AAPL: `reqTickersAsync` answered after 15.1 s with close and model Greeks on 6 of 6, bid and ask -1. Read as it fills: close after 5.8 s, no model Greeks within 14 s.                                                                                                                                                                                                                                                              | As above.                                                                                                                                                                                                            |
| A second request during a snapshot  | A snapshot request stays pending in TWS for about 11 s and cannot be cancelled by contract. A second snapshot of the same contract inside that time got no tick in 8 s (0 of 4, MES and CL). A stream opened inside that time got ticks on 1 of 4 (MES and CL); MES was still starved 16 s on, CL had recovered.                                                                                                                    | Options are never requested as snapshots. The underlying's line can still be starved by another tool's snapshot of it; then TWS's own underlying price is used (row 6).                                              |
| 2. Stream, open                     | First price in 0.15 to 0.9 s, model Greeks in 0.3 to 1.5 s for four to six contracts. Forty contracts: every price by 2 s, every model Greek at 2.55 to 3.11 s (MES, five runs), 2.75 to 2.96 s (CL, three runs) and 2.86 s (ZC, one run). Nothing changed in the 3 s after the last model Greek. Stream, cancel, stream again at once: answered in 0.6 to 1.3 s.                                                                   | One streaming line per contract, read until every one has model Greeks or `TWS_SNAPSHOT_TIMEOUT` (4 s) passes, then cancelled. A row TWS left without Greeks is computed.                                            |
| 2. Stream, closed                   | AAPL: close only, after 3.5 to 5 s, and no bid or ask. Model Greeks on few lines and not the same ones each run: 9, 7 and 1 of 40, 1 and 0 of 4, 0 of 6, at about 4 s; none later, up to 12 s.                                                                                                                                                                                                                                      | No model Greeks and no two-sided quote: null Greeks, `greeks_source` null and a reason. Close is returned so the row is not empty.                                                                                   |
| Frozen data, closed                 | With `TWS_MARKET_DATA_TYPE=2`, the same closed AAPL options streamed bid, ask and model Greeks on 20 of 20 in 2.2 s, data type 2. One run.                                                                                                                                                                                                                                                                                          | Nothing: the setting already exists. The default stays 1.                                                                                                                                                            |
| 3. A strike with no contract        | A contract-details request (and so `qualifyContractsAsync`) answers with nothing and error 200 in 0.1 to 0.25 s.                                                                                                                                                                                                                                                                                                                    | The strike is dropped and named in `skipped`.                                                                                                                                                                        |
| 4. Delayed instrument's bid and ask | Not observable: nothing is served delayed. Live futures options had a bid and an ask on 37 to 40 of 40; ZC weekly options had neither at 00:35 (-1), with model Greeks all the same, and both by 01:00.                                                                                                                                                                                                                             | A missing or zero bid or ask means no mid, so no computed Greeks; TWS's model Greeks are still returned when sent.                                                                                                   |
| 5. Expiry time in the details       | Yes, again: MES and ES 15:00 US/Central, CL 14:30 US/Eastern, AAPL 16:15 US/Eastern, with `realExpirationDate`.                                                                                                                                                                                                                                                                                                                     | Computed Greeks count time to that moment. Without it, 16:00 New York on the expiry date, and the note says approximate.                                                                                             |
| 6. The underlying in model Greeks   | `undPrice` is one value across a batch and sits near the chosen future's last: 0.6 and 0.4 index points away for MES, 0.11 for CL, sampled a moment apart. An option's `underConId` is the future its chain came from. For closed AAPL it was 1.02 from the after-hours last. On some MES runs the model Greeks came with `undPrice` empty. The future's own line, opened after the options, ticked after their Greeks had arrived. | A row with TWS Greeks reports `undPrice` as its `underlying_price`, or the future's streamed price when TWS left it empty. The underlying's line is opened first, and waited for only when some `undPrice` is empty. |
| 7. Other Greeks without model ones  | Never: on every line with no model Greeks, bid, ask and last Greeks were absent too, on every line looked at. With model Greeks, bid and ask Greeks were present as well.                                                                                                                                                                                                                                                           | Only model Greeks are read.                                                                                                                                                                                          |
| 8. Open interest, tick 101          | Arrived within 5 s for CL, ES and AAPL (call side for a call); MES sent 0.                                                                                                                                                                                                                                                                                                                                                          | Left out of v1.                                                                                                                                                                                                      |
| 9. Qualifying                       | Six contracts 0.56 s (0.66 s ZC); forty 1.46 s for futures options, 1.5 to 3.9 s for AAPL. One contract-details request with no right returns the call and the put.                                                                                                                                                                                                                                                                 | One request per strike, both rights, through the chain tool's bounded fan-out.                                                                                                                                       |
| The underlying on a stream          | A future answered with bid, ask, last and close in 0.15 to 0.26 s. AAPL stock, options closed, answered in 0.1 to 0.6 s on a stream at 00:29 and 00:56 (its overnight session is served on this account), against 11.4 to 11.9 s for a snapshot; at 01:15 its stream sent nothing in 10 s.                                                                                                                                          | The underlying gets one streaming line beside the options.                                                                                                                                                           |
| Units on a magnified root           | ZC (`priceMagnifier` 100): asked for chain strike 443, the contract comes back with strike 4.43. Model Greeks are in dollars: `undPrice` is a hundredth of the future's ticker price, and `optPrice` a hundredth of the option's own quote. The option's ticker `bid`, `ask` and `close` are in cents, as the future's are: on six of six ZC contracts at 01:00 `optPrice` times 100 sat inside or just above the bid and ask.      | Prices are returned as TWS quotes them; strike, `underlying_price` and Greeks in strike units; `price_magnifier` and a note say so. Computed Greeks divide the mid first.                                            |
| Greek units                         | MES, seven days out, at the money: TWS's vega within 3% and its theta within 7% of Black-76 per volatility point and per calendar day.                                                                                                                                                                                                                                                                                              | Vega per volatility point, theta per calendar day, as the computed fallback.                                                                                                                                         |
| A contract by its id alone          | A contract-details request giving only a conId answered with that one contract, for an option, a future and a stock (MES, CL, ZC, AAPL). An id TWS does not know: nothing, with error 200, in 0.06 s. An option's details name its underlying (`underConId`, `underSymbol`, `underSecType`) and carry `priceMagnifier` (ZC: 100). A stream opened on the contracts built this way ticked as usual.                                  | `contract_ids` are resolved this way, then each distinct underlying the same way. An id that is not an option is an error; an unknown id is named in `skipped`.                                                      |
| A contract that never ticks         | Two MES options (a February MS3E put and call, 200 points apart) sent no tick and no error in 16 s on a stream, twice, two minutes apart, while the other two lines of the same request had prices and model Greeks inside 1 s. Both turned out to be held positions; see "Held options and the market data type" below.                                                                                                            | The row comes back with null prices and Greeks and a note.                                                                                                                                                           |
| Model Greeks later than the wait    | One request of 40 lines across the whole strike range of the January MS3E expiry had model Greeks on 8 of 40 after 4 s; 22 rows were computed and 10 had no mid. Twelve of those contracts, asked again a minute later, all had model Greeks in 2 s. Seven other requests of 38 to 40 lines had them on every line, or on all but the two that never tick.                                                                          | The computed fallback covers it. `TWS_SNAPSHOT_TIMEOUT` can be raised; the default stays 4 s.                                                                                                                        |

### Compared with the hosted IBKR connector

There is no connector tool of this name. Its `get_price_snapshot` does the
job for option contracts, addressed by contract id. On 2026-12-31 it returned
an empty object for each of two MES option contracts, in the batch form and
the single form, as it did on 2026-12-19. So only its published schema was
read; its output was not seen.

The connector nests the Greeks; ours are flat, with names the positions and
risk tools share (Weston, 2026-12-31). The mapping, pinned by
`test_option_quotes_pin_the_ibkr_connector_fields`:

| Connector market data name                         | Ours                                                                                         | Outcome                                                                                       |
| -------------------------------------------------- | -------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| `bid_ask`                                          | `bid`, `ask`, and `mid`                                                                      | Flat, as our `get_price_snapshot`. The connector's inner shape is unseen.                     |
| `last`                                             | `last`, a number                                                                             | The connector's is an object with a timestamp and flags; unseen.                              |
| `implied_vol`                                      | `iv`                                                                                         | Renamed. A fraction. TWS's model IV, or the IV solved from the mid when computed.             |
| `option_greeks.delta`, `.gamma`, `.theta`, `.vega` | `delta`, `gamma`, `theta`, `vega`                                                            | Same names, flat on the row. The connector's theta and vega units are unseen; ours are TWS's. |
| `option_greeks.option_price`                       | `model_price`                                                                                | Renamed. TWS's model price for `tws`; the price the solved IV reproduces for `computed`.      |
| `option_midpoint_iv`                               | none                                                                                         | Not available from TWS: it has no such tick. Needs Weston's agreement.                        |
| `prior_close`                                      | `close`                                                                                      | Our `get_price_snapshot`'s name.                                                              |
| `option_open_interest`, `option_volume`, the rest  | none                                                                                         | Left out of v1.                                                                               |
| `contract_id`, `contract_id_exs` (inputs)          | `contract_ids`, or `symbol`, `expiry`, `strikes`, `right`, `month`, `trading_class`          | Both ways in (Weston, 2026-12-31): ids as the connector, or the brief's inputs.               |
| none                                               | `greeks_source`, `underlying_price`, `bid_iv`, `ask_iv`, `rate`, `note`, `skipped`, identity | Ours on purpose: the brief asks for the Greeks source and the underlying price.               |

### When TWS goes silent

On 2026-12-31 from about 00:38 to 00:54 New York time (05:38 to 05:54 UTC)
paper TWS sent no market data to any API client.

| What          | Seen                                                                                                                                                                                    |
| ------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Symptom       | Snapshots and streams got no tick and no error code, for futures, stocks and options alike. Contract details, option chains and account reads still answered.                           |
| Cause         | A session of the live account was opened elsewhere (the IBKR phone app). A paper account borrows the live user's market data, and IBKR serves it to one session at a time.              |
| Fix           | Log out of the live session. Closing the app was not enough, and restarting TWS alone did not bring the data back.                                                                      |
| Also at 00:38 | Two calls to the hosted connector's `get_price_snapshot`, seconds before the silence began. They may have contributed; that is not proven, and the live session is the confirmed cause. |

The rule that follows: make no call to the connector's price tools while a
probe or another session depends on TWS market data. A tool cannot tell this
silence from a closed market: both are a line that never ticks.

Not settled by this probe:

- **Delayed data.** Whether a delayed option has a bid and ask, and whether
  model Greeks arrive for it. Nothing on this account is served delayed.
- **The streaming line limit.** A call holds at most 40 option lines and one
  per underlying, for at most 4 s. What TWS does near its limit (100 lines by
  default) was not provoked. Forty contract ids on forty underlyings would be
  80 lines.
- **The rate.** Computed Greeks use one fixed rate, the `TWS_RATE` setting
  (0.04 by default), which each computed row reports as `rate`. TWS's own
  Greeks use a rate table inside TWS that the API does not show. A rate
  curve is deferred to issue 33.
- **Early exercise.** Deep in-the-money American options, where the computed
  fallback is weakest, were not probed.
- **A strike one class lacks.** When two classes list a date and only one
  has a strike, the other class is simply absent from the rows; `skipped`
  names a strike only when no class has it.
- **Stock options in the regular session.** Owed after 09:30 New York time:
  whether model Greeks arrive in time, and computed against TWS Greeks for a
  stock (Black-Scholes, where dividends and early exercise matter).
- **Frozen data as the default.** One run says `TWS_MARKET_DATA_TYPE=2` gives
  a closed market its last bid, ask and model Greeks. Whether it changes
  anything while a market is open was not looked at.

### Held options and the market data type

2026-12-31, 01:37 to 01:41 New York time. The paper book held four futures
options: three on MES (two in the February MS3E class, one in the January
MS4E class) and one on CL (LO). Each was streamed beside 22 options nobody
held: the same classes and expiries at the neighbouring strikes and the
other right, and near-the-money weeklies. Twelve runs, alternating the
market data type, each watched for 6 or 8 s.

| Asked for         | Runs | Held MES options (3)              | Held CL option (1)      | Not held (22)                                    |
| ----------------- | ---- | --------------------------------- | ----------------------- | ------------------------------------------------ |
| 1, live           | 4    | Nothing: no tick, no error        | Greeks in 1.2 to 3.0 s  | All 22, Greeks in 0.9 to 2.4 s                   |
| 3, delayed        | 2    | Nothing: no tick, no error        | Greeks in 1.3 and 3.2 s | All 22 once; 20 once (two weeklies sent nothing) |
| 4, delayed frozen | 4    | All three, Greeks in 0.3 to 1.0 s | Greeks in 0.3 to 1.0 s  | All 22, Greeks in 0.5 to 1.7 s                   |
| 2, frozen         | 2    | All three, Greeks in 0.1 to 1.2 s | Greeks in 0.1 and 0.8 s | The four read all answered; 18 not read          |

- **The label.** Under types 2 and 4 every ticker that reported a type
  reported 1 (live), held or not. So the `data` field says "live" there. For
  a closed market asked as type 2, the tickers reported 2 (see above); what
  type 4 reports for a closed market was not seen.
- **It is not the class, expiry, strike or moneyness.** The same class and
  expiry one strike away, and the other right at the same strike, answered
  under every type.
- **A second subscriber.** With a second API session holding a line on a
  contract nobody held: the first session, joining under type 1, got prices
  and Greeks in 0.9 s once; after cancelling and asking again it got nothing
  in 8 s; on another contract (second session on type 4) it got nothing in
  8 s, twice. Three tries on two contracts. A larger count was cut short
  when TWS stopped at 01:41.
- **Reading, not proven.** When something else already holds a line on a
  contract (another API session, or TWS itself for a position it shows), a
  new type 1 subscriber seems to get only the ticks that follow, not the
  current values; a quiet contract then sends nothing. The frozen types send
  the last known values at once. The held CL option, in a busier market,
  answered under type 1 every time.
- **Bid and ask Greeks.** Wherever model Greeks arrived, bid and ask Greeks
  arrived with them, each with an implied volatility, except a bid IV on
  deep in-the-money calls whose bid is under intrinsic value. The tool
  returns them as `bid_iv` and `ask_iv` on rows whose Greeks are TWS's. How
  their values sit against the model `iv` was not compared before TWS went
  down; that is owed.

What the code does today: nothing different. The session asks for
`TWS_MARKET_DATA_TYPE` (1 by default), so a held, quiet option comes back
with null prices and Greeks and a note. Whether the default becomes 4 is
Weston's decision.

### The tools on paper

`get_option_chain` and `get_option_quotes` called through the MCP client on
2026-12-31 between 00:56 and 01:30 New York time, futures open.

| Check                              | Result                                                                                                                                                                                                                                                        |
| ---------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `get_option_chain`, futures        | MES, ES, ZC, and CL with a month: every row has strikes, and every contract a contract id and a description. In 2.4 to 4.2 s for the default window, 5.4 and 7.3 s for 19 strikes a row (MES, CL). This settles the futures half left open on 2026-12-19.     |
| `get_option_chain`, AAPL, closed   | Expirations but no strikes: the underlying's snapshot takes 11 to 12 s when closed, longer than the 4 s wait. Owed in the regular session.                                                                                                                    |
| `get_option_quotes`, three strikes | MES and ZC, both rights: six rows, all `greeks_source` `tws`, in 1.2 to 2.1 s, the same on an immediate repeat. CL in 1.7 to 3.4 s. ES, one put: 1.3 s.                                                                                                       |
| `get_option_quotes`, 19 strikes    | 38 rows, all `tws`, every `underlying_price` set, in 4.5 to 4.9 s (MES and CL, twice each).                                                                                                                                                                   |
| Joining the chain                  | Contract ids and descriptions equal the chain's on every row (MES, CL, ZC six of six; ES one of one). Strikes were passed as the chain's strings.                                                                                                             |
| A strike with no contract          | CL and AAPL: named in `skipped` once for each right; the other rows are returned.                                                                                                                                                                             |
| AAPL, closed                       | Six rows in 5 to 5.8 s with `close` and `underlying_price`; null Greeks with the reason on all six, or TWS Greeks on the few lines that got them.                                                                                                             |
| Two classes on one date            | CL, 2027-01-14, no `trading_class`: LO rows on CLG7 and XL2 rows on CLH7 in one answer, each with its own class, description and `underlying_price`, in 1.9 s. With `trading_class`: that class only.                                                         |
| By `contract_ids`                  | Five ids from the chain across CL, MES and ZC: five rows in the order given, each with its own symbol, expiry, underlying and magnifier, in 2.3 to 3.3 s. Six MES contracts by id and by symbol gave the same identity fields on six of six.                  |
| Bad `contract_ids`                 | An unknown id beside a good one: one row, one entry in `skipped`. Only unknown ids, or ids with a symbol as well: a readable error, in under 1 s.                                                                                                             |
| Far from the money                 | MES and CL, 15 to 40 contracts spread over the whole listed strike range, ten expiries: on nine of them TWS model Greeks on every row but two (the contracts that never tick), with or without a bid and ask, in 4.2 to 6.7 s. The tenth got them on 8 of 40. |

Computed against TWS Greeks, same contract and moment, computed from the mid
and TWS's underlying price (computed minus TWS, as a share of TWS):

| Root             | Implied vol          | Delta | Vega  | Gamma         | Theta         |
| ---------------- | -------------------- | ----- | ----- | ------------- | ------------- |
| MES, 7 days      | 0.001 to 0.005 lower | ±0.2% | ±0.1% | +1.7 to +3.6% | -5.0 to -6.7% |
| ES, 7 days (one) | 0.001 higher         | +0.3% | 0.0%  | 0.0%          | -3.4%         |
| CL weekly        | within 0.017         | ±0.4% | ±0.2% | +1.3 to +4.2% | -5 to -8%     |
| ZC weekly        | not noted            | ±3%   | ±2.2% | +11 to +17%   | -16 to -21%   |

TWS's model price is not the mid: it sat above it on most rows, by up to a
third of the spread on MES and by more on ZC, whose quotes are wide
overnight. A different price gives a different volatility, and gamma and
theta follow it. Delta and vega agree closely; theta is the loosest, and
part of that gap is likely TWS's own rate and day count, which were not
isolated. Six contracts a root, one moment each.

## Not checked yet

- The roll window: a front future's chain in its last days, and today's
  expiry in the list.
- Option chains for roots other than AAPL, NVDA, MES, ES, CL, ZN, GC, ZC and
  NG; 6E has no connector comparison. Other magnified roots (ZS, ZW) unchecked.
- A refusal other than error 200 for an option contract-details request: only
  seen in the fake.
- Stock option quotes and the AAPL chain in the regular session (see "Option
  quotes" above).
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
