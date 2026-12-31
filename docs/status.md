# Build status

Which of the ten tools are done, and what is still open. Update this file in
the same commit as each pass. What paper TWS actually returned is recorded in
[tws-findings.md](tws-findings.md); the plan is the
[build brief](specs/ngv-tws-mcp-build-brief.md).

**Last updated 2026-12-31: 8 of 10 tools built; the stock-option half of `get_option_quotes` is owed.**

## The loop

Each tool goes through the same five steps, one tool per pass. Pull requests
are squash-merged, so this file references the pull request, never a branch
commit. A pass starts with `uv run python scripts/probe.py preflight`.

Before the probe, study IBKR's own tool as [parity-loop.md](parity-loop.md)
describes: ours matches its fields first, then adds on top.

| Step    | Meaning                                                            |
| ------- | ------------------------------------------------------------------ |
| Probed  | The TWS calls were tried on paper (port 7497) and the result noted |
| Coded   | The logic and the tool wrapper exist                               |
| Tested  | Success and error tests pass against `tests/fake_ib.py`            |
| Via MCP | The tool was called through the MCP client against paper TWS       |
| PR      | The pull request that landed it                                    |

## Running the loop from a cloud session

Since 2026-12-13 Claude runs point from a cloud session that cannot reach TWS,
so Weston's Mac is the only place a probe can run. Each pass is two round trips,
and nothing is coded before the first one returns.

| Step | Who    | What                                                                                                  | Gate to the next step                        |
| ---- | ------ | ----------------------------------------------------------------------------------------------------- | -------------------------------------------- |
| 1    | Claude | Names the probe for the pass and what it must settle                                                  | The questions for that pass are answered     |
| 2    | Weston | Runs `preflight`, then `scripts/probe.py raw <pass>` on paper, and pastes the output into the session | Output received, with no account id or conId |
| 3    | Claude | Writes the findings, then proposes the tool's JSON output as a sample                                 | Weston approves the sample shape             |
| 4    | Claude | Adds the shapes seen to `tests/fake_ib.py`, codes the tool, tests it, opens a draft pull request      | `uv run pytest` and `task lint` pass         |
| 5    | Weston | Checks out the branch and runs `scripts/probe.py tool <name> '<args>'` on paper; pastes the output    | Output matches the approved sample           |
| 6    | Claude | Fixes what step 5 showed, updates this file, marks the pull request ready                             | Weston merges                                |

`raw` prints no conIds and replaces account ids, so its output is safe to paste.
Run the options probe twice: once in the regular session and once with the
market closed, because the Greeks fallback matters most when TWS sends none.

| Pass                   | Probe command                                  | Must settle                                |
| ---------------------- | ---------------------------------------------- | ------------------------------------------ |
| `get_account_balances` | `raw balances`                                 | Done 2026-12-19, from a session on the Mac |
| `get_price_history`    | `raw history`, `history_edges`, `history_ibkr` | Done 2026-12-19, from a session on the Mac |
| Option tools           | `raw options` (default MES, CL and AAPL)       | The list under "Options pass" below        |

## Options pass

Order confirmed by Weston on 2026-12-13: after `get_account_balances` and
`get_price_history`.

**What `raw options` must settle**

- Trading class names and multipliers per root, weeklies included (MES, CL).
- Whether a future's chain holds only the expirations on that future. If so, a
  front-month chain is close to empty in the last days before expiry.
- How many (expiry, strike) pairs from the shared strike list are real, and
  whether one contract-details request lists exactly the real ones.
- Whether an option's details carry an expiry time and time zone.
- Whether model Greeks arrive on a snapshot, or only on a stream, and how long
  a stream takes. Live and delayed, market open and closed.
- Whether open interest (generic tick 101) arrives on a stream.

**Rules for the computed Greeks**

The server stands alone: TWS is its only data source, and it depends on no
other data vendor or repository. These rules are settled before the pass.

| Rule                                                                      | Why                                                             |
| ------------------------------------------------------------------------- | --------------------------------------------------------------- |
| Implied volatility comes from a bracketed solve                           | An open solve such as secant diverges on high-volatility quotes |
| A mid at or under discounted intrinsic gives null Greeks, with the reason | No volatility prices it; the brief forbids invented numbers     |
| A zero bid or ask means no mid                                            | A one-sided quote is not a price                                |
| Vega is per volatility point and theta per calendar day                   | The units TWS uses, so both sources read alike                  |
| `greeks.py` is plain Python                                               | No new dependency                                               |
| Years to expiry run to the expiry timestamp, over 365                     | If TWS gives the expiry time; otherwise question 5              |

**Questions for Weston**

Each has a recommended answer; the pass goes ahead on the recommendation unless
Weston says otherwise before step 3.

