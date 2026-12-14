"""Core's settings, read once at start."""

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from groundly_contracts.runtime import home


class ConfigError(ValueError):
    """Invalid or unreadable config.toml; always a single-line cause naming the file and key."""


def _error(path: Path, message: str) -> ConfigError:
    clean = " ".join(message.splitlines())
    return ConfigError(f"{path}: {clean}")


def _require_table(
    data: dict[str, Any], key: str, dotted: str, path: Path
) -> dict[str, Any] | None:
    if key not in data:
        return None
    val = data[key]
    if not isinstance(val, dict):
        raise _error(path, f"{dotted} must be a table")
    return val


def _parse_nonneg_int(val: object, dotted: str, path: Path) -> int:
    if type(val) is not int or val < 0:
        raise _error(path, f"{dotted} must be a non-negative integer")
    return val


@dataclass(frozen=True)
class Settings:
    home: Path
    port: int = 8765
    rag_idle_seconds: int = 900
    embedder_idle_seconds: int = 600
    reranker_idle_seconds: int = 300

    @classmethod
    def load(cls, home: Path, port: int = 8765) -> "Settings":
        path = home / "config.toml"
        try:
            with path.open("rb") as fh:
                data = tomllib.load(fh)
        except FileNotFoundError:
            return cls(home=home, port=port)
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            raise _error(path, str(exc)) from exc

        rag_idle = 900
        embedder_idle = 600
        reranker_idle = 300

        services = _require_table(data, "services", "services", path)
        if services is not None:
            rag = _require_table(services, "rag", "services.rag", path)
            if rag is not None:
                for key, val in rag.items():
                    if key != "idle_seconds":
                        raise _error(path, f"unknown key services.rag.{key}")
                    rag_idle = _parse_nonneg_int(val, "services.rag.idle_seconds", path)

        models = _require_table(data, "models", "models", path)
        if models is not None:
            idle = _require_table(models, "idle", "models.idle", path)
            if idle is not None:
                for key, val in idle.items():
                    if key == "embedder_seconds":
                        embedder_idle = _parse_nonneg_int(val, "models.idle.embedder_seconds", path)
                    elif key == "reranker_seconds":
                        reranker_idle = _parse_nonneg_int(val, "models.idle.reranker_seconds", path)
                    else:
                        raise _error(path, f"unknown key models.idle.{key}")

        return cls(
            home=home,
            port=port,
            rag_idle_seconds=rag_idle,
            embedder_idle_seconds=embedder_idle,
            reranker_idle_seconds=reranker_idle,
        )

    @classmethod
    def from_env(cls) -> "Settings":
        port = os.environ.get("GROUNDLY_PORT")  # tests only
        return cls.load(home(), int(port) if port else 8765)
