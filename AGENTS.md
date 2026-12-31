# ngv-tws-mcp

A local, read-only MCP server that gives Claude futures, futures options, stock
options, Greeks and account risk from Interactive Brokers TWS.

This file holds the rules every change must follow. The design lives in
`docs/specs/`: read the [build brief](docs/specs/ngv-tws-mcp-build-brief.md) before
writing code and the [server spec](docs/specs/ngv-tws-mcp-server-spec.md) for scope.
Before building or changing a tool, read the [parity loop](docs/parity-loop.md): match
IBKR's hosted connector first, then add on top.

## Non-negotiables

- **Read-only, always.** No tool may place, change, cancel, what-if or exercise an
  order. The lock has three layers (TWS setting, `readonly=True` session, order
  methods replaced in `connection.py`) and five tests in `tests/test_readonly.py`.
  If a change would weaken any of them, stop and ask.
- **Tool names are fixed.** The ten tools in the brief, with those exact names, and
  no others. Adding, removing or renaming one means changing the brief and the
  capability map first.
- **Scope.** Do not change anything beyond what was explicitly requested. When in
  doubt, do less.
- **Nothing instrument-specific.** Any future and any stock option must work.
  Multipliers come from TWS contract details, never from a constant.
- **Do not guess TWS behaviour.** Where the docs are silent, test against paper TWS
  (port 7497) or `tests/fake_ib.py` and write down what you found.
- **Accounts.** Never connect to a live account (7496, 4001) unless Weston says so.
  The repository is public: commit nothing account-specific.
- **Brokerage data.** Never commit real IBKR account IDs, conids, or exec/order/
  transaction IDs, including in pasted smoke-test output. Use the anonymized
  patterns and scan before staging. See [ibkr-sample-data.md](docs/ibkr-sample-data.md).
- **Secrets.** There are none: TWS holds the login. Do not add any.
- **Python.** Always `uv run python`. Imports at the top of the file, type hints
  everywhere. `server.py` holds tool wrappers only; logic lives in the other modules.
  New and upgraded dependencies honor the 14-day cooldown:
  `uv add <pkg> --exclude-newer "$(date -u -v-14d +%Y-%m-%d)"`.
- **Tests run without TWS.** `uv run pytest` must pass in seconds with TWS closed.
- **Commits and PRs.** Every commit and every PR title is a Conventional Commit;
  release-please parses them. Sign off commits (`git commit -s`).

## Quick commands

| Purpose                  | Command                                               |
| ------------------------ | ----------------------------------------------------- |
| Install tools            | `mise trust && mise install`                          |
| Install                  | `uv sync`                                             |
| Enable git hooks (once)  | `task hooks`                                          |
| Tests                    | `uv run pytest` (or `task test -- -k greeks -v`)      |
| Lint / format check      | `task lint`                                           |
| All linters              | `task lint-all`                                       |
| Security scans           | `task security`                                       |
| Apply fixes and format   | `task fmt`                                            |
| Import check (all / one) | `uv run python scripts/check.py [ngv_tws_mcp.greeks]` |
| IBKR data scan (staged)  | `uv run python scripts/ibkr_sensitive_data_check.py`  |
| Run the server (stdio)   | `uv run ngv-tws-mcp`                                  |

## Layout

| Path                            | Owns                                                        |
| ------------------------------- | ----------------------------------------------------------- |
| `src/ngv_tws_mcp/config.py`     | `Settings`, read from `TWS_*` environment variables         |
| `src/ngv_tws_mcp/connection.py` | One shared read-only TWS session, reconnect, the order lock |
| `src/ngv_tws_mcp/contracts.py`  | Futures table, month parsing, contract resolution           |
| `src/ngv_tws_mcp/marketdata.py` | Snapshots and ticker-to-JSON                                |
| `src/ngv_tws_mcp/greeks.py`     | Black-76 and Black-Scholes fallback, position and book risk |
| `src/ngv_tws_mcp/server.py`     | Tool definitions only                                       |
| `tests/fake_ib.py`              | Fake TWS with canned data                                   |
| `docs/specs/`                   | Build brief, server spec, capability map                    |

Only `__init__.py` exists so far; the modules land in the brief's build order.

## Worktrees

A new worktree starts with no `.venv` and none of the ignored local files.

```bash
git worktree add ../tws-mcp-<branch> -b <branch>
cd ../tws-mcp-<branch>
mise trust
uv sync
cp -f ../tws-mcp/.env ../tws-mcp/.envrc ../tws-mcp/.mcp.json . 2>/dev/null
```

- **`.mcp.json`** holds an absolute `--directory` path. Point it at the new
  worktree, or the MCP server keeps running the main checkout's code.
- **`TWS_CLIENT_ID`** must differ per worktree when more than one server
  connects to paper TWS at once. TWS refuses a client id already in use (error 326).
- **Git hooks** are shared: `task hooks` sets `core.hooksPath` for every worktree. One
  whose branch lacks `.githooks/` runs no hooks, including the IBKR check, so merge
  main into it before committing.
- **Remove** with `git worktree remove ../tws-mcp-<branch>`.

## Issues

GitHub issues track work for this repo: `gh issue list`, `gh issue create`. Do not
file tws-mcp work in Beads (`bd`), which the other ngv-\* repos use.
