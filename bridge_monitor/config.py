import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    host: str = "127.0.0.1"
    port: int = 8773
    data_path: str = "data/bridge.json"
    max_body_bytes: int = 262144
    stuck_multiplier: float = 3.0
    reserve_warning_ratio: float = 1.0
    reserve_critical_ratio: float = 0.98

    def __post_init__(self):
        if not isinstance(self.host, str) or not self.host.strip():
            raise ValueError("host must be a non-empty string")
        if isinstance(self.port, bool) or not isinstance(self.port, int) \
                or not 0 <= self.port <= 65535:
            raise ValueError("port must be between 0 and 65535")
        if not isinstance(self.data_path, str) or not self.data_path.strip():
            raise ValueError("data_path must be a non-empty string")
        if isinstance(self.max_body_bytes, bool) \
                or not isinstance(self.max_body_bytes, int) \
                or self.max_body_bytes <= 0:
            raise ValueError("max_body_bytes must be a positive integer")
        for name in ("stuck_multiplier", "reserve_warning_ratio",
                     "reserve_critical_ratio"):
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, (int, float)) \
                    or v != v or v in (float("inf"), float("-inf")) or v <= 0:
                raise ValueError(f"{name} must be a positive finite number")
        if self.reserve_critical_ratio > self.reserve_warning_ratio:
            raise ValueError("reserve_critical_ratio must be <= warning ratio")

    @classmethod
    def from_env(cls):
        def env_int(name, default):
            raw = os.getenv(name)
            if raw is None:
                return default
            try:
                return int(raw)
            except ValueError as exc:
                raise ValueError(f"{name} must be an integer, got {raw!r}") from exc

        def env_float(name, default):
            raw = os.getenv(name)
            if raw is None:
                return default
            try:
                return float(raw)
            except ValueError as exc:
                raise ValueError(f"{name} must be a number, got {raw!r}") from exc

        return cls(
            host=os.getenv("BRIDGE_HOST", "127.0.0.1"),
            port=env_int("BRIDGE_PORT", 8773),
            data_path=os.getenv("BRIDGE_DATA", "data/bridge.json"),
            stuck_multiplier=env_float("BRIDGE_STUCK_MULTIPLIER", 3.0),
        )
