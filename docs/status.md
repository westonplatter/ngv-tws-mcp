# Build status

Which of the ten tools are done, and what is still open. Update this file in
the same commit as each pass. What paper TWS actually returned is recorded in
[tws-findings.md](tws-findings.md); the plan is the
[build brief](specs/ngv-tws-mcp-build-brief.md).

**Last updated 2026-12-13: 4 of 10 tools done.**

## The loop

Each tool goes through the same five steps, one tool per pass. Pull requests
are squash-merged, so this file references the pull request, never a branch
commit. A pass starts with `uv run python scripts/probe.py preflight`.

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

| Pass                   | Probe command                            | Must settle                                                                  |
| ---------------------- | ---------------------------------------- | ---------------------------------------------------------------------------- |
| `get_account_balances` | `raw balances`                           | Which rows carry cash, settled cash and accrued interest per currency        |
| `get_price_history`    | `raw history`                            | Bar counts and timing; whether IV bars exist for a future as well as a stock |
| Option tools           | `raw options` (default MES, CL and AAPL) | The list under "Options pass" below                                          |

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

**Carried over from the option chain code in `ngv-dagster`**

| Lesson from the ETL code                                                                  | Effect here                                                     |
| ----------------------------------------------------------------------------------------- | --------------------------------------------------------------- |
| A secant implied-volatility solve diverged on about 30% of CL quotes above 50% volatility | `greeks.py` uses a bracketed solve                              |
| A mid at or under discounted intrinsic has no implied volatility                          | Null Greeks with the reason, as the brief asks                  |
| Quotes with a zero bid or ask are dropped before the mid is taken                         | Same rule for the computed fallback                             |
| Its vega is per 1.00 of volatility; its theta is per calendar day                         | Vega is divided by 100 here to match TWS; theta already matches |
| It needs numpy and scipy                                                                  | `greeks.py` is rewritten in plain Python; no new dependency     |
| Years to expiry run to the expiry timestamp, over 365                                     | Same, if TWS gives the expiry time; otherwise question 5        |
| The CL settles layer holds settle, IV and Greeks for every strike                         | A ready reference for a parity check; question 6                |

**Questions for Weston**

Each has a recommended answer; the pass goes ahead on the recommendation unless
Weston says otherwise before step 3.

| #   | Question                                                                                              | Recommended                                                                           |
| --- | ----------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| 1   | How do probe results come back: pasted into the cloud session, or a Claude session on the Mac?        | Pasted                                                                                |
| 2   | `get_option_chain` on a future with `month` omitted: the front future only, or walk later months too? | Walk forward until `max_expiries` is filled, if the probe shows chains are per future |
| 3   | `trading_class` omitted: every class, or the monthly class only?                                      | Every class, nearest expiry first, each row naming its class                          |
| 4   | Risk-free rate for computed Greeks: keep `TWS_RATE` at 0.04?                                          | Keep 0.04; it is also the ETL's fallback rate                                         |
| 5   | Expiry time when TWS gives none                                                                       | 16:00 New York on the expiry date, labelled approximate                               |
| 6   | Parity check of CL quotes against the `ngv-dagster` settles layer: wanted, and where does it run?     | A one-off script on the Mac after the close; not in CI                                |
| 7   | Open interest in `get_option_quotes`; the brief does not list it                                      | Leave out of v1                                                                       |
| 8   | Largest request `get_option_quotes` accepts in one call                                               | 40 contracts, a readable error beyond                                                 |
| 9   | A stock option position on the paper account, for the positions and risk passes                       | Add one AAPL option before those passes                                               |

## Tools

In the brief's build order.

