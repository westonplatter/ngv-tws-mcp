"""Probe paper TWS: a preflight check, or one ngv-tws-mcp tool called through the MCP client.

Paper ports only (7497, 4002). Output can hold real account ids and conIds:
anonymize it before it goes into a file in this repository.

    uv run python scripts/probe.py preflight
    uv run python scripts/probe.py tool search_contracts '{"symbol": "MES"}'
"""

import asyncio
import json
import logging
import os
import socket
import sys
import time
from typing import Any

PAPER_PORTS = {7497, 4002}
PORT = int(os.environ.get("TWS_PORT", "7497"))
if PORT not in PAPER_PORTS:
    sys.exit(f"refusing port {PORT}: paper only ({sorted(PAPER_PORTS)})")
os.environ["TWS_PORT"] = str(PORT)
os.environ.setdefault("TWS_CLIENT_ID", "71")

from ib_async import Stock  # noqa: E402  (the port guard and env come first)
from mcp import Client  # noqa: E402

from ngv_tws_mcp import server  # noqa: E402

ACCOUNT_WAIT = 8.0
READ_ONLY_ERROR = 321


def report(name: str, ok: bool | None, detail: str) -> None:
    mark = {True: "ok  ", False: "FAIL", None: "info"}[ok]
    print(f"{mark}  {name}: {detail}")


async def timed(awaitable: Any, wait: float) -> tuple[Any, float, bool]:
    """Await with a timeout. Returns (result, seconds, timed_out)."""
    start = time.perf_counter()
    try:
        result = await asyncio.wait_for(awaitable, wait)
    except TimeoutError:
        return None, time.perf_counter() - start, True
    return result, time.perf_counter() - start, False


async def preflight() -> int:
    """Check what every pass depends on. Exit code 1 if a hard requirement fails."""
    logging.disable(logging.INFO)
    host = server.conn.settings.host
    try:
        socket.create_connection((host, PORT), timeout=2).close()
    except OSError as exc:
        report("port", False, f"{host}:{PORT} is closed ({exc}). Enable the API socket in TWS.")
        return 1
    report("port", True, f"{host}:{PORT} is open")

    ib = await server.conn.get()
    errors: list[tuple[int, str]] = []
    ib.errorEvent += lambda _req, code, msg, _contract: errors.append((code, msg))

    accounts = list(ib.managedAccounts())
    paper = bool(accounts) and all(a.startswith("D") for a in accounts)
    report("paper account", paper, f"{len(accounts)} account(s), {'all' if paper else 'NOT all'} with the paper prefix D")
    if not paper:
        return 1

    _, secs, late = await timed(ib.reqCurrentTimeAsync(), 4)
    report("server time", not late, f"{secs:.2f}s")

    details, secs, late = await timed(ib.reqContractDetailsAsync(Stock("AAPL", "SMART", "USD")), 6)
    report("contract details", bool(details), f"{len(details or [])} row(s) in {secs:.2f}s")

    # Account data first: after error 321 the open-orders read never completes.
    rows, secs, late = await timed(ib.accountSummaryAsync(), ACCOUNT_WAIT)
    report("account summary", None, f"no reply in {secs:.1f}s" if late else f"{len(rows or [])} row(s) in {secs:.2f}s")
    rows, secs, late = await timed(ib.reqPositionsAsync(), ACCOUNT_WAIT)
    report("positions", None, f"no reply in {secs:.1f}s" if late else f"{len(rows or [])} position(s) in {secs:.2f}s")

    # A read of this client's open orders is refused with error 321 when "Read-Only API"
    # is ticked in TWS. It reads; it sends no order.
    errors.clear()
    await timed(ib.reqOpenOrdersAsync(), 3)
    locked = any(code == READ_ONLY_ERROR for code, _ in errors)
    report("TWS Read-Only API", locked, "ticked (error 321 on an open-orders read)" if locked else "NOT ticked: no error 321")
    return 0


async def call_tool(name: str, args: dict[str, Any]) -> int:
    async with Client(server.mcp) as client:
        result = await client.call_tool(name, args)
    for item in result.content:
        print(getattr(item, "text", item))
    if result.is_error:
        print("IS_ERROR")
    return 1 if result.is_error else 0


async def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "preflight"
    try:
        if mode == "preflight":
            return await preflight()
        if mode == "tool" and len(sys.argv) > 2:
            return await call_tool(sys.argv[2], json.loads(sys.argv[3]) if len(sys.argv) > 3 else {})
        sys.exit(__doc__)
    finally:
        server.conn.disconnect()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
