# ngv-tws-mcp build brief

Dec 9, 2026 · Weston

Build `ngv-tws-mcp`: a local, read-only MCP server that gives Claude futures, futures options, stock options, Greeks and account risk from Interactive Brokers TWS. Read the [spec](https://claude.ai/artifact/SR9mo62adJYyu6nXoPvMqy) and [capability map](https://claude.ai/artifact/Ekrv2HWvfu9ix7tRTZRgz2) first; this brief says how to build it.

## Mission and ground rules

- **Read-only, always.** No tool may place, change, cancel, what-if or exercise an order. The Read-only lock section says how this is locked and tested. If a change would weaken it, stop and ask.
- **Any future, plus stock options.** ES, MES, NQ, MNQ, CL, MCL, GC, ZN and the rest; AAPL, MSFT, GOOGL and other stocks. Nothing in the code may be MES-specific.
- **IBKR tool names.** Where a tool does the same job as one in the hosted IBKR connector, use IBKR's name exactly. The map's tool index is the source of truth for which tools are in v1.
- **Fast to change.** Small modules, thin tool wrappers, tests that run without TWS. Adding a futures root or a tool should be a few lines.
- **No secrets.** TWS holds the login. Nothing to store.
- **Do not guess TWS behaviour.** Where the spec or this brief is silent, test against paper TWS (port 7497) or the fake in `tests/`, and write down what you found.

Weston has not yet answered four open questions at the end of the spec: what "M" meant in his futures list, where the code lives, live or paper as the default port, and a NextGenVol export tool. Build for paper (7497) as the default until told otherwise, and leave the NextGenVol tool out of v1.

## Environment and stack

| Piece      | Choice                                               | Note                                                                                                                             |
| ---------- | ---------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| Language   | Python 3.11 or newer                                 | Tested here on 3.13                                                                                                              |
| TWS client | `ib_async` 3.x                                       | Successor to `ib_insync`; async API                                                                                              |
| MCP SDK    | `mcp` 2.x                                            | `FastMCP` was renamed: `from mcp.server.mcpserver import MCPServer`. Code written for 1.x (`mcp.server.fastmcp`) will not import |
| Transport  | stdio                                                | `server.run("stdio")`; no network port                                                                                           |
| Packaging  | `uv` and `hatchling`                                 | Entry point `ngv-tws-mcp = ngv_tws_mcp.server:main`                                                                              |
| Tests      | `pytest` and `pytest-asyncio`                        | `asyncio_mode = "auto"`                                                                                                          |
| TWS        | Desktop app or IB Gateway, logged in, API sockets on | Paper 7497, live 7496, Gateway 4002 and 4001                                                                                     |

**Starting point.** A first draft is in `/mnt/project-files/ngv-tws-mcp/`: `pyproject.toml`, `config.py`, `connection.py` and `contracts.py`. It has not been run or tested. Use it, fix it, and rename the package to `ngv_tws_mcp` and the project to `ngv-tws-mcp`. Its `connection.py` already has the read-only lock; keep that design.

**Layout**

```text
ngv-tws-mcp/
  pyproject.toml
  README.md
  src/ngv_tws_mcp/
    __init__.py
    config.py        settings from environment variables
    connection.py    one shared read-only TWS session, reconnect, order lock
    contracts.py     futures table, month parsing, contract resolution
    marketdata.py    snapshots and ticker-to-JSON
    greeks.py        Black-76 and Black-Scholes fallback, position and book totals
    server.py        tool definitions only; thin wrappers
  tests/
    fake_ib.py       fake TWS with canned MES, CL, NQ and AAPL data
    test_contracts.py
    test_marketdata.py
    test_greeks.py
    test_readonly.py
    test_tools.py
```

## Modules

Each module owns one concern. `server.py` holds no logic beyond argument handling and calling these.

| Module          | Owns                                                                                                                                                   | Key functions                                                                         |
| --------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------- |
| `config.py`     | `Settings`, read from `TWS_HOST`, `TWS_PORT`, `TWS_CLIENT_ID`, `TWS_MARKET_DATA_TYPE`, `TWS_SNAPSHOT_TIMEOUT`, `TWS_CONNECT_TIMEOUT`, `TWS_ACCOUNT`    | `Settings.from_env()`                                                                 |
| `connection.py` | One shared `IB` session, connected on first use, reconnected if dropped; the order lock                                                                | `Connection.get()`, `make_read_only()`                                                |
| `contracts.py`  | Root-to-exchange table, aliases (6E to EUR), month parsing (`202603`, `H6`, `Mar26`, `front`), resolving futures, stocks, indexes and option contracts | `list_futures`, `resolve_future`, `resolve_underlying`, `option_chains`, `option_for` |
| `marketdata.py` | Turning a TWS ticker into clean JSON: bid, ask, mid, last, close, volume, IV, Greeks, and a `data` field saying live or delayed                        | `get_ticker`, `get_tickers`, `ticker_to_dict`                                         |
| `greeks.py`     | Local fallback Greeks and the position and book maths                                                                                                  | `black76`, `black_scholes`, `position_greeks`, `book_risk`                            |
| `server.py`     | The ten tool functions and `main()`                                                                                                                    | one function per tool                                                                 |

**Behaviours the contracts code must get right**

- **Futures roots.** A symbol in `FUTURES_EXCHANGES` is a future; anything else is a stock. `sec_type` overrides. An unknown root works if the caller passes `exchange`.
- **Front month.** `front` means the nearest unexpired contract. When a root has several trading classes, prefer the one whose class equals the root.
- **Futures options.** Ask TWS for the chain with `reqSecDefOptParams(root, exchange, "FUT", conId)` using the chosen future's conId. The result lists one chain per trading class (for example ES monthly, E1A weekly). The strike list is shared across that class's expirations, so not every (expiry, strike) pair exists. Qualify each contract you quote and drop the ones TWS rejects.
- **Stock options.** Use the SMART chain only; the same chain is repeated per exchange.
- **Multiplier.** Always take it from TWS contract details. Never hardcode it.
- **Ambiguity.** If TWS returns several matches, return an error naming the candidates. Never pick one silently.
- **Errors.** Return a plain message Claude can act on, such as "MES has no contract for 202601. Listed: MESH7 (202703), ...".

**Market data gotcha to verify first.** `reqTickersAsync` takes a snapshot, and TWS often returns no model Greeks on a snapshot. For options, open a short streaming subscription, wait until `modelGreeks` arrives or `TWS_SNAPSHOT_TIMEOUT` passes, then cancel it. Check on paper TWS and write down which approach works. IBKR limits concurrent streaming lines (100 by default), so batch large strike lists and cancel every subscription.

## The ten tools

Tool names are fixed; do not rename them. Each tool returns JSON (a dict or list) with numbers as numbers, never formatted strings, and has a docstring Claude can read: one sentence on what it does, one per argument. Mark every tool read-only with `ToolAnnotations(readOnlyHint=True)`. IBKR's other tools (`get_orders`, `get_trades`, `get_portfolio_allocation`, `get_order_instructions`) are not in v1.

| Tool                    | IBKR name | Inputs                                                                                                                                                        | Returns                                                                                                                  | TWS calls behind it                                    |
| ----------------------- | --------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------ |
| `get_connection_status` | new       | none                                                                                                                                                          | host, port, connected, account ids, market data mode                                                                     | `isConnected`, `managedAccounts`                       |
| `get_account_summary`   | same      | `account`?                                                                                                                                                    | NetLiquidation, InitMarginReq, MaintMarginReq, ExcessLiquidity, AvailableFunds, BuyingPower, UnrealizedPnL, RealizedPnL  | `accountSummaryAsync`                                  |
| `get_account_balances`  | same      | `account`?                                                                                                                                                    | cash, settled cash, accrued interest, per currency                                                                       | `accountValues` or `accountSummaryAsync` by currency   |
| `search_contracts`      | same      | `symbol`, `sec_type`?, `exchange`?                                                                                                                            | matches; for a futures root, every unexpired month with local symbol, month, last trade date, multiplier, conId          | `reqContractDetailsAsync`                              |
| `get_price_snapshot`    | same      | `symbol`, `sec_type`?, `month`?                                                                                                                               | bid, ask, mid, last, close, change, volume, `data` live or delayed                                                       | `reqTickersAsync`                                      |
| `get_price_history`     | same      | `symbol`, `step`?, `period`? or `step_count`?, `outside_rth`?, `security_type`?, `month`?, `exchange`?, `what`? (TRADES, MIDPOINT, OPTION_IMPLIED_VOLATILITY) | OHLCV bars, or IV bars                                                                                                   | `reqHistoricalDataAsync`                               |
| `get_account_positions` | same      | `symbol`?                                                                                                                                                     | per position: contract, quantity, average cost, market price and value, unrealized P&L, contract Greeks, position Greeks | `positions`, `portfolio`, plus option tickers          |
| `get_option_chain`      | new       | `symbol`, `month`?, `trading_class`?, `max_expiries`?, `strikes_around_atm`?                                                                                  | expirations by trading class with days to expiry, strikes near the money, multiplier                                     | `reqSecDefOptParamsAsync`, one underlying ticker       |
| `get_option_quotes`     | new       | `symbol`, `expiry`, `strikes`, `right` (C, P or both), `month`?, `trading_class`?                                                                             | per contract: bid, ask, mid, last, IV, delta, gamma, theta, vega, underlying price, Greeks source                        | `qualifyContractsAsync`, option tickers                |
| `get_portfolio_risk`    | new       | none                                                                                                                                                          | net delta, gamma, theta, vega per underlying and in total, in contracts and in dollars                                   | positions plus option tickers, then `greeks.book_risk` |

A `?` marks an optional argument. Defaults: `sec_type` auto-detected, `month` front, `max_expiries` 6, `strikes_around_atm` 10 each side, `right` both, `step` ONE_DAY, `period` ONE_MONTH, `outside_rth` false, `what` TRADES. `step`, `period`, `step_count` and `outside_rth` take the hosted IBKR connector's names and values (Weston, 2026-12-19).

## Read-only lock

Three layers, any one of which stops an order. Build and test all three.

| Layer      | What                                                                                                                                                                                                                                                                                                                                     | Owner                                   |
| ---------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------- |
| 1. TWS     | "Read-Only API" checked in TWS API settings                                                                                                                                                                                                                                                                                              | Weston, once; document it in the README |
| 2. Session | `connectAsync(..., readonly=True)`                                                                                                                                                                                                                                                                                                       | `connection.py`                         |
| 3. Code    | At startup, replace every order method on the `IB` object (`placeOrder`, `cancelOrder`, `reqGlobalCancel`, `whatIfOrder`, `whatIfOrderAsync`, `bracketOrder`, `oneCancelsAll`, `exerciseOptions`) and on `ib.client` (`placeOrder`, `cancelOrder`, `reqGlobalCancel`, `exerciseOptions`) with a function that raises `ReadOnlyViolation` | `make_read_only()` in `connection.py`   |

The draft `connection.py` already does layers 2 and 3. Check each method name against `ib_async` 3.x with `hasattr` at startup, and fail loudly at startup, not silently, if an expected order method is missing. Do not add a tool that touches orders, even a read-only-looking one such as `whatIfOrder`: it goes through the order path.

**Tests that must exist**

1. After `make_read_only`, calling each blocked method raises `ReadOnlyViolation`.
2. The `Connection` connects with `readonly=True` (assert on the fake's recorded arguments).
3. A source scan: no file except `connection.py` contains `placeOrder`, `whatIf`, `cancelOrder` or `exerciseOptions`.
4. Every registered tool has `readOnlyHint=True`.
5. The tool list equals the ten names in this brief; adding or removing a tool fails the test until the brief and the map change too.

## Greeks and risk maths

**Source order.** Use TWS model Greeks (`ticker.modelGreeks`) when present. If TWS gives none, solve implied volatility from the option's mid price and compute Greeks locally. Every option result carries `greeks_source` of `"tws"` or `"computed"`, so Claude can say which. If the mid price is missing or outside no-arbitrage bounds, return null Greeks and say why; never invent numbers.

**Local models.** Futures options use Black-76 on the futures price F. Stock options use Black-Scholes with a continuous dividend yield (default 0). Both ignore early exercise, so the computed fallback is approximate for American options; label it as such in the tool description. The risk-free rate comes from `TWS_RATE`; ask Weston for a default before shipping, and until then use 0.04 and say so in the README.

Black-76, with time to expiry T in years, volatility σ and rate r:

```latex
d_1 = \frac{\ln(F/K) + \tfrac{1}{2}\sigma^2 T}{\sigma\sqrt{T}} \qquad d_2 = d_1 - \sigma\sqrt{T}
```

```latex
C = e^{-rT}\left[F\,N(d_1) - K\,N(d_2)\right] \qquad P = e^{-rT}\left[K\,N(-d_2) - F\,N(-d_1)\right]
```

```latex
\delta_C = e^{-rT}N(d_1) \quad \delta_P = -e^{-rT}N(-d_1) \quad \gamma = \frac{e^{-rT}\,n(d_1)}{F\sigma\sqrt{T}} \quad \nu = F e^{-rT}\,n(d_1)\sqrt{T}
```

```latex
\theta_C = rC - \frac{F e^{-rT}\,n(d_1)\,\sigma}{2\sqrt{T}} \qquad \theta_P = rP - \frac{F e^{-rT}\,n(d_1)\,\sigma}{2\sqrt{T}}
```

Units to match TWS: theta per calendar day (divide the yearly figure by 365) and vega per 1 volatility point (divide by 100).

**Position and book totals.** For a position of q contracts with option multiplier m and underlying multiplier m_u, underlying price S:

```latex
\Delta_{\text{eq}} = \delta\, q\, \frac{m}{m_u} \qquad \$\Delta = \delta\, q\, m\, S \qquad \Theta_{\$/\text{day}} = \theta\, q\, m \qquad \mathcal{V}_{\$/\text{vol pt}} = \nu\, q\, m
```

- A future counts as delta 1 per contract; a stock as delta 1 per share. Shorts have negative q.
- `get_portfolio_risk` groups by underlying root, so options and futures on MES add up together. ES and MES stay separate rows, compared and netted by dollar delta. Each row carries the TWS multiplier for anyone who wants contract equivalents; positions on one name whose underlying multipliers differ (a stock and a future that share a ticker) are separate rows, so a row never mixes units; the server keeps no table of related instruments (Weston, 2026-12-30).
- Always include a `total` row in dollars: dollar delta, theta, vega.

## Test plan

Tests run with `uv run pytest` in seconds and need no TWS. A fake `IB` (`tests/fake_ib.py`) records how it is called and returns canned data for MES, ES, NQ, MNQ, CL, MCL and AAPL: futures months, option chains with two trading classes, tickers with and without model Greeks, positions, account values and historical bars.

| File                 | Checks                                                                                                                                                                                                                                                                                                                              |
| -------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `test_contracts.py`  | Month parsing table (`202603`, `2026-03`, `Mar26`, `H6`, `MESH6`, `front`, bad input); root to exchange for every listed root; front month skips expired contracts; an unlisted month lists what is available; unknown root without `exchange` fails with a hint; stock versus future detection; ambiguous match returns candidates |
| `test_marketdata.py` | Ticker to JSON, including empty bid and ask; `data` says delayed when market data type is 3 or 4; Greeks source is `tws` when `modelGreeks` exists and `computed` when it does not                                                                                                                                                  |
| `test_greeks.py`     | Put-call parity for Black-76 and Black-Scholes; delta between 0 and 1 for calls; vega and gamma positive; theta negative for long options; implied volatility solve returns the input volatility on a round trip; out-of-bounds mid gives null; book totals add up across a mixed MES, CL and AAPL book                             |
| `test_readonly.py`   | The five lock tests listed in the Read-only lock section                                                                                                                                                                                                                                                                            |
| `test_tools.py`      | Each of the ten tools called through the MCP SDK's in-memory client against the fake: correct output shape, defaults applied, errors come back as readable messages                                                                                                                                                                 |

**Smoke test against paper TWS (port 7497).** Weston or the building agent runs this once and pastes the output into the README:

1. `get_connection_status` shows connected and an account id.
2. `search_contracts` for `MES` lists at least two months.
3. `get_price_snapshot` for `MES` and for `AAPL` returns a price and the right live or delayed label.
4. `get_option_chain` for `MES` and for `AAPL` returns expirations and strikes.
5. `get_option_quotes` for three strikes returns Greeks and a `greeks_source`.
6. `get_account_positions` and `get_portfolio_risk` run with and without open positions.
7. With TWS "Read-Only API" unchecked, still confirm no tool can send an order (the code lock).

## Build order and definition of done

Build in this order, committing after each step with tests passing.

1. **Scaffold.** Rename the package, get `uv sync` and `uv run pytest` working, start the MCP server on stdio with `get_connection_status` only.
2. **Fake TWS and the lock.** `fake_ib.py`, `make_read_only`, and all five read-only tests. Nothing else is built until these pass.
3. **Contracts.** Futures table, month parsing, `search_contracts`.
4. **Quotes and account.** `get_price_snapshot`, `get_account_summary`, `get_account_balances`, `get_price_history`.
5. **Options.** `get_option_chain`, `get_option_quotes`, with the streaming-Greeks check on paper TWS.
6. **Greeks and risk.** `greeks.py`, `get_account_positions`, `get_portfolio_risk`.
7. **README.** Mac setup, TWS settings, the `claude mcp add` command, the smoke test output, a list of known limits.

**Done means**

- All ten tools exist with the exact names above, and no others.
- `uv run pytest` passes with no TWS running.
- The smoke test has run against paper TWS and its output is in the README.
- It works for MES, ES, NQ, MNQ, CL and MCL futures and options, and for AAPL, MSFT and GOOGL options.
- Adding a new futures root takes one line in `contracts.py`, and a test proves it.
- The README says plainly what was not verified.

**Report back with** what was built, what the smoke test showed, anything that behaved differently from this brief (especially Greeks on snapshots and futures option chains), and the questions that are still open. Do not push code to a public repository, and do not connect to a live account without Weston saying so.
