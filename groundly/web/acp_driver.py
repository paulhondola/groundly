"""ACP AgentDriver implementation across Claude Code, Codex, and Antigravity with isolation."""

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import platform
import plistlib
import queue
import re
import shutil
import signal
import stat
import sys
import tempfile
import threading
import time
import tomllib
import xml.parsers.expat
from collections.abc import Callable, Coroutine, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from types import MappingProxyType
from typing import IO, Any, Literal, NoReturn, TypeVar, cast

_T = TypeVar("_T")

import acp
from acp import schema
from acp.connection import StreamDirection, StreamEvent

from groundly.core.paths import groundly_home
from groundly.web import provider_usage
from groundly.web.driver import (
    AuditViolation,
    DeltaBlockStart,
    DeltaChunk,
    ReadyEvent,
    RunDone,
    RunError,
    RunEvent,
    RunSpec,
    ToolEnd,
    ToolStart,
)
from groundly.web.schemas import ModelInfo, ProviderId, ProviderInfo

logger = logging.getLogger(__name__)

MAX_SUMMARY_CHARS = 2000
DISCOVER_TIMEOUT_S = 20.0
HANDSHAKE_TIMEOUT_S = 30.0
CANCEL_GRACE_S = 2.0
TERM_GRACE_S = 5.0
_PGROUP_TERM_GRACE_S = 2.0
_SUBPROCESS_LINE_LIMIT = 10_000_000
_PAGE_SERVER_NAME = "groundly_page"
_SERVER_PREFIXES = (
    f"mcp__{_PAGE_SERVER_NAME}__",
    f"mcp_{_PAGE_SERVER_NAME}_",
    f"{_PAGE_SERVER_NAME}__",
    f"{_PAGE_SERVER_NAME}:",
    f"{_PAGE_SERVER_NAME}/",
    f"{_PAGE_SERVER_NAME}.",
)

_MAX_STATIC_META_BYTES = 1_048_576
_HASH_CHUNK_BYTES = 65_536
_PROFILE_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_UNSAFE_MODES = frozenset(
    {
        "bypasspermissions",
        "dontask",
        "autoedit",
        "full-access",
        "danger-full-access",
        "yolo",
    }
)
FlowKind = Literal["map", "write", "grade"]
_REQUIRED_FLOWS: frozenset[FlowKind] = frozenset({"map", "write", "grade"})
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)

try:
    _GROUNDLY_VERSION = version("groundly")
except PackageNotFoundError:  # pragma: no cover - editable fallback
    _GROUNDLY_VERSION = "0.0.0"


def validate_profile_id(profile_id: str) -> str:
    """Validate bounded ACP provider ID grammar before registry lookup or probing."""
    if not isinstance(profile_id, str) or not _PROFILE_ID_RE.fullmatch(profile_id):
        raise ValueError(f"invalid ACP profile id {profile_id!r}")
    return profile_id


@dataclass(frozen=True)
class BinaryQualification:
    """Static local installation identity and optional digest pin for one resolved executable."""

    kind: Literal["npm", "bundle", "binary"]
    version: str | None = None
    sha256: str | None = None
    package_name: str | None = None
    bin_name: str | None = None
    bundle_id: str | None = None
    metadata_relpath: str | None = None
    entrypoint_relpath: str | None = None


@dataclass(frozen=True)
class HostQualification:
    """Reviewed qualification record gating protected page execution for a profile."""

    profile_id: str
    platform: Literal["darwin", "linux"]
    arch: str | None
    host_cli: BinaryQualification
    adapter: BinaryQualification | None = None
    flows: frozenset[FlowKind] = _REQUIRED_FLOWS
    fixture: str = "unverified"
    result: Literal["passed", "failed", "unverified"] = "unverified"
    config_fingerprint: str = ""
    enforces_isolation: bool = True


