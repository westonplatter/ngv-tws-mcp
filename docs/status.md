# Build status

Which of the ten tools are done, and what is still open. Update this file in
the same commit as each pass. What paper TWS actually returned is recorded in
[tws-findings.md](tws-findings.md); the plan is the
[build brief](specs/ngv-tws-mcp-build-brief.md).

**Last updated 2026-12-09: 4 of 10 tools done.**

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
