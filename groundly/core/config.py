"""~/.groundly/config.toml: the one place that reads and writes it.

Operational settings only: Groundly runs no LLM, so there is no provider or key to
configure. Interchange-affecting knobs (chunk size, embedding pin) are not config;
changing them is a full re-index. `tomllib` is read-only, so the writer regenerates the
whole template.
"""

import logging
import os
import re
import tomllib
from pathlib import Path
from typing import get_args

from pydantic import BaseModel, ValidationError, field_validator

from groundly.core.paths import groundly_home

logger = logging.getLogger(__name__)


class IngestionSettings(BaseModel):
    timeout_seconds: float = (
        300  # seconds without a finished page (the whole file if read in one piece)
    )
    max_image_pixels: int = 100_000_000  # MAX_IMAGE_PIXELS — ingestion/extract_worker.py
    max_pages: int = 2000  # MAX_PAGES — ingestion/extract_worker.py
    max_file_size_mb: float | None = None  # None/0 = no limit (unchanged default behavior)


class RetrievalSettings(BaseModel):
    top_k: int = 8  # chunks returned per search
    rerank: bool = True


class WebSettings(BaseModel):
    tailscale: bool = False  # bind Tailscale interface and enable remote pairing


class BackupSettings(BaseModel):
    dir: str | None = None  # folder a drive client syncs; None = no backup folder
    auto: bool = False  # hourly backup while groundly start/serve runs

    @field_validator("dir")
    @classmethod
    def _absolute(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = os.path.expanduser(v)
        if not os.path.isabs(v):
            raise ValueError("backup folder must be an absolute path")
        return v


class Settings(BaseModel):
    ingestion: IngestionSettings = IngestionSettings()
    retrieval: RetrievalSettings = RetrievalSettings()
    web: WebSettings = WebSettings()
    backup: BackupSettings = BackupSettings()


class ConfigKeyError(Exception):
    """`config set` given an unknown key/section or an unparseable value. Message names
    the valid keys (typo protection) — the CLI surfaces it verbatim."""


def config_path() -> Path:
    return groundly_home() / "config.toml"


def _load_raw() -> dict:
    path = config_path()
    data = tomllib.loads(path.read_text()) if path.exists() else {}
    # Retired sections are ignored, never rejected: this file is the student's own
    # deployed state, and may still carry the provider/graph settings of older versions.
    retired = sorted(set(data) - set(Settings.model_fields))
    if retired:
        logger.debug("config.toml: ignoring retired sections %s", retired)
    return data


def load_settings() -> Settings:
    return Settings.model_validate(_load_raw())  # unknown keys are ignored, as retired ones must be


def _valid_fields(model: type[BaseModel]) -> str:
    return ", ".join(model.model_fields)


# plain-language names for `config set` errors, keyed by field type
_EXPECTED: dict[object, str] = {
    int: "an integer",
    float: "a number",
    bool: "true or false",
    str: "a path",
}


def _coerce(model: type[BaseModel], field: str, value: str, section: str):
    if field not in model.model_fields:
        raise ConfigKeyError(
            f"unknown field '{field}' for '{section}' — valid: {_valid_fields(model)}"
        )
    annotation = model.model_fields[field].annotation
    nullable = type(None) in get_args(annotation)
    if nullable and value.lower() in ("none", "null"):
        return None
    try:
        # through the model so field validators (backup.dir's path check) run too
        return getattr(model.model_validate({field: value}), field)
    except ValidationError as e:
        err = e.errors()[0].get("ctx", {}).get("error")
        if isinstance(err, ValueError):
            raise ConfigKeyError(str(err)) from None
        base = next(a for a in get_args(annotation) or (annotation,) if a is not type(None))
        expected = _EXPECTED[base] + (" or 'none'" if nullable else "")
        raise ConfigKeyError(
            f"invalid value for {section}.{field}: expected {expected}, got {value!r}"
        ) from None


def set_key(dotted_key: str, value: str) -> None:
    """Set one dotted key (`ingestion.timeout_seconds`, `retrieval.rerank`, ...), coerced
    and validated against its field type, then rewrite the documented file."""
    section, _, field = dotted_key.partition(".")
    if not field:
        raise ConfigKeyError(
            f"key must be dotted, e.g. ingestion.timeout_seconds (got {dotted_key!r})"
        )
    if section not in Settings.model_fields:
        valid = ", ".join(Settings.model_fields)
        raise ConfigKeyError(f"unknown config section '{section}' — valid: {valid}")
    data = _load_raw()
    model = Settings.model_fields[section].annotation
    assert isinstance(model, type) and issubclass(model, BaseModel)  # every field is a model
    data.setdefault(section, {})[field] = _coerce(model, field, value, section)
    write_config(Settings.model_validate(data))


def write_config(settings: Settings) -> None:
    """Rewrite config.toml whole. tmp + os.replace: an interrupted or full-disk write never
    truncates the config every later command reads."""
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        tmp.write_text(render_config_toml(settings), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _toml_value(v) -> str:
    # ponytail: settings are bool, number or str, good until a setting needs a list or table
    if isinstance(v, bool):  # bool before int: bool is an int subclass
        return "true" if v else "false"
    if isinstance(v, str):
        # a TOML basic string: every control character escaped, or tomllib refuses the file
        body = v.replace("\\", "\\\\").replace('"', '\\"')
        return '"' + re.sub(r"[\x00-\x1f\x7f]", lambda m: f"\\u{ord(m[0]):04X}", body) + '"'
    return str(v)


def render_config_toml(settings: Settings) -> str:
    """Regenerate the whole config file with every setting shown at its value. Used by
    `Subject.initialize` (first-run defaults) and `config set`."""
    ing = settings.ingestion
    lines = [
        "# Groundly config — operational settings. Groundly never asks for an API key.",
        "# Set values with e.g.:  groundly config set retrieval.top_k 12",
        "",
        "[ingestion]",
        f"timeout_seconds = {_toml_value(ing.timeout_seconds)}   # seconds without a finished page (whole file if read in one piece); raise for slow OCR",
        f"max_image_pixels = {_toml_value(ing.max_image_pixels)}   # decompression-bomb cap before an image is rasterized",
        f"max_pages = {_toml_value(ing.max_pages)}   # refuse a PDF with more pages; bounds a file's total time",
    ]
    if ing.max_file_size_mb:
        lines.append(
            f"max_file_size_mb = {_toml_value(ing.max_file_size_mb)}   # reject input files larger than this (MB)"
        )
    else:
        lines.append(
            "# max_file_size_mb =        # optional MB cap on input files; unset = no limit"
        )
    lines += [
        "",
        "[retrieval]",
        f"top_k = {_toml_value(settings.retrieval.top_k)}   # chunks returned per search",
        f"rerank = {_toml_value(settings.retrieval.rerank)}   # cross-encoder rerank (off is faster on weak hardware)",
        "",
        "[web]",
        f"tailscale = {_toml_value(settings.web.tailscale)}   # bind Tailscale interface and enable remote pairing",
        "",
        "[backup]",
        (
            f"dir = {_toml_value(settings.backup.dir)}   # folder a drive client syncs"
            if settings.backup.dir
            else "# dir =        # folder a drive client syncs; unset = no backup folder"
        ),
        f"auto = {_toml_value(settings.backup.auto)}   # back up every hour while groundly start/serve runs",
        "",
    ]
    return "\n".join(lines)
