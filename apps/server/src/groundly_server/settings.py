"""Core's settings, read once at start."""

import os
from dataclasses import dataclass
from pathlib import Path

from groundly_contracts.runtime import home


@dataclass(frozen=True)
class Settings:
    home: Path
    port: int = 8765

    @classmethod
    def from_env(cls) -> "Settings":
        port = os.environ.get("GROUNDLY_PORT")  # tests only
        return cls(home=home(), port=int(port) if port else 8765)
