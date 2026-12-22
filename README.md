# ngv-tws-mcp

An [MCP](https://modelcontextprotocol.io) server that lets Claude read your
Interactive Brokers account through the TWS desktop app:

- quotes
- option chains
- Greeks
- positions
- account risk

Works across futures, futures options, stocks and stock options.

> **Status: in progress.** Seven of the ten tools below are built and checked
> against paper TWS. See [build status](docs/status.md) for each tool.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/capability-map-dark.svg">
  <img src="docs/assets/capability-map-light.svg" alt="Capability map. Claude talks to the ngv-tws-mcp server over stdio, the server talks to the TWS desktop app over a local socket, and TWS talks to IBKR. Ten read-only tools cover connection status, account summary and balances, contract search, price snapshots and history, positions, option chains, option quotes with Greeks, and portfolio risk, for futures, futures options, stock options, stocks and indexes. Three locks keep it read-only: the TWS Read-Only API setting, a read-only API session, and order methods removed in code.">
</picture>

## Requirements

- TWS or IB Gateway, logged in, with API sockets enabled.
- [`uv`](https://docs.astral.sh/uv/) and Python 3.11 or newer.
- IBKR market data subscriptions for live quotes. Without them, quotes arrive
  delayed and are labelled as such.

Setup instructions will be added once the server runs. Settings are optional
environment variables, listed in [.env.example](.env.example); the default port is
7497 (paper TWS).

## Development

```bash
uv sync          # install dependencies, including the dev group
uv run pytest    # run the tests; no TWS needed
```

| Purpose             | Command                                              |
| ------------------- | ---------------------------------------------------- |
| Lint / format check | `task lint`                                          |
| All linters         | `task lint-all`                                      |
| Security scans      | `task security`                                      |
| Format              | `task fmt`                                           |
| Import check        | `uv run python scripts/check.py`                     |
| IBKR data scan      | `uv run python scripts/ibkr_sensitive_data_check.py` |

Tool versions are pinned in `mise.toml`. Install [mise](https://mise.jdx.dev), then run
`mise trust && mise install`. Tasks call the tools by name, so activate mise in your
shell or prefix commands with `mise exec --`.

To enable the git hooks once per clone: `task hooks`.

The image above is generated. To change it, edit the content tables in
`scripts/capability_map_svg.py` and run `uv run python scripts/capability_map_svg.py`.
When a tool lands, add its name to `BUILT` there so the map shows it as built.

| Doc                                                          | What it covers                                 |
| ------------------------------------------------------------ | ---------------------------------------------- |
| [Build brief](docs/specs/ngv-tws-mcp-build-brief.md)         | How it is being built: modules, tools, tests   |
| [Server spec](docs/specs/ngv-tws-mcp-server-spec.md)         | Scope, instruments, safety                     |
| [Capability map](docs/specs/ngv-tws-mcp-capability-map.html) | The original interactive version of the image  |
| [IBKR sample data](docs/ibkr-sample-data.md)                 | Anonymizing account data in anything committed |
| [AGENTS.md](AGENTS.md)                                       | Rules every change must follow                 |

### Dependency notes

`ib-async` is pinned to 3.1.0 (released 2026-12-07). It was adopted on 2026-12-09,
inside the project's 14-day dependency cooldown, as a deliberate exception. It
brought in `aeventkit` 3.0.1, `anest-asyncio` 2.0.0 and `protobuf` 7.36.2 without a
cutoff; everything else was locked with a 2026-11-25 cutoff.

## Disclaimer

This project is not affiliated with Interactive Brokers. It reads account data and
computes risk figures for information only; check anything that matters against TWS.
