"""Settings read from TWS_* environment variables."""

import os
from dataclasses import dataclass

MARKET_DATA_TYPES: dict[int, str] = {1: "live", 2: "frozen", 3: "delayed", 4: "delayed frozen"}


@dataclass(frozen=True)
class Settings:
    """Connection and behaviour settings. Defaults point at paper TWS."""

    host: str = "127.0.0.1"
    port: int = 7497
    client_id: int = 17
    market_data_type: int = 1
    snapshot_timeout: float = 4.0
    connect_timeout: float = 4.0
    request_timeout: float = 15.0
    account: str = ""
    rate: float = 0.04

    @classmethod
    def from_env(cls) -> "Settings":
        """Build settings from the environment, falling back to the defaults."""
        env = os.environ
        return cls(
            host=env.get("TWS_HOST", cls.host),
            port=int(env.get("TWS_PORT", cls.port)),
            client_id=int(env.get("TWS_CLIENT_ID", cls.client_id)),
            market_data_type=int(env.get("TWS_MARKET_DATA_TYPE", cls.market_data_type)),
            snapshot_timeout=float(env.get("TWS_SNAPSHOT_TIMEOUT", cls.snapshot_timeout)),
            connect_timeout=float(env.get("TWS_CONNECT_TIMEOUT", cls.connect_timeout)),
            request_timeout=float(env.get("TWS_REQUEST_TIMEOUT", cls.request_timeout)),
            account=env.get("TWS_ACCOUNT", cls.account),
            rate=float(env.get("TWS_RATE", cls.rate)),
        )

    @property
    def market_data_mode(self) -> str:
        """Human label for the configured market data type."""
        return MARKET_DATA_TYPES.get(self.market_data_type, f"unknown ({self.market_data_type})")