| #   | Question                                                                                              | Recommended                                                                           |
| --- | ----------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| 1   | How do probe results come back: pasted into the cloud session, or a Claude session on the Mac?        | Pasted                                                                                |
| 2   | `get_option_chain` on a future with `month` omitted: the front future only, or walk later months too? | Walk forward until `max_expiries` is filled, if the probe shows chains are per future |
| 3   | `trading_class` omitted: every class, or the monthly class only?                                      | Every class, nearest expiry first, each row naming its class                          |
| 4   | Risk-free rate for computed Greeks: keep `TWS_RATE` at 0.04?                                          | Keep 0.04, stated in the README                                                       |
| 5   | Expiry time when TWS gives none                                                                       | 16:00 New York on the expiry date, labelled approximate                               |
| 6   | Open interest in `get_option_quotes`; the brief does not list it                                      | Leave out of v1                                                                       |
| 7   | Largest request `get_option_quotes` accepts in one call                                               | 40 contracts, a readable error beyond                                                 |
| 8   | A stock option position on the paper account, for the positions and risk passes                       | Add one AAPL option before those passes                                               |

## Tools

In the brief's build order.

| Tool                    | Probed | Coded | Tested | Via MCP | PR                                                          | Notes                                                 |
| ----------------------- | ------ | ----- | ------ | ------- | ----------------------------------------------------------- | ----------------------------------------------------- |
| `get_connection_status` | yes    | yes   | yes    | yes     | [#6](https://github.com/westonplatter/ngv-tws-mcp/pull/6)   | No error test through MCP yet                         |
| `search_contracts`      | yes    | yes   | yes    | yes     | [#6](https://github.com/westonplatter/ngv-tws-mcp/pull/6)   |                                                       |
| `get_price_snapshot`    | yes    | yes   | yes    | yes     | [#6](https://github.com/westonplatter/ngv-tws-mcp/pull/6)   | Probed in the evening session only                    |
| `get_account_summary`   | yes    | yes   | yes    | yes     | [#7](https://github.com/westonplatter/ngv-tws-mcp/pull/7)   | Realized and unrealized P&L come from the ledger rows |
| `get_account_balances`  | yes    | yes   | yes    | yes     | [#20](https://github.com/westonplatter/ngv-tws-mcp/pull/20) | Reads account updates; fields match IBKR's tool       |
| `get_price_history`     | yes    | yes   | yes    | yes     | [#24](https://github.com/westonplatter/ngv-tws-mcp/pull/24) | IBKR's inputs; not compared with the connector        |
| `get_option_chain`      | yes    | yes   | yes    | partly  | [#25](https://github.com/westonplatter/ngv-tws-mcp/pull/25) | Via MCP: AAPL 12-19, futures 12-31; AAPL open owed    |
| `get_option_quotes`     | yes    | yes   | yes    | partly  | [#31](https://github.com/westonplatter/ngv-tws-mcp/pull/31) | A short stream. Via MCP: futures; stock options owed  |
| `get_account_positions` | partly | no    | no     | no      |                                                             | Needs `greeks.py`. The positions request answers      |
| `get_portfolio_risk`    | no     | no    | no     | no      |                                                             | Needs `greeks.py`                                     |

## Supporting pieces

| Piece                                       | State                                                                                                                                                |
| ------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| Read-only lock, layers 2 and 3, five tests  | Done                                                                                                                                                 |
| TWS "Read-Only API" (layer 1) on paper      | Confirmed ticked 2026-12-09 by error 321 on an open-orders read                                                                                      |
| Settings from `TWS_*` variables             | Done                                                                                                                                                 |
| Futures table (31 roots, 6 aliases)         | Done, verified on paper                                                                                                                              |
| Request timeout and readable tool errors    | Done                                                                                                                                                 |
| Fake TWS                                    | Contracts, tickers, account summary, account updates (one stream at a time, row by row), option chains, quotes, hanging requests; no positions yet   |
| `greeks.py` (Black-76, Black-Scholes, risk) | Done: [#23](https://github.com/westonplatter/ngv-tws-mcp/pull/23) (pricing), then [#28](https://github.com/westonplatter/ngv-tws-mcp/pull/28) (book) |
| README setup and smoke-test output          | Not started                                                                                                                                          |

## Smoke test on paper TWS

From the build brief. Tick a line when it has been run on paper.

- [x] 1. `get_connection_status` shows connected and an account id.
- [x] 2. `search_contracts` for `MES` lists at least two months.
- [x] 3. `get_price_snapshot` for `MES` and for `AAPL` returns a price and the right live or delayed label.
- [ ] 4. `get_option_chain` for `MES` and for `AAPL` returns expirations and strikes. 2026-12-19 (Saturday), through MCP on
      paper: AAPL returned expirations and strikes; MES, CL and ES returned expirations but no strike window, because TWS
      sent no futures price within the wait. Not ticked: rerun in the regular session. 2026-12-31, overnight: MES, ES, ZC
      and CL returned strikes, contract ids and descriptions; AAPL, closed, returned no strikes. Still owed: AAPL in the
      regular session.
- [ ] 5. `get_option_quotes` for three strikes returns Greeks and a `greeks_source`. 2026-12-31, overnight, through MCP on
      paper: MES, CL, ZC and ES returned TWS Greeks on every row; AAPL, closed, returned closes and null Greeks with the
      reason. Not ticked: run AAPL in the regular session.
- [ ] 6. `get_account_positions` and `get_portfolio_risk` run with and without open positions.
- [ ] 7. With TWS "Read-Only API" unchecked, still confirm no tool can send an order (the code lock).

## Paper account test book

On the paper account since 2026-12-09: MES, ES, MCL and CL futures and
futures options, across four option trading classes. No stock or stock option
position yet, so stock options in the positions and risk tools cannot be
checked on paper until one is added.

## Open and deferred

| Item                                                                            | State                                                                                                 |
| ------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `replaceFA` is outside the order lock                                           | Deferred; see [tws-findings.md](tws-findings.md)                                                      |
| Parity comparison with the hosted IBKR connector                                | Done for `get_account_balances` and `get_option_chain`; four built tools to go                        |
| Model Greeks on an option snapshot versus a short stream                        | Settled 2026-12-31: a short stream; a snapshot ends after 11 s; [tws-findings.md](tws-findings.md)    |
| `get_option_quotes` for stock options in the regular session                    | Owed; run AAPL after 09:30 New York on a trading day. Closed AAPL gave closes and almost no Greeks    |
| `get_option_quotes` on delayed data                                             | Unverified: nothing on the paper account is served delayed any more                                   |
| `get_option_quotes` holds streaming lines (40 options and their underlyings)    | For 4 s at most. Needs Weston's agreement; server spec amended in the same PR. Limit not provoked     |
| `option_midpoint_iv`, a field of the IBKR connector's snapshot                  | Left out: TWS has no such tick. Needs Weston's agreement                                              |
| Paper TWS market data goes silent while a live session is open elsewhere        | Seen 2026-12-31: no ticks, no error. Log out of that session; [tws-findings.md](tws-findings.md)      |
| Held, quiet options send nothing under data type 1; types 2 and 4 answer        | Seen 2026-12-31 on held MES options. Default stays 1 for now; [tws-findings.md](tws-findings.md)      |
| `get_option_quotes`: model Greeks can take longer than the 4 s wait             | Seen once on 40 wide-range MES lines; those rows are computed; [tws-findings.md](tws-findings.md)     |
| Frozen data (`TWS_MARKET_DATA_TYPE=2`) for a closed market                      | One run gave closed AAPL options a bid, ask and model Greeks. Default stays 1; Weston's call          |
| Snapshot behaviour when a market is fully closed                                | Seen 2026-12-19: futures close in 12 to 14 s or never; see [tws-findings.md](tws-findings.md)         |
| `get_option_chain` in the regular session                                       | Futures windows, ids and descriptions seen 2026-12-31. Owed: AAPL, and today's expiry in the list     |
| `get_option_chain` roll window, and roots beyond the nine in tws-findings       | Unchecked                                                                                             |
| `get_option_chain` `regular` beyond the nine roots compared                     | Unproven (6E: no connector comparison; ZS, ZW unchecked); a rule, not a TWS field                     |
| `get_option_chain` request count: ~20 a second                                  | Needs Weston's decision: AAPL 50 expiries takes 15 s; options in the PR                               |
| black and isort disagree on import lines of 88 to 160 characters                | Worked around in two test files; repo config unchanged                                                |
| `TWS_REQUEST_TIMEOUT` is not in the build brief's settings list                 | Added in code; brief not updated                                                                      |
| `account.py` is a new module the build brief and `AGENTS.md` layout do not list | Added in code; brief and layout not updated                                                           |
| Default risk-free rate (`TWS_RATE`, 0.04)                                       | Fixed in v1 (2026-12-31); a curve is [#33](https://github.com/westonplatter/ngv-tws-mcp/issues/33)    |
| `get_account_balances` on a live trading account                                | Unchecked; confirm account updates answer the same way                                                |
| `get_account_balances` with a second currency, and with several accounts        | Unchecked; several accounts fail safe in the fake, not on TWS; see [tws-findings.md](tws-findings.md) |
| `settled_cash` matches IBKR's connector on one comparison only                  | Recheck with a trade settling on paper, on a weekday                                                  |
| Computed Greeks: early exercise, dividends, TWS's own rate                      | Unverified; yield 0. Futures options compared with TWS 2026-12-31; stock options owed                 |
| `book_risk` on paper: stock rows, a second currency, real multipliers           | Unverified; tested on made-up figures. Waits for `get_portfolio_risk`                                 |
| `get_price_history` not compared with the connector                             | Its market data refused every call on 2026-12-19; compare bar field names and values when it answers  |
| `get_price_history` pacing limits and delayed-history lag                       | Unseen; the lag needs an open market. See [tws-findings.md](tws-findings.md)                          |
