# ngv-tws-mcp server spec

Dec 2, 2026 · Weston

A small Python MCP server runs on Weston's Mac, connects to the TWS desktop app over the API socket, and gives Claude read-only access to futures, futures options, stock options, Greeks, positions and account risk. It never places, changes or cancels orders.

## Goal and scope

- **Any listed future and its options:** ES, MES, NQ, MNQ, CL, MCL, GC, ZN and the rest, with the right exchange, multiplier and contract month picked automatically.
- **Options on stocks and ETFs:** AAPL, MSFT, GOOGL, SPY and so on, through IB's SMART routing.
- **Greeks everywhere:** per-contract IV, delta, gamma, theta, vega, plus position-level and per-underlying totals in dollars.
- **Built for fast iteration:** small modules, one file per concern, offline tests with a fake TWS, so adding a tool or a symbol is a few-line change.
- **Read-only:** enforced in TWS, in the API session, and in code.

## Instruments and contract resolution

You name a symbol; the server works out what it is. A root in the futures table is treated as a future; anything else is a stock or ETF. Either can be forced with `sec_type`.

| Instrument                   | IB type | Example input                  | How it resolves                                                                                                                                                   | Multiplier source                                                   |
| ---------------------------- | ------- | ------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------- |
| Future                       | FUT     | `MES`, `/CL`, `NQ Mar26`       | Root to exchange table (CME, CBOT, NYMEX, COMEX), then all listed months from TWS, nearest unexpired by default                                                   | TWS contract details (MES 5, ES 50, NQ 20, MNQ 2, CL 1000, MCL 100) |
| Futures option               | FOP     | `MES` + expiry + strike + C/P  | Option chain asked for against the chosen future's conId on its exchange; trading class picks quarterly, weekly or daily series (for example ES vs E1A, CL vs LO) | TWS chain data                                                      |
| Stock option                 | OPT     | `AAPL` + expiry + strike + C/P | Underlying qualified on SMART; chain from SMART                                                                                                                   | 100, from TWS                                                       |
| Stock or ETF                 | STK     | `AAPL`, `SPY`                  | Qualified on SMART, USD                                                                                                                                           | 1                                                                   |
| Index (for reference quotes) | IND     | `SPX`, `VIX`                   | Qualified on CBOE                                                                                                                                                 | n/a                                                                 |

Contract months are accepted as `202603`, `2026-03`, `Mar26`, `H6`, `MESH6` or `front`. A root missing from the exchange table still works if the call passes `exchange`; adding it to the table is a one-line change. Common aliases map to IB roots (6E to EUR, 6J to JPY).

## Tools

Ten tools, all read-only. Where a tool does the same job as one in the hosted IBKR connector, it uses IBKR's name; the rest follow the same `get_` style. Each returns structured JSON that Claude can quote, chart or pass to NextGenVol.

| Tool                    | Same name in IBKR connector | Inputs                                                                                                                 | Returns                                                                                                                                  |
| ----------------------- | --------------------------- | ---------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `get_connection_status` | no                          | none                                                                                                                   | TWS host and port, connected or not, account ids, market data mode (live or delayed)                                                     |
| `get_account_summary`   | yes                         | account (optional)                                                                                                     | Net liquidation, initial and maintenance margin, excess liquidity, available funds, buying power, realized and unrealized P&L            |
| `get_account_balances`  | yes                         | account (optional)                                                                                                     | Cash by currency, settled cash, accrued interest                                                                                         |
| `search_contracts`      | yes                         | symbol, sec_type, exchange (optional)                                                                                  | Matching contracts; for a futures root, every listed month with local symbol (MESH6), contract month, last trade date, multiplier, conId |
| `get_price_snapshot`    | yes                         | symbol, sec_type, month (futures)                                                                                      | Bid, ask, mid, last, close, change, volume, and whether the data is live or delayed                                                      |
| `get_price_history`     | yes                         | symbol, month, IBKR's step, period or step_count, outside_rth, security_type and exchange, what (trades, midpoint, IV) | OHLCV bars, or the option IV history for the underlying                                                                                  |
| `get_account_positions` | yes                         | symbol (optional)                                                                                                      | Every position: quantity, average cost, market price and value, unrealized P&L, per-contract Greeks and position Greeks                  |
| `get_option_chain`      | no                          | symbol, month (futures), trading_class, max_expiries, strikes_around_atm                                               | Expirations grouped by trading class with days to expiry, strikes centred on the underlying price, multiplier                            |
| `get_option_quotes`     | no                          | symbol, expiry, strikes, right (C, P or both), month, trading_class; or contract_ids                                   | Per contract: bid, ask, mid, last, IV, delta, gamma, theta, vega, underlying price                                                       |
| `get_portfolio_risk`    | no                          | none                                                                                                                   | Net delta, gamma, theta and vega per underlying and in total, in contracts and in dollars                                                |

IBKR's other four tools (`get_portfolio_allocation`, `get_orders`, `get_trades`, `get_order_instructions`) are not in v1. If both servers are on at once, Claude keeps them apart by server name, so matching tool names don't clash.

## Greeks and position risk

Per-contract Greeks come from TWS's own option model (the same numbers TWS shows in its option chain). If TWS returns none, which happens with delayed data or outside trading hours, the server computes them locally from the option's mid price: Black-76 for futures options, Black-Scholes for stock options. Every result says which source it used.

TWS quotes Greeks per unit of the underlying: theta per calendar day, vega per 1 point of implied volatility. Position totals scale them by quantity q and multiplier m:

