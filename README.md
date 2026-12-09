# ngv-tws-mcp

A local MCP server that gives Claude read-only access to Interactive Brokers TWS:
futures, futures options, stock options, Greeks, positions and account risk. It
never places, changes or cancels an order.

**Status:** base layer only. The package installs and the tooling runs; no tool is
built yet. The build order is in the [build brief](docs/specs/ngv-tws-mcp-build-brief.md).

## Setup

Requires [`uv`](https://docs.astral.sh/uv/) and Python 3.11 or newer.

```bash
uv sync          # install dependencies, including the dev group
uv run pytest    # run the tests; no TWS needed
```

## Commands

| Purpose             | Command                                              |
| ------------------- | ---------------------------------------------------- |
| Tests               | `uv run pytest`                                      |
| Lint / format check | `task lint`                                          |
| Format              | `task fmt`                                           |
| Import check        | `uv run python scripts/check.py`                     |
| IBKR data scan      | `uv run python scripts/ibkr_sensitive_data_check.py` |

To enable the pre-commit hooks once per clone: `trunk git-hooks sync`.

## Configuration

All settings are optional environment variables; see [.env.example](.env.example).
The default port is 7497 (paper TWS). There are no secrets: TWS holds the login.

## Docs

| Doc                                                           | What it covers                                 |
| ------------------------------------------------------------- | ---------------------------------------------- |
| [Build brief](docs/specs/ngv-tws-mcp-build-brief.md)          | How to build it: modules, tools, lock, tests   |
| [Server spec](docs/specs/ngv-tws-mcp-server-spec.md)          | Scope, instruments, safety, Mac setup          |
| [Capability map](docs/specs/ngv-tws-mcp-capability-map.html)  | Tool index and comparison with IBKR's connector |
| [IBKR sample data](docs/ibkr-sample-data.md)                  | Anonymizing account data in anything committed |
| [AGENTS.md](AGENTS.md)                                        | Rules every change must follow                 |

## Not yet verified

Nothing has been run against TWS.

## Dependency notes

`ib-async` is pinned to 3.1.0 (released 2026-12-07). It was adopted on 2026-12-09,
inside the 14-day dependency cooldown, as a deliberate exception: the brief targets
3.x. It brought in `aeventkit` 3.0.1, `anest-asyncio` 2.0.0 and `protobuf` 7.36.2
without a cutoff; everything else was locked with a 2026-11-25 cutoff.