| Tool                    | Probed | Coded | Tested | Via MCP | PR                                                        | Notes                                                 |
| ----------------------- | ------ | ----- | ------ | ------- | --------------------------------------------------------- | ----------------------------------------------------- |
| `get_connection_status` | yes    | yes   | yes    | yes     | [#6](https://github.com/westonplatter/ngv-tws-mcp/pull/6) | No error test through MCP yet                         |
| `search_contracts`      | yes    | yes   | yes    | yes     | [#6](https://github.com/westonplatter/ngv-tws-mcp/pull/6) |                                                       |
| `get_price_snapshot`    | yes    | yes   | yes    | yes     | [#6](https://github.com/westonplatter/ngv-tws-mcp/pull/6) | Probed in the evening session only                    |
| `get_account_summary`   | yes    | yes   | yes    | yes     | [#7](https://github.com/westonplatter/ngv-tws-mcp/pull/7) | Realized and unrealized P&L come from the ledger rows |
| `get_account_balances`  | no     | no    | no     | no      |                                                           | Next                                                  |
| `get_price_history`     | no     | no    | no     | no      |                                                           |                                                       |
| `get_option_chain`      | no     | no    | no     | no      |                                                           |                                                       |
| `get_option_quotes`     | no     | no    | no     | no      |                                                           | Settles whether Greeks arrive on a snapshot           |
| `get_account_positions` | partly | no    | no     | no      |                                                           | Needs `greeks.py`. The positions request answers      |
| `get_portfolio_risk`    | no     | no    | no     | no      |                                                           | Needs `greeks.py`                                     |

## Supporting pieces

| Piece                                       | State                                                                                  |
| ------------------------------------------- | -------------------------------------------------------------------------------------- |
| Read-only lock, layers 2 and 3, five tests  | Done                                                                                   |
| TWS "Read-Only API" (layer 1) on paper      | Confirmed ticked 2026-12-09 by error 321 on an open-orders read                        |
| Settings from `TWS_*` variables             | Done                                                                                   |
| Futures table (31 roots, 6 aliases)         | Done, verified on paper                                                                |
| Request timeout and readable tool errors    | Done                                                                                   |
| Fake TWS                                    | Contracts, tickers, account summary and a hanging request; no positions or options yet |
| `greeks.py` (Black-76, Black-Scholes, risk) | Not started                                                                            |
| README setup and smoke-test output          | Not started                                                                            |

## Smoke test on paper TWS

From the build brief. Tick a line when it has been run on paper.

- [x] 1. `get_connection_status` shows connected and an account id.
- [x] 2. `search_contracts` for `MES` lists at least two months.
- [x] 3. `get_price_snapshot` for `MES` and for `AAPL` returns a price and the right live or delayed label.
- [ ] 4. `get_option_chain` for `MES` and for `AAPL` returns expirations and strikes.
- [ ] 5. `get_option_quotes` for three strikes returns Greeks and a `greeks_source`.
- [ ] 6. `get_account_positions` and `get_portfolio_risk` run with and without open positions.
- [ ] 7. With TWS "Read-Only API" unchecked, still confirm no tool can send an order (the code lock).

## Paper account test book

On the paper account since 2026-12-09: MES, ES, MCL and CL futures and
futures options, across four option trading classes. No stock or stock option
position yet, so stock options in the positions and risk tools cannot be
checked on paper until one is added.

## Open and deferred

| Item                                                                            | State                                                  |
| ------------------------------------------------------------------------------- | ------------------------------------------------------ |
| `replaceFA` is outside the order lock                                           | Deferred; see [tws-findings.md](tws-findings.md)       |
| Parity comparison with the hosted IBKR connector                                | Deferred until the connector is authenticated          |
| Model Greeks on an option snapshot versus a short stream                        | Unchecked; settle in the `get_option_quotes` pass      |
| Snapshot behaviour when a market is fully closed                                | Unchecked                                              |
| black and isort disagree on import lines of 88 to 160 characters                | Worked around in two test files; repo config unchanged |
| `TWS_REQUEST_TIMEOUT` is not in the build brief's settings list                 | Added in code; brief not updated                       |
| `account.py` is a new module the build brief and `AGENTS.md` layout do not list | Added in code; brief and layout not updated            |
| Default risk-free rate (`TWS_RATE`, 0.04)                                       | Needs Weston's decision before shipping                |