```latex
\Delta_{\text{position}} = \delta \cdot q \cdot \frac{m_{\text{option}}}{m_{\text{underlying}}} \qquad \$\Delta = \delta \cdot q \cdot m_{\text{option}} \cdot S
```

```latex
\Theta_{\$/\text{day}} = \theta \cdot q \cdot m_{\text{option}} \qquad \mathcal{V}_{\$/\text{vol pt}} = \nu \cdot q \cdot m_{\text{option}} \qquad \Gamma_{\text{position}} = \gamma \cdot q \cdot \frac{m_{\text{option}}}{m_{\text{underlying}}}
```

- Futures count as delta 1 per contract. Stocks count as delta 1 per share, so 3 AAPL calls at 0.40 delta show as 120 share-equivalents.
- `get_portfolio_risk` groups by the underlying root, so MES futures, MES quarterly options and MES weeklies all add up under MES. ES and MES stay separate rows, compared and netted by dollar delta. Each row carries the TWS multiplier for anyone who wants contract equivalents; positions on one name whose underlying multipliers differ (a stock and a future that share a ticker) are separate rows, so a row never mixes units; the server keeps no table of related instruments.
- Dollar delta lets mixed books be compared: 2 short NQ puts and 100 AAPL shares land on the same scale.

## Safety

Three independent locks keep it read-only; any one of them alone blocks orders.

1. **TWS setting:** "Read-Only API" stays checked in TWS, so TWS itself rejects any order from an API client.
2. **API session:** the server connects with `readonly=True`.
3. **Code:** at startup, every order method (place, cancel, global cancel, what-if, exercise) is replaced with one that raises an error, and a test checks this. There is no order tool to call.

Other rules:

- It listens only to Claude on the same Mac over stdio. No network port is opened.
- It uses its own API client id (17 by default), so it never collides with other API apps.
- No credentials are stored; TWS holds the login.
- Market data requests are snapshots, so it does not hold streaming lines that count against IB's market data line limit. The one exception is `get_option_quotes`: TWS sends model Greeks on a snapshot only as it ends, about 11 seconds in, so that tool opens one streaming line per contract (40 at most) and one per underlying, reads them for at most `TWS_SNAPSHOT_TIMEOUT` seconds, and cancels every line before it answers, on success, error or timeout.

## Architecture and iteration

Python 3.11+, [ib_async](https://github.com/ib-api-reloaded/ib_async) for the TWS socket, the official MCP Python SDK for the server, managed with `uv`. Each file owns one concern, so most changes touch one file.

| File            | Owns                                                                                  | Typical change                       |
| --------------- | ------------------------------------------------------------------------------------- | ------------------------------------ |
| `config.py`     | Host, port, client id, market data mode, timeouts, all from environment variables     | Switch to paper (7497) or IB Gateway |
| `connection.py` | One shared connection, auto-reconnect, the read-only lock                             | Rarely touched                       |
| `contracts.py`  | Futures exchange table, month parsing, resolving futures, stocks and option contracts | Add a futures root or alias          |
| `marketdata.py` | Snapshot quotes and turning a TWS ticker into clean JSON                              | Add a field, such as open interest   |
| `greeks.py`     | Local Black-76 and Black-Scholes fallback, position and portfolio totals              | Change how risk is grouped           |
| `server.py`     | Tool definitions: thin wrappers that call the modules above                           | Add or rename a tool                 |
| `tests/`        | A fake TWS with canned MES, CL and AAPL data, so tests run without TWS open           | Add a case for a new tool            |

Iteration loop: edit a file, run `uv run pytest` (seconds, no TWS needed), then reconnect the server in Claude (`/mcp` in Claude Code, or restart Claude Desktop) and try it against TWS. A new tool is one decorated function in `server.py`.

## Mac setup

About 10 minutes, once.

1. In TWS, open Global Configuration, then API, then Settings. Check "Enable ActiveX and Socket Clients", keep "Read-Only API" checked, set the socket port (7496 live, 7497 paper), and allow connections from 127.0.0.1 only.
2. Install `uv`: `curl -LsSf https://astral.sh/uv/install.sh | sh` (or `brew install uv`).
3. Put the project folder somewhere permanent, such as `~/code/ngv-tws-mcp`, and run `uv sync` there.
4. Register it with Claude Code: `claude mcp add ngv-tws-mcp --scope user -- uv --directory ~/code/ngv-tws-mcp run ngv-tws-mcp`. For Claude Desktop, add the same command to `claude_desktop_config.json`.
5. With TWS open and logged in, ask Claude for `get_connection_status`, then "show my positions with Greeks".

This only works from Claude running on the Mac. Claude on the web or phone can't reach TWS on localhost. Live CME and OPRA quotes need the matching IBKR market data subscriptions; without them, quotes arrive 15 minutes delayed and are labelled as such.

## Out of scope for v1

- Placing, changing or cancelling orders.
- What-if margin on a proposed trade. TWS computes it through the order path, so it stays off until the read-only design is extended on purpose.
- Streaming quotes and alerts. v1 answers on request and keeps no subscription open between calls.
- Index options (SPX, XSP, NDX). Easy to add later through the same OPT path.

## Open questions

- [ ] Your list had "M". Did you mean MNQ, M2K (micro Russell) or M6E (micro euro)? All three are in the exchange table either way.
- [ ] Should the code live in a private GitHub repo in your account, or as a folder in this project's files?
- [ ] Default to live TWS (7496) or paper (7497)?
- [ ] Add a tool that sends current positions straight to NextGenVol as a structure for payoff graphs?