@dataclass(frozen=True)
class AcpProfile:
    """Provider-specific binary lookup, hardening flags, skill injection, and trust metadata."""

    id: str
    label: str
    cli_name: str
    adapter_bin: str | None
    adapter_package: str | None
    cli_args: tuple[str, ...]
    target_mode: str | None
    skill_delivery: Literal["system_prompt", "prompt_prefix", "antigravity_meta"]
    session_meta: dict[str, Any] = field(default_factory=dict)
    default_model_config_id: str = "model"
    default_effort_config_id: str = "thought_level"
    unset_env: tuple[str, ...] = ()
    setup_hint: str | None = None
    qualifications: tuple[HostQualification, ...] = ()
    enforces_isolation: bool = True
    require_target_mode: bool = False
    supports_default_model: bool = True

    def config_fingerprint(self) -> str:
        """Return a deterministic SHA-256 digest of execution and hardening settings."""
        payload = {
            "id": self.id,
            "cli_name": self.cli_name,
            "adapter_bin": self.adapter_bin,
            "adapter_package": self.adapter_package,
            "cli_args": list(self.cli_args),
            "target_mode": self.target_mode,
            "skill_delivery": self.skill_delivery,
            "session_meta": self.session_meta,
            "default_model_config_id": self.default_model_config_id,
            "default_effort_config_id": self.default_effort_config_id,
            "unset_env": list(self.unset_env),
            "enforces_isolation": self.enforces_isolation,
            "require_target_mode": self.require_target_mode,
            "supports_default_model": self.supports_default_model,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


def _raise_isolation_error(message: str, exc_type: type[Exception]) -> NoReturn:
    if exc_type is RunError:
        raise RunError("incompatible_host", message, 503)
    raise exc_type(message)


def assert_profile_isolation_capable(
    profile: AcpProfile, *, exc_type: type[Exception] = RunError
) -> None:
    """Reject ACP profiles that cannot enforce permission/sandbox isolation before prompting."""
    if not profile.enforces_isolation:
        _raise_isolation_error(
            f"ACP profile {profile.id!r} cannot enforce isolation",
            exc_type,
        )
    if not isinstance(profile.target_mode, str) or not profile.target_mode.strip():
        _raise_isolation_error(
            f"ACP profile {profile.id!r} requires a non-empty isolation target_mode",
            exc_type,
        )
    if profile.target_mode.strip().lower() in _UNSAFE_MODES:
        _raise_isolation_error(
            f"ACP profile {profile.id!r} target_mode {profile.target_mode!r} weakens isolation",
            exc_type,
        )
    if "claudeCode" in profile.session_meta:
        cc = profile.session_meta.get("claudeCode")
        opts = cc.get("options") if isinstance(cc, dict) else None
        if (
            not isinstance(opts, dict)
            or opts.get("tools") != []
            or opts.get("strictMcpConfig") is not True
            or opts.get("permissionMode") != "default"
        ):
            _raise_isolation_error(
                f"ACP profile {profile.id!r} claudeCode options weaken isolation",
                exc_type,
            )


def index_profiles(
    profiles: Sequence[AcpProfile] | Mapping[str, AcpProfile],
) -> dict[str, AcpProfile]:
    """Validate IDs, uniqueness, isolation support, and profile/key consistency."""
    lookup: dict[str, AcpProfile] = {}
    items: Iterable[tuple[str | None, AcpProfile]]
    if isinstance(profiles, Mapping):
        items = profiles.items()
    else:
        items = ((None, profile) for profile in profiles)

    for key, profile in items:
        validate_profile_id(profile.id)
        if key is not None and key != profile.id:
            raise ValueError(f"ACP profile/key mismatch: key {key!r} != profile.id {profile.id!r}")
        if profile.id in lookup:
            raise ValueError(f"duplicate ACP profile id {profile.id!r}")
        if not profile.cli_name:
            raise ValueError(f"ACP profile {profile.id!r} missing cli_name")
        if profile.adapter_bin is not None and not profile.adapter_package:
            raise ValueError(
                f"ACP profile {profile.id!r} with adapter_bin requires adapter_package"
            )
        assert_profile_isolation_capable(profile, exc_type=ValueError)
        lookup[profile.id] = profile
    return lookup


ACP_PROFILES: tuple[AcpProfile, ...] = (
    AcpProfile(
        id="claude",
        label="Claude Code",
        cli_name="claude",
        adapter_bin="claude-agent-acp",
        adapter_package="@agentclientprotocol/claude-agent-acp",
        cli_args=(),
        target_mode="default",
        skill_delivery="system_prompt",
        session_meta={
            "claudeCode": {
                "options": {
                    "settingSources": [],
                    "tools": [],
                    "strictMcpConfig": True,
                    "persistSession": False,
                    "permissionMode": "default",
                }
            }
        },
        default_effort_config_id="effort",
        setup_hint=(
            "Install Claude Code (claude) and @agentclientprotocol/claude-agent-acp "
            "(claude-agent-acp) locally and ensure both are on PATH."
        ),
        qualifications=(
            HostQualification(
                profile_id="claude",
                platform="darwin",
                arch=None,
                host_cli=BinaryQualification(kind="binary"),
                adapter=BinaryQualification(
                    kind="npm",
                    package_name="@agentclientprotocol/claude-agent-acp",
                    bin_name="claude-agent-acp",
                ),
                flows=_REQUIRED_FLOWS,
                fixture="path-verified-decision-63",
                result="passed",
                config_fingerprint="76f480006abca8f88e0d8c9d859ff9b755183e8137206d511a94bd0582f4ac54",
                enforces_isolation=True,
            ),
            HostQualification(
                profile_id="claude",
                platform="linux",
                arch=None,
                host_cli=BinaryQualification(kind="binary"),
                adapter=BinaryQualification(
                    kind="npm",
                    package_name="@agentclientprotocol/claude-agent-acp",
                    bin_name="claude-agent-acp",
                ),
                flows=_REQUIRED_FLOWS,
                fixture="path-verified-decision-63",
                result="passed",
                config_fingerprint="76f480006abca8f88e0d8c9d859ff9b755183e8137206d511a94bd0582f4ac54",
                enforces_isolation=True,
            ),
        ),
    ),
    AcpProfile(
        id="codex",
        label="Codex",
        cli_name="codex",
        adapter_bin="codex-acp",
        adapter_package="@agentclientprotocol/codex-acp",
        cli_args=(),
        target_mode="read-only",
        skill_delivery="prompt_prefix",
        default_effort_config_id="reasoning_effort",
        unset_env=("WARP_CLI_AGENT_PROTOCOL_VERSION",),
        setup_hint=(
            "Install Codex (codex) and @agentclientprotocol/codex-acp "
            "(codex-acp) locally and ensure both are on PATH."
        ),
        qualifications=(
            HostQualification(
                profile_id="codex",
                platform="darwin",
                arch=None,
                host_cli=BinaryQualification(kind="binary"),
                adapter=BinaryQualification(
                    kind="npm",
                    package_name="@agentclientprotocol/codex-acp",
                    bin_name="codex-acp",
                ),
                flows=_REQUIRED_FLOWS,
                fixture="path-verified-decision-63",
                result="passed",
                config_fingerprint="877f7d69dfbd6dd3304395fa41d9a6cefd070965971a56fde57af6ed75dcc7f4",
                enforces_isolation=True,
            ),
            HostQualification(
                profile_id="codex",
                platform="linux",
                arch=None,
                host_cli=BinaryQualification(kind="binary"),
                adapter=BinaryQualification(
                    kind="npm",
                    package_name="@agentclientprotocol/codex-acp",
                    bin_name="codex-acp",
                ),
                flows=_REQUIRED_FLOWS,
                fixture="path-verified-decision-63",
                result="passed",
                config_fingerprint="877f7d69dfbd6dd3304395fa41d9a6cefd070965971a56fde57af6ed75dcc7f4",
                enforces_isolation=True,
            ),
        ),
        require_target_mode=True,
    ),
    AcpProfile(
        id="agy",
        label="Antigravity",
        cli_name="agy",
        adapter_bin=None,
        adapter_package=None,
        cli_args=("acp", "--include-default-customizations=false", "--sandbox"),
        target_mode="default",
        skill_delivery="antigravity_meta",
        default_effort_config_id="thought_level",
        setup_hint="Install Antigravity (agy) locally and ensure it is on PATH.",
        qualifications=(
            HostQualification(
                profile_id="agy",
                platform="darwin",
                arch=None,
                host_cli=BinaryQualification(kind="binary"),
                adapter=None,
                flows=_REQUIRED_FLOWS,
                fixture="path-verified-decision-63",
                result="passed",
                config_fingerprint="daf4c527177d15871aa998c7e79a1cdefa89bfc466566b5cec4d04410cd8d7fb",
                enforces_isolation=True,
            ),
            HostQualification(
                profile_id="agy",
                platform="linux",
                arch=None,
                host_cli=BinaryQualification(kind="binary"),
                adapter=None,
                flows=_REQUIRED_FLOWS,
                fixture="path-verified-decision-63",
                result="passed",
                config_fingerprint="daf4c527177d15871aa998c7e79a1cdefa89bfc466566b5cec4d04410cd8d7fb",
                enforces_isolation=True,
            ),
        ),
    ),
)

PROFILES: Mapping[str, AcpProfile] = MappingProxyType(index_profiles(ACP_PROFILES))


@dataclass(frozen=True)
class _CachedCatalog:
    info: ProviderInfo
    model_config_id: str | None
    effort_config_id: str | None


_StatIdentity = tuple[int, int, int, int]


@dataclass(frozen=True)
class _ArtifactIdentity:
    raw_path: str
    real_path: str
    sha256: str
    version: str
    stat_identity: _StatIdentity


@dataclass(frozen=True)
class _VerifiedLaunch:
    cli: _ArtifactIdentity
    adapter: _ArtifactIdentity | None
    argv: tuple[str, ...]
    qualification: HostQualification
    cache_key: tuple[Any, ...]


_CACHE_LOCK = threading.Lock()
_DISCOVERY_CACHE: dict[tuple[Any, ...], _CachedCatalog] = {}


def _stat_identity_from_stat(st: os.stat_result) -> _StatIdentity:
    return (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)


def _open_regular_nofollow(path: Path) -> tuple[int, os.stat_result]:
    fd = os.open(path, os.O_RDONLY | _O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"{path} is not a regular file")
        if st.st_mode & stat.S_IWOTH:
            raise ValueError(f"{path} must not be world-writable")
        return fd, st
    except Exception:
        os.close(fd)
        raise


def _hash_regular_exe_nofollow(real_path: Path) -> tuple[str, _StatIdentity]:
    if not os.access(real_path, os.X_OK):
        raise ValueError(f"{real_path} is not executable")
    fd, st = _open_regular_nofollow(real_path)
    try:
        hasher = hashlib.sha256()
        with os.fdopen(fd, "rb", closefd=False) as fh:
            while chunk := fh.read(_HASH_CHUNK_BYTES):
                hasher.update(chunk)
        return hasher.hexdigest(), _stat_identity_from_stat(st)
    finally:
        os.close(fd)


def _read_static_metadata_nofollow(path: Path) -> bytes:
    fd, st = _open_regular_nofollow(path)
    try:
        if st.st_size > _MAX_STATIC_META_BYTES:
            raise ValueError(f"{path} metadata exceeds {_MAX_STATIC_META_BYTES} bytes")
        with os.fdopen(fd, "rb", closefd=False) as fh:
            data = fh.read(_MAX_STATIC_META_BYTES + 1)
        if len(data) > _MAX_STATIC_META_BYTES:
            raise ValueError(f"{path} metadata exceeds {_MAX_STATIC_META_BYTES} bytes")
        return data
    finally:
        os.close(fd)


def _verify_npm_package(raw_path: Path, real_path: Path, expected: BinaryQualification) -> str:
    if not expected.package_name:
        raise ValueError("npm qualification missing package_name")
    pkg_root: Path | None = None
    data: dict[str, Any] | None = None
    for idx, parent in enumerate(real_path.parents):
        if idx >= 6 or parent.name == "node_modules" or parent.parent == parent:
            break
        candidate_root = parent.resolve(strict=True)
        if candidate_root.name == "node_modules":
            break
        candidate_json = candidate_root / "package.json"
        if not candidate_json.exists() and not candidate_json.is_symlink():
            continue
        raw_meta = _read_static_metadata_nofollow(candidate_json)
        parsed = json.loads(raw_meta.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise TypeError("package.json must be a JSON object")
        # ESM adapters commonly ship dist/package.json containing only {"type": "module"}.
        if isinstance(parsed.get("name"), str):
            pkg_root = candidate_root
            data = parsed
            break
    if pkg_root is None or data is None or not real_path.is_relative_to(pkg_root):
        raise ValueError(f"{raw_path} does not resolve inside an npm package")
    if data.get("name") != expected.package_name:
        raise ValueError(
            f"npm package name {data.get('name')!r} != expected {expected.package_name!r}"
        )
    version_val = data.get("version")
    if not isinstance(version_val, str) or not version_val.strip():
        raise ValueError(f"npm package missing version string in {pkg_root}")
    if expected.version is not None and version_val != expected.version:
        raise ValueError(f"npm package version {version_val!r} != expected {expected.version!r}")

    bin_entry = data.get("bin")
    bin_key = expected.bin_name or raw_path.name
    if isinstance(bin_entry, str):
        rel_bin: object = bin_entry
    elif isinstance(bin_entry, dict):
        rel_bin = bin_entry.get(bin_key)
    else:
        rel_bin = None
    if not isinstance(rel_bin, str) or not rel_bin:
        raise ValueError(f"package.json missing bin entry for {bin_key!r}")
    declared_target = (pkg_root / rel_bin).resolve(strict=True)
    if not declared_target.is_relative_to(pkg_root) or declared_target != real_path:
        raise ValueError(f"package.json bin {rel_bin!r} does not match resolved entrypoint")
    if (
        expected.entrypoint_relpath is not None
        and real_path.relative_to(pkg_root).as_posix() != expected.entrypoint_relpath
    ):
        raise ValueError("npm entrypoint relative path mismatch")
    return version_val


def _find_bundle_metadata(real_path: Path, expected: BinaryQualification) -> tuple[Path, Path]:
    fallback_names = ("bundle.json", "product.json", "metadata.json")
    for idx, parent in enumerate(real_path.parents):
        if idx >= 6 or parent.parent == parent:
            break
        candidates = (
            [parent / expected.metadata_relpath]
            if expected.metadata_relpath is not None
            else [
                parent / "Contents" / "Info.plist",
                *(parent / name for name in fallback_names),
            ]
        )
        for candidate in candidates:
            if candidate.exists():
                root = parent.resolve(strict=True)
                resolved_meta = candidate.resolve(strict=True)
                if real_path.is_relative_to(root) and resolved_meta.is_relative_to(root):
                    return root, candidate
    raise ValueError(f"missing static bundle metadata for {real_path}")


def _verify_bundle_metadata(real_path: Path, expected: BinaryQualification) -> str:
    bundle_root, meta_path = _find_bundle_metadata(real_path, expected)
    raw_meta = _read_static_metadata_nofollow(meta_path)
    if meta_path.suffix == ".plist":
        try:
            data = plistlib.loads(raw_meta)
        except xml.parsers.expat.ExpatError as exc:
            raise ValueError(f"invalid plist XML in {meta_path}: {exc}") from exc
    else:
        data = json.loads(raw_meta.decode("utf-8"))
    if not isinstance(data, dict):
        raise TypeError("bundle metadata must be a mapping")
    version_val = (
        data.get("CFBundleShortVersionString") or data.get("CFBundleVersion") or data.get("version")
    )
    if not isinstance(version_val, str) or not version_val.strip():
        raise ValueError(f"bundle missing version string in {meta_path}")
    if expected.version is not None and version_val != expected.version:
        raise ValueError(f"bundle version {version_val!r} != expected {expected.version!r}")
    if expected.bundle_id is not None:
        bundle_id = (
            data.get("CFBundleIdentifier")
            or data.get("bundle_id")
            or data.get("id")
            or data.get("name")
        )
        if not isinstance(bundle_id, str) or bundle_id != expected.bundle_id:
            raise ValueError(f"bundle id {bundle_id!r} != expected {expected.bundle_id!r}")
    if (
        expected.entrypoint_relpath is not None
        and real_path.relative_to(bundle_root).as_posix() != expected.entrypoint_relpath
    ):
        raise ValueError("bundle entrypoint relative path mismatch")
    return version_val


def _verify_binary(raw_path_str: str, expected: BinaryQualification) -> _ArtifactIdentity:
    if expected.sha256 is not None and not _SHA256_RE.fullmatch(expected.sha256):
        raise ValueError("qualification SHA-256 must be 64 lowercase hex digits")
    raw_path = Path(raw_path_str)
    real_path = raw_path.resolve(strict=True)
    digest, stat_id = _hash_regular_exe_nofollow(real_path)
    if expected.sha256 is not None and digest != expected.sha256:
        raise ValueError(f"SHA-256 mismatch for {real_path}")
    if expected.kind == "npm":
        verified_version = _verify_npm_package(raw_path, real_path, expected)
    elif expected.kind == "bundle":
        verified_version = _verify_bundle_metadata(real_path, expected)
    else:
        if expected.metadata_relpath is not None:
            _verify_bundle_metadata(real_path, expected)
        verified_version = expected.version or "local"
    return _ArtifactIdentity(
        raw_path=str(raw_path),
        real_path=str(real_path),
        sha256=digest,
        version=verified_version,
        stat_identity=stat_id,
    )


def _missing_cli_detail(profile: AcpProfile) -> str:
    if profile.adapter_bin:
        return (
            f"CLI ({profile.cli_name}) not found on PATH — install {profile.label} "
            f"and its {profile.adapter_bin} ACP adapter."
        )
    return f"CLI ({profile.cli_name}) not found on PATH — install {profile.label} locally."


def _missing_adapter_detail(profile: AcpProfile) -> str:
    return f"CLI detected ({profile.cli_name}) — needs the {profile.adapter_bin} ACP adapter."


def _missing_adapter_command(profile: AcpProfile) -> str | None:
    return f"npm install -g {profile.adapter_package}" if profile.adapter_package else None


def _resolve_qualified(
    profile: AcpProfile, path_env: str, *, flow: str | None = None
) -> _VerifiedLaunch:
    assert_profile_isolation_capable(profile, exc_type=RunError)
    if sys.platform not in {"darwin", "linux"}:
        raise RunError("unsupported_platform", "page runs need macOS or Linux", 503)
    cli = shutil.which(profile.cli_name, path=path_env)
    if cli is None:
        raise RunError("no_host", _missing_cli_detail(profile), 503)
    adapter: str | None = None
    if profile.adapter_bin is not None:
        adapter = shutil.which(profile.adapter_bin, path=path_env)
        if adapter is None:
            raise RunError(
                "no_host",
                _missing_adapter_detail(profile),
                503,
                install_command=_missing_adapter_command(profile),
            )

    arch = platform.machine()
    fingerprint = profile.config_fingerprint()
    candidates = [
        record
        for record in profile.qualifications
        if record.profile_id == profile.id
        and record.result == "passed"
        and record.enforces_isolation is True
        and record.platform == sys.platform
        and (record.arch is None or record.arch == arch)
        and isinstance(record.config_fingerprint, str)
        and bool(record.config_fingerprint)
        and record.config_fingerprint == fingerprint
        and (flow in record.flows if flow is not None else _REQUIRED_FLOWS <= record.flows)
        and (record.adapter is not None) == (profile.adapter_bin is not None)
    ]
    if not candidates:
        detail = (
            f"CLI and adapter detected — not yet qualified for {sys.platform}/{arch} page runs."
            if profile.adapter_bin is not None
            else f"CLI detected ({profile.cli_name}) — not yet qualified for {sys.platform}/{arch} page runs."
        )
        raise RunError("incompatible_host", detail, 503)

    last_error = "static binary verification failed"
    for record in candidates:
        try:
            cli_id = _verify_binary(cli, record.host_cli)
            adapter_id = (
                _verify_binary(adapter, record.adapter)
                if adapter is not None and record.adapter is not None
                else None
            )
        except (OSError, TypeError, ValueError) as exc:
            last_error = str(exc)
            continue
        launch_exe = adapter_id.real_path if adapter_id is not None else cli_id.real_path
        argv = (launch_exe, *profile.cli_args)
        cache_key = (
            profile.id,
            fingerprint,
            cli_id,
            adapter_id,
            record.flows,
        )
        return _VerifiedLaunch(
            cli=cli_id,
            adapter=adapter_id,
            argv=argv,
            qualification=record,
            cache_key=cache_key,
        )

    logger.debug("%s failed static verification: %s", profile.label, last_error)
    raise RunError(
        "incompatible_host",
        f"Installed build did not pass static verification for {sys.platform}/{arch}.",
        503,
    )


def _codex_disabled_mcp_override(env: Mapping[str, str]) -> str | None:
    codex_home_raw = env.get("CODEX_HOME")
    codex_home = Path(codex_home_raw) if codex_home_raw else (Path.home() / ".codex")
    config_path = codex_home / "config.toml"
    if not config_path.is_file():
        return None
    try:
        parsed_toml = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    raw_servers = parsed_toml.get("mcp_servers")
    if not isinstance(raw_servers, dict):
        return None
    disabled_names = [
        name for name in raw_servers if isinstance(name, str) and name and name != _PAGE_SERVER_NAME
    ]
    if not disabled_names:
        return None

    base_config: dict[str, Any] = {}
    if raw_existing := env.get("CODEX_CONFIG"):
        try:
            existing_parsed = json.loads(raw_existing)
        except ValueError:
            existing_parsed = None
        if isinstance(existing_parsed, dict):
            base_config = dict(existing_parsed)
    existing_servers = base_config.get("mcp_servers")
    merged_servers: dict[str, Any] = (
        dict(existing_servers) if isinstance(existing_servers, dict) else {}
    )
    for name in disabled_names:
        merged_servers[name] = {"enabled": False}
    base_config["mcp_servers"] = merged_servers
    return json.dumps(base_config, separators=(",", ":"))


def _build_subprocess_env(profile: AcpProfile, path_env: str) -> dict[str, str]:
    env = {**os.environ, "PATH": path_env}
    for key in profile.unset_env:
        env.pop(key, None)
    if profile.id == "codex" and (override := _codex_disabled_mcp_override(env)) is not None:
        env["CODEX_CONFIG"] = override
    return env


def _flatten_select_options(options: Sequence[Any]) -> list[schema.SessionConfigSelectOption]:
    flat: list[schema.SessionConfigSelectOption] = []
    for item in options:
        if isinstance(item, schema.SessionConfigSelectGroup):
            flat.extend(item.options)
        elif isinstance(item, schema.SessionConfigSelectOption):
            flat.append(item)
    return flat


def _parse_catalog(
    profile: AcpProfile,
    config_options: Sequence[Any] | None,
) -> _CachedCatalog:
    model_opt = _find_select_option(config_options, "model", profile.default_model_config_id)
    effort_opt = _find_select_option(
        config_options, "thought_level", profile.default_effort_config_id
    )
    model_config_id = model_opt.id if model_opt is not None else None
    effort_config_id = effort_opt.id if effort_opt is not None else None
    efforts = (
        [item.value for item in _flatten_select_options(effort_opt.options)]
        if effort_opt is not None
        else []
    )

    models: list[ModelInfo] | None = None
    default_model: str | None = None
    if model_opt is not None:
        raw_models = _flatten_select_options(model_opt.options)
        models = [
            ModelInfo(id=item.value, label=item.name, efforts=list(efforts)) for item in raw_models
        ]
        if model_opt.current_value is not None and any(
            m.id == model_opt.current_value for m in models
        ):
            default_model = model_opt.current_value

    return _CachedCatalog(
        info=ProviderInfo(
            id=profile.id,
            label=profile.label,
            available=True,
            reason=None,
            supports_default_model=profile.supports_default_model,
            models=models,
            default_model=default_model,
        ),
        model_config_id=model_config_id,
        effort_config_id=effort_config_id,
    )


def _client_capabilities() -> schema.ClientCapabilities:
    return schema.ClientCapabilities(
        fs=schema.FileSystemCapabilities(read_text_file=False, write_text_file=False),
        terminal=False,
    )


def _kill_process_group(pgid: int, sig: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, sig)


def _pgroup_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


async def _wait_pgroup_exit(pgid: int, grace_s: float) -> None:
    deadline = time.monotonic() + max(0.0, grace_s)
    while _pgroup_alive(pgid):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            _kill_process_group(pgid, signal.SIGKILL)
            kill_deadline = time.monotonic() + 1.0
            while _pgroup_alive(pgid) and time.monotonic() < kill_deadline:
                await asyncio.sleep(0.01)
            return
        await asyncio.sleep(min(0.02, remaining))


async def _terminate_proc(
    proc: asyncio.subprocess.Process,
    conn: Any | None,
    *,
    term_grace_s: float = TERM_GRACE_S,
) -> int | None:
    if conn is not None:
        with contextlib.suppress(Exception):
            await conn.close()
    if proc.stdin is not None:
        with contextlib.suppress(Exception):
            proc.stdin.close()
    pgroup_grace = min(term_grace_s, _PGROUP_TERM_GRACE_S)
    if proc.returncode is not None:
        _kill_process_group(proc.pid, signal.SIGTERM)
        await _wait_pgroup_exit(proc.pid, pgroup_grace)
        return proc.returncode
    try:
        code = await asyncio.wait_for(proc.wait(), timeout=1.0)
        _kill_process_group(proc.pid, signal.SIGTERM)
        await _wait_pgroup_exit(proc.pid, pgroup_grace)
        return code
    except TimeoutError:
        pass
    _kill_process_group(proc.pid, signal.SIGTERM)
    sigterm_at = time.monotonic()
    try:
        code = await asyncio.wait_for(proc.wait(), timeout=term_grace_s)
        await _wait_pgroup_exit(proc.pid, pgroup_grace - (time.monotonic() - sigterm_at))
        return code
    except TimeoutError:
        _kill_process_group(proc.pid, signal.SIGKILL)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        await _wait_pgroup_exit(proc.pid, 0.0)
    return proc.returncode


class _ProbeClient:
    """Minimal ACP client providing safe disabled defaults for discovery and page runs."""

    _disabled_context: str = "during discovery"

    def on_connect(self, conn: acp.Agent) -> None:
        return None

    async def request_permission(
        self,
        session_id: str,
        tool_call: schema.ToolCallUpdate,
        options: list[schema.PermissionOption],
        **kwargs: Any,
    ) -> schema.RequestPermissionResponse:
        return schema.RequestPermissionResponse(outcome=schema.DeniedOutcome())

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        return None

    async def auth_status_update(
        self, state: str, accounts: list[Any] | None = None, **kwargs: Any
    ) -> None:
        return None

    async def read_text_file(
        self,
        session_id: str,
        path: str,
        line: int | None = None,
        limit: int | None = None,
        **kwargs: Any,
    ) -> schema.ReadTextFileResponse:
        raise RuntimeError(f"read_text_file is disabled {self._disabled_context}")

    async def write_text_file(
        self, session_id: str, path: str, content: str, **kwargs: Any
    ) -> schema.WriteTextFileResponse | None:
        raise RuntimeError(f"write_text_file is disabled {self._disabled_context}")

    async def create_terminal(
        self,
        session_id: str,
        command: str,
        args: list[str] | None = None,
        env: list[schema.EnvVariable] | None = None,
        cwd: str | None = None,
        output_byte_limit: int | None = None,
        **kwargs: Any,
    ) -> schema.CreateTerminalResponse:
        raise RuntimeError(f"create_terminal is disabled {self._disabled_context}")

    async def terminal_output(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> schema.TerminalOutputResponse:
        raise RuntimeError(f"terminal_output is disabled {self._disabled_context}")

    async def release_terminal(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> schema.ReleaseTerminalResponse | None:
        raise RuntimeError(f"release_terminal is disabled {self._disabled_context}")

    async def wait_for_terminal_exit(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> schema.WaitForTerminalExitResponse:
        raise RuntimeError(f"wait_for_terminal_exit is disabled {self._disabled_context}")

    async def kill_terminal(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> schema.KillTerminalResponse | None:
        raise RuntimeError(f"kill_terminal is disabled {self._disabled_context}")

    async def mcp_message(
        self,
        server_id: str,
        request_id: str,
        method: str,
        params: dict[str, Any] | None = None,
        session_id: str | None = None,
        tool_call_id: str | None = None,
        **kwargs: Any,
    ) -> schema.MessageMcpResponse:
        raise RuntimeError(f"mcp_message is unsupported {self._disabled_context}")

    async def create_elicitation(
        self, message: str, mode: schema.ElicitationMode, **kwargs: Any
    ) -> schema.CreateElicitationResponse:
        raise RuntimeError(f"create_elicitation is disabled {self._disabled_context}")

    async def complete_elicitation(self, elicitation_id: str, **kwargs: Any) -> None:
        return None

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        raise acp.RequestError.method_not_found(f"_{method}")

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        return None


class _StrictStdioTransport:
    """Fail-closed NDJSON stdio transport rejecting malformed JSON-RPC and session/update frames."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        self._reader = reader
        self._writer = writer
        self._write_lock = asyncio.Lock()
        self._closed = False
        self.error: str | None = None

    async def send(self, message: dict[str, Any]) -> None:
        data = (json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8")
        async with self._write_lock:
            if self._closed:
                raise ConnectionError("Sender closed")
            try:
                self._writer.write(data)
                await self._writer.drain()
            except Exception:
                self._closed = True
                raise

    async def _read_line(self) -> bytes:
        chunks: list[bytes] = []
        try:
            while True:
                try:
                    line = await self._reader.readuntil(b"\n")
                except asyncio.LimitOverrunError as exc:
                    chunks.append(await self._reader.readexactly(exc.consumed))
                else:
                    chunks.append(line)
                    return b"".join(chunks)
        except asyncio.IncompleteReadError as exc:
            chunks.append(exc.partial)
            return b"".join(chunks)

    async def receive(self) -> dict[str, Any] | None:
        while True:
            raw = await self._read_line()
            if not raw:
                return None
            stripped = raw.strip()
            if not stripped:
                continue
            try:
                message = json.loads(stripped.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self.error = "invalid JSON frame on ACP stream"
                raise ValueError(self.error) from exc
            if not isinstance(message, dict) or (
                "id" not in message and not isinstance(message.get("method"), str)
            ):
                self.error = "invalid JSON-RPC frame on ACP stream"
                raise ValueError(self.error)
            if message.get("method") == "session/update":
                try:
                    schema.SessionNotification.model_validate(message.get("params"))
                except Exception as exc:
                    self.error = "malformed ACP session/update payload"
                    raise ValueError(self.error) from exc
            return message

    async def close(self) -> None:
        self._closed = True


async def _probe_catalog(profile: AcpProfile, argv: list[str], path_env: str) -> _CachedCatalog:
    with tempfile.TemporaryDirectory(prefix="groundly-acp-probe-") as tmp_dir:
        proc: asyncio.subprocess.Process | None = None
        conn: Any | None = None
        transport: _StrictStdioTransport | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                cwd=tmp_dir,
                env=_build_subprocess_env(profile, path_env),
                start_new_session=True,
                limit=_SUBPROCESS_LINE_LIMIT,
            )
            assert proc.stdin is not None and proc.stdout is not None
            transport = _StrictStdioTransport(proc.stdout, proc.stdin)
            conn = acp.connect_to_agent(
                _ProbeClient(),
                cast(Any, transport),
                use_unstable_protocol=True,
            )

            async def _handshake() -> schema.NewSessionResponse:
                init_resp = await conn.initialize(
                    protocol_version=acp.PROTOCOL_VERSION,
                    client_capabilities=_client_capabilities(),
                    client_info=schema.Implementation(name="groundly", version=_GROUNDLY_VERSION),
                )
                if init_resp.protocol_version != acp.PROTOCOL_VERSION:
                    raise ValueError(
                        f"unsupported ACP protocol version {init_resp.protocol_version!r}"
                    )
                return await conn.new_session(cwd=tmp_dir, mcp_servers=[], **profile.session_meta)

            session_resp = await asyncio.wait_for(_handshake(), timeout=DISCOVER_TIMEOUT_S)
            return _parse_catalog(profile, session_resp.config_options)
        except Exception as exc:
            if transport is not None and transport.error is not None:
                raise RuntimeError(transport.error) from exc
            raise
        finally:
            if proc is not None:
                await _terminate_proc(proc, conn, term_grace_s=1.0)


def _strip_groundly_prefix(candidate: str) -> str | None:
    text = candidate.strip()
    if text.startswith("Tool: "):
        text = text.removeprefix("Tool: ").strip()
    for prefix in _SERVER_PREFIXES:
        if text.startswith(prefix):
            return text.removeprefix(prefix).strip()
    return None


def _parse_tool_call(
    tool_call: Any,
    allowed_tools: frozenset[str],
    existing: tuple[str | None, str] | None = None,
) -> tuple[str | None, str]:
    name = getattr(tool_call, "name", None)
    title = getattr(tool_call, "title", None)
    meta = getattr(tool_call, "field_meta", None)

    structured: list[str] = []
    if isinstance(name, str) and name.strip():
        structured.append(name.strip())
    if isinstance(meta, dict):
        for key in ("toolName", "tool_name", "name"):
            val = meta.get(key)
            if isinstance(val, str) and val.strip():
                structured.append(val.strip())
        claude_meta = meta.get("claudeCode")
        if (
            isinstance(claude_meta, dict)
            and isinstance(claude_meta.get("toolName"), str)
            and (stripped := claude_meta["toolName"].strip())
        ):
            structured.append(stripped)
        if meta.get("server") == _PAGE_SERVER_NAME and isinstance(meta.get("tool"), str):
            structured.append(f"{_PAGE_SERVER_NAME}:{meta['tool'].strip()}")

    if structured:
        candidates = structured
    elif (
        (existing is None or existing[1] == "unknown_tool")
        and isinstance(title, str)
        and title.strip()
    ):
        candidates = [title.strip()]
    else:
        candidates = []

    for candidate in candidates:
        bare = _strip_groundly_prefix(candidate)
        if bare is not None and bare in allowed_tools:
            return bare, bare

    if existing is not None and (existing[0] is not None or not candidates):
        return existing
    display = candidates[0] if candidates else (existing[1] if existing else "unknown_tool")
    return None, display


def _parse_raw_output(raw_output: Any) -> tuple[dict[str, Any] | None, bool | None]:
    if raw_output is None:
        return None, None
    is_error: bool | None = None
    candidate = raw_output
    if isinstance(candidate, dict):
        if isinstance(candidate.get("isError"), bool):
            is_error = candidate["isError"]
        elif isinstance(candidate.get("is_error"), bool):
            is_error = candidate["is_error"]
        sc = candidate.get("structuredContent")
        if isinstance(sc, dict):
            result = sc.get("result")
            return (result if isinstance(result, dict) else sc), is_error
        if isinstance(candidate.get("content"), list):
            candidate = candidate["content"]
        else:
            return candidate, is_error
    if isinstance(candidate, list):
        texts = [
            item["text"]
            for item in candidate
            if isinstance(item, dict)
            and item.get("type") == "text"
            and isinstance(item.get("text"), str)
        ]
        if not texts:
            return None, is_error
        candidate = "".join(texts)
    if isinstance(candidate, str):
        try:
            parsed = json.loads(candidate)
        except ValueError:
            return None, is_error
        if isinstance(parsed, dict):
            return parsed, is_error
        return {"result": parsed}, is_error
    return None, is_error


def _extract_text(content: Any) -> str:
    if isinstance(content, schema.TextContentBlock):
        return content.text
    return ""


def _is_guardian_bookkeeping(update: Any) -> bool:
    tool_call_id = getattr(update, "tool_call_id", "")
    if isinstance(tool_call_id, str) and tool_call_id.startswith("guardian_assessment:"):
        return True
    return (
        getattr(update, "kind", None) == "think"
        and getattr(update, "title", None) == "Guardian Review"
    )


def _format_request_error(exc: acp.RequestError, stderr_tail: str) -> str:
    parts = [str(exc)]
    if isinstance(exc.data, dict):
        hint = exc.data.get("hint") or exc.data.get("detail") or exc.data.get("message")
        if isinstance(hint, str) and hint.strip():
            parts.append(hint.strip())
    elif isinstance(exc.data, str) and exc.data.strip():
        parts.append(exc.data.strip())
    msg = " — ".join(parts)
    if stderr_tail:
        msg = f"{msg}: {stderr_tail}"
    return msg


def _supports_antigravity_system_prompt(init_resp: schema.InitializeResponse) -> bool:
    caps = init_resp.agent_capabilities
    if caps is None or not isinstance(caps.field_meta, dict):
        return False
    ag = caps.field_meta.get("antigravity")
    return isinstance(ag, dict) and ag.get("systemPrompt") is not None


def _build_mcp_server(spec: RunSpec) -> schema.McpServerStdio:
    env_map = {k: v for k, v in os.environ.items() if k.startswith(("HF_", "GROUNDLY_"))}
    env_map["GROUNDLY_HOME"] = str(groundly_home().resolve())
    return schema.McpServerStdio(
        name=_PAGE_SERVER_NAME,
        command=sys.executable,
        args=[
            "-P",
            "-m",
            "groundly",
            "mcp",
            "--page-flow",
            spec.kind,
            "--page-subject",
            spec.subject,
            "--page-outcome-file",
            str(spec.outcome_file),
        ],
        env=[schema.EnvVariable(name=k, value=v) for k, v in sorted(env_map.items())],
    )


def _find_select_option(
    config_options: Sequence[Any] | None,
    category: str,
    *candidate_ids: str | None,
) -> schema.SessionConfigOptionSelect | None:
    selects = [
        opt for opt in (config_options or ()) if isinstance(opt, schema.SessionConfigOptionSelect)
    ]
    for opt in selects:
        if opt.category == category:
            return opt
    for cid in candidate_ids:
        if not cid:
            continue
        for opt in selects:
            if opt.id == cid:
                return opt
    return None


def _verify_applied_option(
    config_options: Sequence[Any], config_id: str, expected_value: str
) -> bool:
    for opt in config_options:
        if isinstance(opt, schema.SessionConfigOptionSelect) and opt.id == config_id:
            return opt.current_value == expected_value
    return False


def _extract_execution_id(update: Any, raw_output: Any) -> str | None:
    meta = getattr(update, "field_meta", None)
    if isinstance(meta, dict):
        if isinstance(meta.get("execution_id"), str) and meta["execution_id"]:
            return meta["execution_id"]
        groundly_meta = meta.get("groundly")
        if (
            isinstance(groundly_meta, dict)
            and isinstance(groundly_meta.get("execution_id"), str)
            and groundly_meta["execution_id"]
        ):
            return groundly_meta["execution_id"]
    if isinstance(raw_output, dict):
        eid = raw_output.get("execution_id")
        if isinstance(eid, str) and eid:
            return eid
    return None


@dataclass
class _CallState:
    groundly_name: str | None
    display_name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    started: bool = False
    ended: bool = False
    unasked_flagged: bool = False
    denied_via_permission: bool = False


class _AcpClient(_ProbeClient):
    """ACP Client enforcing permission isolation and translating updates into RunEvents."""

    _disabled_context = "for Groundly page runs"

    def __init__(
        self,
        spec: RunSpec,
        emit: Callable[[RunEvent], None],
        on_violation: Callable[[AuditViolation], None] | None = None,
        *,
        defer_permission_violation: bool = False,
    ) -> None:
        self._spec = spec
        self._emit = emit
        self._on_violation = on_violation
        self._defer_permission_violation = defer_permission_violation
        self._channel: Literal["thinking", "text"] | None = None
        self._summary = ""
        self._calls: dict[str, _CallState] = {}
        self._aborted = False
        self._perm_responses_queued = 0
        self._perm_responses_flushed = 0
        self._pending_violation: tuple[int, AuditViolation] | None = None

    def summary(self) -> str | None:
        return self._summary or None

    def _lookup_outcome_by_execution_id(
        self, execution_id: str
    ) -> tuple[bool, dict[str, Any] | None, bool]:
        try:
            text = self._spec.outcome_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False, None, False
        for raw_line in text.splitlines():
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                row = json.loads(stripped)
            except ValueError:
                continue
            if not isinstance(row, dict) or row.get("execution_id") != execution_id:
                continue
            is_err = bool(row.get("is_error", False))
            result = row.get("result")
            if isinstance(result, dict):
                return True, result, is_err
            if result is not None:
                return True, {"result": result}, is_err
            return True, None, is_err
        return False, None, False

    def _resolve_tool_output(
        self, update: Any, status: str | None
    ) -> tuple[dict[str, Any] | None, bool]:
        parsed, parsed_err = _parse_raw_output(update.raw_output)
        if parsed is not None:
            is_err = parsed_err if parsed_err is not None else (status == "failed")
            return parsed, is_err
        execution_id = _extract_execution_id(update, update.raw_output)
        if execution_id is not None:
            found, matched_output, matched_err = self._lookup_outcome_by_execution_id(execution_id)
            if found:
                return matched_output, matched_err or bool(parsed_err)
        return None, bool(parsed_err) or (status == "failed")

    def _flag_violation(self, violation: AuditViolation) -> None:
        self._aborted = True
        self._emit(violation)
        if self._on_violation is not None:
            self._on_violation(violation)

    def flush_pending_violation(self) -> None:
        pending = self._pending_violation
        if pending is None:
            return
        self._pending_violation = None
        self._flag_violation(pending[1])

    def note_response_sent(self, message: dict[str, Any]) -> None:
        result = message.get("result")
        if not isinstance(result, dict) or "outcome" not in result:
            return
        self._perm_responses_flushed += 1
        if (
            self._pending_violation is not None
            and self._perm_responses_flushed >= self._pending_violation[0]
        ):
            self.flush_pending_violation()

    async def request_permission(
        self,
        session_id: str,
        tool_call: schema.ToolCallUpdate,
        options: list[schema.PermissionOption],
        **kwargs: Any,
    ) -> schema.RequestPermissionResponse:
        if self._aborted:
            self._perm_responses_queued += 1
            return schema.RequestPermissionResponse(outcome=schema.DeniedOutcome())
        prev = self._calls.get(tool_call.tool_call_id)
        existing = (prev.groundly_name, prev.display_name) if prev else None
        groundly_name, display_name = _parse_tool_call(
            tool_call, self._spec.allowed_tools, existing=existing
        )
        if groundly_name is not None:
            allow = next((o for o in options if o.kind == "allow_once"), None)
            if allow is not None:
                self._perm_responses_queued += 1
                return schema.RequestPermissionResponse(
                    outcome=schema.AllowedOutcome(option_id=allow.option_id)
                )
            allow_any = next((o for o in options if o.kind == "allow_always"), None)
            if allow_any is not None:
                self._perm_responses_queued += 1
                return schema.RequestPermissionResponse(
                    outcome=schema.AllowedOutcome(option_id=allow_any.option_id)
                )
            logger.warning(
                "ACP agent offered no allow option for Groundly tool %r; cancelling request",
                display_name,
            )
            self._perm_responses_queued += 1
            return schema.RequestPermissionResponse(outcome=schema.DeniedOutcome())

        logger.warning("Denied permission for non-Groundly tool %r; aborting run", display_name)
        state = prev or _CallState(groundly_name=None, display_name=display_name)
        state.denied_via_permission = True
        self._calls[tool_call.tool_call_id] = state
        self._aborted = True
        self._perm_responses_queued += 1
        violation = AuditViolation(tool=display_name, action="denied")
        self._pending_violation = (self._perm_responses_queued, violation)
        if not self._defer_permission_violation:
            asyncio.get_running_loop().call_soon(self.flush_pending_violation)
        reject = next(
            (o for o in options if o.kind in ("reject_once", "reject_always")),
            None,
        )
        if reject is not None:
            return schema.RequestPermissionResponse(
                outcome=schema.AllowedOutcome(option_id=reject.option_id)
            )
        return schema.RequestPermissionResponse(outcome=schema.DeniedOutcome())

    def _handle_chunk(self, channel: Literal["thinking", "text"], text: str) -> None:
        if self._aborted or not text:
            return
        if self._channel != channel:
            self._channel = channel
            if channel == "text":
                self._summary = ""
            self._emit(DeltaBlockStart(channel))
        self._emit(DeltaChunk(channel, text))
        if channel == "text" and len(self._summary) < MAX_SUMMARY_CHARS:
            self._summary = (self._summary + text)[:MAX_SUMMARY_CHARS]

    def _handle_tool_update(self, update: schema.ToolCallStart | schema.ToolCallProgress) -> None:
        if self._aborted or _is_guardian_bookkeeping(update):
            return
        call_id = update.tool_call_id
        prev = self._calls.get(call_id)
        existing_names = (prev.groundly_name, prev.display_name) if prev else None
        groundly_name, display_name = _parse_tool_call(
            update, self._spec.allowed_tools, existing=existing_names
        )
        state = prev or _CallState(groundly_name=groundly_name, display_name=display_name)
        state.groundly_name = groundly_name
        state.display_name = display_name
        if isinstance(update.raw_input, dict) and update.raw_input:
            state.arguments = update.raw_input
        self._calls[call_id] = state

        status = update.status or ("pending" if isinstance(update, schema.ToolCallStart) else None)
        if state.groundly_name is not None:
            if not state.started and (
                status in ("in_progress", "completed", "failed")
                or (status == "pending" and bool(state.arguments))
            ):
                state.started = True
                self._channel = None
                self._emit(ToolStart(call_id, state.groundly_name, state.arguments))
            if not state.ended and status in ("completed", "failed"):
                state.ended = True
                output, is_err = self._resolve_tool_output(update, status)
                self._emit(ToolEnd(call_id, state.groundly_name, output, is_err))
            return

        if (
            not state.denied_via_permission
            and not state.unasked_flagged
            and status in ("in_progress", "completed", "failed")
        ):
            state.unasked_flagged = True
            logger.warning(
                "Observed unasked non-Groundly tool %r; aborting run", state.display_name
            )
            self._flag_violation(AuditViolation(tool=state.display_name, action="ran_unasked"))

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        meta = getattr(update, "field_meta", None)
        if isinstance(meta, dict):
            claude_rl = meta.get("_claude/rateLimit")
            if isinstance(claude_rl, dict) and claude_rl.get("status") == "rejected":
                provider_usage.invalidate("claude")
        if isinstance(update, schema.AgentThoughtChunk):
            self._handle_chunk("thinking", _extract_text(update.content))
        elif isinstance(update, schema.AgentMessageChunk):
            self._handle_chunk("text", _extract_text(update.content))
        elif isinstance(update, (schema.ToolCallStart, schema.ToolCallProgress)):
            self._handle_tool_update(update)


class AcpRunHandle:
    """Live RunHandle bridging a worker thread + asyncio ACP connection to Runner's iterator."""

    def __init__(
        self,
        profile: AcpProfile,
        spec: RunSpec,
        argv: list[str],
        discovered_ids: tuple[str | None, str | None],
        cache_key: tuple[Any, ...] | None = None,
    ) -> None:
        self._profile = profile
        self._spec = spec
        self._argv = argv
        self._discovered_ids = discovered_ids
        self._cache_key = cache_key
        self._events: queue.Queue[RunEvent | BaseException | None] = queue.Queue()
        self._lock = threading.Lock()
        self._stop_lock = threading.Lock()
        self._stop_requested = False
        self._teardown_started = False
        self._teardown_done = threading.Event()
        self._proc_exited = threading.Event()
        self._done = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._conn: Any | None = None
        self._session_id: str | None = None
        self._exit_code: int | None = None
        self._stderr_file: IO[bytes] | None = None
        self._stderr_lock = threading.Lock()
        self._stderr_cache = ""
        self._thread = threading.Thread(
            target=self._run_worker,
            name=f"acp-{profile.id}",
            daemon=True,
        )
        self._thread.start()

    def _emit(self, event: RunEvent) -> None:
        self._events.put(event)

    def _invalidate_cache(self) -> None:
        if self._cache_key is not None:
            with _CACHE_LOCK:
                _DISCOVERY_CACHE.pop(self._cache_key, None)

    def _read_stderr_file_locked(self) -> str:
        if self._stderr_file is None:
            return self._stderr_cache
        try:
            self._stderr_file.seek(0)
            data = self._stderr_file.read()
            self._stderr_cache = data.decode(errors="replace")
        except (OSError, ValueError):
            pass
        return self._stderr_cache

    def _prepare_session_payload(
        self, init_resp: schema.InitializeResponse, skill_text: str
    ) -> tuple[schema.SystemPrompt | None, dict[str, Any], str]:
        meta = dict(self._profile.session_meta)
        if self._profile.skill_delivery == "system_prompt":
            sys_prompt = schema.SystemPrompt(
                mode="append",
                content=[schema.TextContentBlock(text=skill_text)],
            )
            return sys_prompt, meta, self._spec.prompt
        if (
            self._profile.skill_delivery == "antigravity_meta"
            and _supports_antigravity_system_prompt(init_resp)
        ):
            meta["antigravity"] = {"systemPrompt": {"append": skill_text}}
            return None, meta, self._spec.prompt
        return None, meta, f"{skill_text}\n\n{self._spec.prompt}"

    async def _apply_select_setting(
        self,
        conn: Any,
        session_id: str,
        config_options: Sequence[Any] | None,
        *,
        setting_name: str,
        category: str,
        candidate_ids: tuple[str | None, ...],
        requested_value: str,
    ) -> tuple[Sequence[Any] | None, tuple[str, str] | None]:
        opt = _find_select_option(config_options, category, *candidate_ids)
        values = (
            {item.value for item in _flatten_select_options(opt.options)}
            if opt is not None
            else set()
        )
        if opt is None or requested_value not in values:
            self._invalidate_cache()
            return config_options, (
                "invalid_selection",
                f"{self._profile.label} does not support {setting_name} {requested_value!r}",
            )
        resp = await asyncio.wait_for(
            conn.set_config_option(
                config_id=opt.id,
                session_id=session_id,
                value=requested_value,
            ),
            timeout=HANDSHAKE_TIMEOUT_S,
        )
        if resp.config_options and not _verify_applied_option(
            resp.config_options, opt.id, requested_value
        ):
            self._invalidate_cache()
            return config_options, (
                "invalid_selection",
                f"{self._profile.label} did not apply {setting_name} {requested_value!r}",
            )
        return (resp.config_options or config_options), None

    async def _apply_session_settings(
        self,
        conn: Any,
        session_id: str,
        session_resp: schema.NewSessionResponse,
    ) -> tuple[str, str] | None:
        if self._profile.target_mode:
            if session_resp.modes is None:
                if self._profile.require_target_mode:
                    return (
                        "incompatible_host",
                        (
                            f"{self._profile.label} did not advertise session modes required for "
                            f"{self._profile.target_mode!r}"
                        ),
                    )
            else:
                available = {m.id for m in session_resp.modes.available_modes}
                if self._profile.target_mode not in available:
                    return (
                        "incompatible_host",
                        (
                            f"{self._profile.label} does not support required mode "
                            f"{self._profile.target_mode!r}"
                        ),
                    )
                await asyncio.wait_for(
                    conn.set_session_mode(
                        session_id=session_id,
                        mode_id=self._profile.target_mode,
                    ),
                    timeout=HANDSHAKE_TIMEOUT_S,
                )

        config_options: Sequence[Any] | None = session_resp.config_options
        discovered_model_id, discovered_effort_id = self._discovered_ids
        settings = (
            (
                "model",
                "model",
                (discovered_model_id, self._profile.default_model_config_id),
                self._spec.selection.model,
            ),
            (
                "effort",
                "thought_level",
                (discovered_effort_id, self._profile.default_effort_config_id),
                self._spec.selection.effort,
            ),
        )
        for setting_name, category, candidate_ids, requested in settings:
            if requested is None:
                continue
            config_options, err = await self._apply_select_setting(
                conn,
                session_id,
                config_options,
                setting_name=setting_name,
                category=category,
                candidate_ids=candidate_ids,
                requested_value=requested,
            )
            if err is not None:
                return err
        return None

    def _emit_violation_done(self, violation: AuditViolation) -> None:
        detail = (
            f"Denied non-Groundly tool {violation.tool}"
            if violation.action == "denied"
            else f"Unasked non-Groundly tool {violation.tool}"
        )
        self._emit(RunDone(summary=None, error=("isolation_violation", detail)))

    async def _run_async(self) -> None:
        loop = asyncio.get_running_loop()
        with self._lock:
            self._loop = loop
        with tempfile.TemporaryFile() as stderr_file:
            with self._stderr_lock:
                self._stderr_file = stderr_file

            proc: asyncio.subprocess.Process | None = None
            conn: Any | None = None
            transport: _StrictStdioTransport | None = None
            violation_event = asyncio.Event()
            aborted_violations: list[AuditViolation] = []

            def on_violation(violation: AuditViolation) -> None:
                if not aborted_violations:
                    aborted_violations.append(violation)
                loop.call_soon(violation_event.set)

            client = _AcpClient(
                self._spec,
                self._emit,
                on_violation=on_violation,
                defer_permission_violation=True,
            )

            def on_stream_event(stream_event: StreamEvent) -> None:
                if stream_event.direction != StreamDirection.OUTGOING:
                    return
                msg = stream_event.message
                if "id" in msg and "method" not in msg:
                    client.note_response_sent(msg)

            env = _build_subprocess_env(self._profile, self._spec.path_env)
            try:
                proc = await asyncio.create_subprocess_exec(
                    *self._argv,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=stderr_file.fileno(),
                    cwd=str(self._spec.cwd),
                    env=env,
                    start_new_session=True,
                    limit=_SUBPROCESS_LINE_LIMIT,
                )
                with self._lock:
                    self._proc = proc
                if self._stop_requested:
                    return
                assert proc.stdin is not None and proc.stdout is not None
                transport = _StrictStdioTransport(proc.stdout, proc.stdin)
                conn = acp.connect_to_agent(
                    client,
                    cast(Any, transport),
                    use_unstable_protocol=True,
                    observers=[on_stream_event],
                )
                with self._lock:
                    self._conn = conn

                init_resp = await asyncio.wait_for(
                    conn.initialize(
                        protocol_version=acp.PROTOCOL_VERSION,
                        client_capabilities=_client_capabilities(),
                        client_info=schema.Implementation(
                            name="groundly", version=_GROUNDLY_VERSION
                        ),
                    ),
                    timeout=HANDSHAKE_TIMEOUT_S,
                )
                if init_resp.protocol_version != acp.PROTOCOL_VERSION:
                    self._emit(
                        RunDone(
                            summary=None,
                            error=(
                                "incompatible_host",
                                (
                                    f"{self._profile.label} reported unsupported ACP protocol "
                                    f"version {init_resp.protocol_version!r}"
                                ),
                            ),
                        )
                    )
                    return

                skill_text = Path(self._spec.skill_path).read_text(encoding="utf-8")
                system_prompt, session_meta, prompt_text = self._prepare_session_payload(
                    init_resp, skill_text
                )
                session_resp = await asyncio.wait_for(
                    conn.new_session(
                        cwd=str(self._spec.cwd),
                        mcp_servers=[_build_mcp_server(self._spec)],
                        system_prompt=system_prompt,
                        **session_meta,
                    ),
                    timeout=HANDSHAKE_TIMEOUT_S,
                )
                session_id = session_resp.session_id
                with self._lock:
                    self._session_id = session_id

                setting_err = await self._apply_session_settings(conn, session_id, session_resp)
                if setting_err is not None:
                    self._emit(RunDone(summary=None, error=setting_err))
                    return

                if self._stop_requested:
                    return
                self._emit(ReadyEvent())
                prompt_task = asyncio.create_task(
                    conn.prompt(
                        session_id=session_id,
                        prompt=[schema.TextContentBlock(text=prompt_text)],
                    )
                )
                violation_task = asyncio.create_task(violation_event.wait())
                done, _ = await asyncio.wait(
                    {prompt_task, violation_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if aborted_violations or violation_task in done:
                    if not prompt_task.done():
                        prompt_task.cancel()
                    with contextlib.suppress(BaseException):
                        await prompt_task
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(conn.cancel(session_id), timeout=0.5)
                    self._emit_violation_done(aborted_violations[0])
                    return
                violation_task.cancel()
                with contextlib.suppress(BaseException):
                    await violation_task
                prompt_resp = prompt_task.result()
                client.flush_pending_violation()
                if aborted_violations:
                    self._emit_violation_done(aborted_violations[0])
                    return
                if self._stop_requested or prompt_resp.stop_reason == "cancelled":
                    return
                if prompt_resp.stop_reason == "refusal":
                    self._emit(
                        RunDone(
                            summary=None,
                            error=("host_error", f"{self._profile.label} refused the prompt"),
                        )
                    )
                    return
                self._emit(RunDone(summary=client.summary(), error=None))
            except acp.RequestError as exc:
                if not self._stop_requested:
                    detail = _format_request_error(exc, self.stderr_tail())
                    self._emit(RunDone(summary=None, error=("host_error", detail)))
            except TimeoutError:
                if not self._stop_requested:
                    tail = self.stderr_tail()
                    detail = f"{self._profile.label} timed out during ACP handshake"
                    if tail:
                        detail = f"{detail}: {tail}"
                    self._emit(RunDone(summary=None, error=("host_error", detail)))
            except (ConnectionError, EOFError, asyncio.IncompleteReadError):
                client.flush_pending_violation()
                if aborted_violations and not self._stop_requested:
                    self._emit_violation_done(aborted_violations[0])
                    return
                if not self._stop_requested and transport is not None and transport.error:
                    self._emit(
                        RunDone(
                            summary=None,
                            error=(
                                "host_error",
                                (
                                    f"{self._profile.label} sent malformed ACP output: "
                                    f"{transport.error}"
                                ),
                            ),
                        )
                    )
                return
            except Exception as exc:  # noqa: BLE001 - forward unexpected driver failures to Runner
                if not self._stop_requested:
                    if proc is not None and proc.returncode is not None:
                        return
                    self._events.put(exc)
            finally:
                if proc is not None:
                    code = await _terminate_proc(proc, conn)
                    self._exit_code = code
                self._proc_exited.set()
                with self._stderr_lock:
                    self._read_stderr_file_locked()
                    self._stderr_file = None
                with self._lock:
                    self._loop = None

    def _run_worker(self) -> None:
        try:
            asyncio.run(self._run_async())
        finally:
            self._proc_exited.set()
            self._done.set()
            self._events.put(None)

    def events(self) -> Iterator[RunEvent]:
        while True:
            item = self._events.get()
            if item is None:
                return
            if isinstance(item, BaseException):
                raise item
            yield item

    def stop(self) -> None:
        with self._stop_lock:
            self._stop_requested = True
            if self._teardown_started:
                already_running = True
            else:
                self._teardown_started = True
                already_running = False
        if already_running:
            self._teardown_done.wait(timeout=CANCEL_GRACE_S + TERM_GRACE_S + 2.0)
            return

        try:
            with self._lock:
                loop, conn, proc, session_id = (
                    self._loop,
                    self._conn,
                    self._proc,
                    self._session_id,
                )
            deadline = time.monotonic() + CANCEL_GRACE_S
            if loop is not None and conn is not None and session_id is not None:
                with contextlib.suppress(RuntimeError):
                    fut = asyncio.run_coroutine_threadsafe(conn.cancel(session_id), loop)
                    with contextlib.suppress(Exception):
                        fut.result(timeout=CANCEL_GRACE_S)
            remaining = max(0.0, deadline - time.monotonic())
            if not self._proc_exited.wait(timeout=remaining) and proc is not None:
                if loop is not None and proc.stdin is not None:
                    with contextlib.suppress(RuntimeError):
                        loop.call_soon_threadsafe(proc.stdin.close)
                _kill_process_group(proc.pid, signal.SIGTERM)
                if not self._proc_exited.wait(timeout=TERM_GRACE_S):
                    _kill_process_group(proc.pid, signal.SIGKILL)
                    self._proc_exited.wait(timeout=1.0)
            self._thread.join(timeout=2.0)
        finally:
            self._teardown_done.set()

    def alive(self) -> bool:
        return self._thread.is_alive() and not self._done.is_set()

    def wait(self) -> int | None:
        self._thread.join()
        return self._exit_code

    def stderr_tail(self, max_bytes: int = 500) -> str:
        with self._stderr_lock:
            text = self._read_stderr_file_locked()
        return text[-max_bytes:].strip()


def _run_coro_sync(coro_fn: Callable[[], Coroutine[Any, Any, _T]]) -> _T:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro_fn())
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(coro_fn())).result()


VerifiedLaunch = _VerifiedLaunch
ProbeClient = _ProbeClient
StrictStdioTransport = _StrictStdioTransport
SUBPROCESS_LINE_LIMIT = _SUBPROCESS_LINE_LIMIT
resolve_qualified_launch = _resolve_qualified
build_subprocess_env = _build_subprocess_env
client_capabilities = _client_capabilities
terminate_proc = _terminate_proc
run_coro_sync = _run_coro_sync
GROUNDLY_VERSION = _GROUNDLY_VERSION


class AcpDriver:
    """AgentDriver driving an ACP-compatible CLI or adapter using an AcpProfile."""

    def __init__(self, profile: AcpProfile) -> None:
        validate_profile_id(profile.id)
        self.profile = profile
        self.id: ProviderId = profile.id
        self.label: str = profile.label

    def _assert_identity(self, spec: RunSpec | None = None) -> None:
        if self.id != self.profile.id:
            raise RunError(
                "provider_unavailable",
                f"ACP profile/key mismatch: driver id {self.id!r} != {self.profile.id!r}",
                503,
            )
        if spec is not None and spec.selection.provider != self.id:
            raise RunError(
                "provider_unavailable",
                f"selection {spec.selection.provider!r} does not match driver {self.id!r}",
                503,
            )

    def _resolve_cache(
        self, path_env: str, *, flow: str | None = None
    ) -> tuple[_VerifiedLaunch, _CachedCatalog | None]:
        self._assert_identity()
        verified = _resolve_qualified(self.profile, path_env, flow=flow)
        with _CACHE_LOCK:
            return verified, _DISCOVERY_CACHE.get(verified.cache_key)

    def discover(self, path_env: str, *, probe_usage: bool = True) -> ProviderInfo:
        verified, cached = self._resolve_cache(path_env)
        if cached is not None:
            usage = provider_usage.get_provider_usage(
                self.profile, verified, path_env, probe_on_miss=probe_usage
            )
            return cached.info.model_copy(update={"usage": usage})

        try:
            catalog = _run_coro_sync(
                lambda: _probe_catalog(self.profile, list(verified.argv), path_env)
            )
        except Exception as exc:
            logger.debug("%s ACP catalog probe failed: %s", self.label, exc)
            raise RunError(
                "incompatible_host",
                "Installed executable does not support isolated ACP runs.",
                503,
            ) from exc

        with _CACHE_LOCK:
            _DISCOVERY_CACHE[verified.cache_key] = catalog
        usage = provider_usage.get_provider_usage(
            self.profile, verified, path_env, probe_on_miss=probe_usage
        )
        return catalog.info.model_copy(update={"usage": usage})

    def launch(self, spec: RunSpec) -> AcpRunHandle:
        self._assert_identity(spec)
        if spec.selection.model is None and not self.profile.supports_default_model:
            raise RunError("invalid_selection", f"Choose an available {self.label} model", 400)
        verified, cached = self._resolve_cache(spec.path_env, flow=spec.kind)
        discovered_ids = (
            (cached.model_config_id, cached.effort_config_id)
            if cached is not None
            else (None, None)
        )
        return AcpRunHandle(
            self.profile,
            spec,
            list(verified.argv),
            discovered_ids,
            cache_key=verified.cache_key,
        )
