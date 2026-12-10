"""One shared read-only TWS session, reconnect on drop, and the order lock.

This is the only module allowed to name order methods. tests/test_readonly.py
scans every other source file for them.
"""

import asyncio
from collections.abc import Callable
from typing import Any, NoReturn

from ib_async import IB
from ib_async.ib import StartupFetch

from ngv_tws_mcp.config import Settings

# Order-path methods on the IB object. whatIf* goes through the order path too.
IB_ORDER_METHODS: tuple[str, ...] = (
    "placeOrder",
    "cancelOrder",
    "reqGlobalCancel",
    "whatIfOrder",
    "whatIfOrderAsync",
    "bracketOrder",
    "oneCancelsAll",
    "exerciseOptions",
)

# The same on the low-level socket client, in case something bypasses IB.
CLIENT_ORDER_METHODS: tuple[str, ...] = (
    "placeOrder",
    "cancelOrder",
    "reqGlobalCancel",
    "exerciseOptions",
)

# Fetch nothing at connect. On paper TWS (2026-12-09) the startup positions and
# account-updates requests timed out, adding the full connect timeout to every
# connect. Tools that need account data request it themselves.
STARTUP_FETCH = StartupFetch(0)


class ReadOnlyViolation(RuntimeError):
    """Raised when anything calls an order method on a locked session."""


def _blocked(name: str) -> Callable[..., NoReturn]:
    def blocked(*_args: Any, **_kwargs: Any) -> NoReturn:
        raise ReadOnlyViolation(f"{name} is blocked: ngv-tws-mcp is read-only")

    blocked.__name__ = name
    return blocked


def make_read_only(ib: Any) -> Any:
    """Replace every order method on ib and ib.client with one that raises ReadOnlyViolation.

    Fails loudly if an expected method is missing, so an ib_async rename cannot
    silently leave an order path open.
    """
    targets = ((ib, IB_ORDER_METHODS, "IB"), (ib.client, CLIENT_ORDER_METHODS, "IB.client"))
    missing = [f"{label}.{name}" for obj, names, label in targets for name in names if not hasattr(obj, name)]
    if missing:
        raise RuntimeError(f"Order lock cannot find {', '.join(missing)}; check the ib_async version before running")
    for obj, names, label in targets:
        for name in names:
            setattr(obj, name, _blocked(f"{label}.{name}"))
    return ib


class Connection:
    """Lazily connected, shared, read-only IB session."""

    def __init__(self, settings: Settings, ib_factory: Callable[[], Any] = IB) -> None:
        self.settings = settings
        self._ib_factory = ib_factory
        self._ib: Any | None = None
        self._lock = asyncio.Lock()

    @property
    def connected(self) -> bool:
        return self._ib is not None and self._ib.isConnected()

    async def get(self) -> Any:
        """Return a connected, locked IB session, connecting or reconnecting as needed."""
        async with self._lock:
            if self.connected:
                return self._ib
            if self._ib is not None:
                self._ib.disconnect()
            ib = make_read_only(self._ib_factory())
            s = self.settings
            await ib.connectAsync(
                s.host,
                s.port,
                clientId=s.client_id,
                timeout=s.connect_timeout,
                readonly=True,
                account=s.account,
                fetchFields=STARTUP_FETCH,
            )
            ib.reqMarketDataType(s.market_data_type)
            self._ib = ib
            return ib

    def disconnect(self) -> None:
        if self._ib is not None:
            self._ib.disconnect()
            self._ib = None
