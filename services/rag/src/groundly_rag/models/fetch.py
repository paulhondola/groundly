"""Model fetch process: the sole component allowed to touch the network for model files."""

import argparse
import errno
import hashlib
import os
import re
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from groundly_rag.lifeline import exit_at_eof
from groundly_rag.models.catalog import ModelFile, ModelSpec, catalog
from groundly_rag.models.paths import check_model, check_tree, is_link

_CHUNK_BYTES = 1024 * 1024
_CONTENT_RANGE_RE = re.compile(r"^bytes\s+(\d+)-(\d+)/(\d+|\*)$")


class FetchFailed(RuntimeError):
    """Named failure from fetching, verifying, or converting a model."""


def staging_dir(root: Path, spec: ModelSpec) -> Path:
    """Return the per-revision staging directory for `spec` under `root`."""
    return root / spec.name / f".{spec.folder}.staging"


def _endpoint_host(endpoint: str) -> str:
    parsed = urlsplit(endpoint)
    return parsed.hostname or parsed.netloc or endpoint


def _existing_ancestor(path: Path) -> Path:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return probe


def _format_bytes(size: int) -> str:
    if size >= 1_000_000_000:
        return f"{size / 1_000_000_000:.1f} GB"
    if size >= 1_000_000:
        return f"{size / 1_000_000:.1f} MB"
    if size >= 1_000:
        return f"{size / 1_000:.1f} KB"
    return f"{size} B"


def _hash_file(path: Path):
    digest = hashlib.sha256()
    with path.open("rb") as fp:
        while chunk := fp.read(_CHUNK_BYTES):
            digest.update(chunk)
    return digest


def _prepare_staging(spec: ModelSpec, root: Path) -> tuple[set[str], int]:
    """Prune corrupt full/oversize staged files and return (already_verified, bytes_needed)."""
    verified: set[str] = set()
    needed = spec.scratch
    for f in spec.files:
        dest = _checked_staging(root, spec) / "source" / f.dest
        if not dest.is_file():
            needed += f.size
            continue
        on_disk = dest.stat().st_size
        if on_disk > f.size:
            dest.unlink()
            needed += f.size
        elif on_disk == f.size:
            if _hash_file(dest).hexdigest() == f.sha256:
                verified.add(f.dest)
            else:
                _checked_staging(root, spec)
                dest.unlink()
                needed += f.size
        else:
            needed += f.size - on_disk
    return verified, needed


def _parse_content_range_start(header: str) -> int | None:
    match = _CONTENT_RANGE_RE.fullmatch(header.strip())
    if match is None:
        return None
    return int(match.group(1))


def _download_file(
    client: httpx.Client, endpoint: str, host: str, f: ModelFile, root: Path, spec: ModelSpec
) -> None:
    staging = _checked_staging(root, spec)
    dest = staging / "source" / f.dest
    label = Path(f.path).name
    existing_size = dest.stat().st_size if dest.is_file() else 0
    if 0 < existing_size < f.size:
        offset = existing_size
        digest = _hash_file(dest)
    else:
        offset = 0
        digest = hashlib.sha256()

    headers: dict[str, str] = {"Accept-Encoding": "identity"}
    if offset > 0:
        headers["Range"] = f"bytes={offset}-"

    url = f"{endpoint.rstrip('/')}/{f.repo}/resolve/{f.revision}/{f.path}"

    try:
        with client.stream("GET", url, headers=headers) as resp:
            if resp.status_code == 200:
                resume = False
                digest = hashlib.sha256()
            elif resp.status_code == 206 and offset > 0:
                cr_header = resp.headers.get("Content-Range")
                if cr_header is None:
                    resume = True
                else:
                    start = _parse_content_range_start(cr_header)
                    if start == offset:
                        resume = True
                    elif start == 0:
                        resume = False
                        digest = hashlib.sha256()
                    else:
                        raise FetchFailed(f"{host} answered invalid Content-Range for {label}")
            elif resp.status_code == 206 and offset == 0:
                cr_header = resp.headers.get("Content-Range")
                if cr_header is not None and _parse_content_range_start(cr_header) != 0:
                    raise FetchFailed(f"{host} answered invalid Content-Range for {label}")
                resume = False
            else:
                raise FetchFailed(f"{host} answered HTTP {resp.status_code} for {label}")

            cl_raw = resp.headers.get("Content-Length")
            encoding = resp.headers.get("Content-Encoding", "identity").lower()
            expected_body = (
                int(cl_raw)
                if cl_raw is not None and cl_raw.isdigit() and encoding == "identity"
                else None
            )

            # The server may have taken a long time to answer.
            _checked_staging(root, spec)
            dest.parent.mkdir(parents=True, exist_ok=True)
            mode = "ab" if resume else "wb"
            base_offset = offset if resume else 0
            body_read = 0
            with dest.open(mode) as fp:
                for chunk in resp.iter_bytes():
                    if not chunk:
                        continue
                    fp.write(chunk)
                    digest.update(chunk)
                    body_read += len(chunk)
                    if base_offset + body_read > f.size:
                        break

            if (
                base_offset + body_read <= f.size
                and expected_body is not None
                and body_read < expected_body
            ):
                raise FetchFailed(f"no network — cannot reach {host}")
    except httpx.HTTPError as exc:
        raise FetchFailed(f"no network — cannot reach {host}") from exc
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise FetchFailed("not enough disk space — disk full during download") from exc
        reason = exc.strerror or type(exc).__name__
        raise FetchFailed(f"filesystem error writing {label} — {reason}") from exc

    _checked_staging(root, spec)
    if not dest.is_file() or dest.stat().st_size != f.size or digest.hexdigest() != f.sha256:
        dest.unlink(missing_ok=True)
        raise FetchFailed(f"{label} failed its check — try again")


_REVISION = re.compile(r"[a-f0-9]{12}(?:-[a-f0-9]{12})*(?:-mlx|-torch)?")


def _cleanup_other_entries(model_dir: Path, final: Path) -> None:
    """Only retire published revisions and their matching staging directories."""
    for entry in model_dir.iterdir():
        name = entry.name
        if name.startswith(".") and name.endswith(".staging"):
            name = name[1 : -len(".staging")]
        if entry == final or not _REVISION.fullmatch(name) or is_link(entry):
            continue
        if entry.is_dir():
            shutil.rmtree(entry, ignore_errors=True)


def _checked_staging(root: Path, spec: ModelSpec) -> Path:
    staging = staging_dir(root, spec)
    try:
        check_model(root, spec.name, spec.folder)
        check_tree(staging)
    except OSError as exc:
        raise FetchFailed(str(exc)) from exc
    return staging


def fetch(spec: ModelSpec, root: Path, endpoint: str = "https://huggingface.co") -> Path:
    """Download, verify, finalize, and atomically install `spec` under `root / spec.name`."""
    model_dir = root / spec.name
    final = model_dir / spec.folder
    staging = _checked_staging(root, spec)
    if final.is_dir():
        return final
    source = staging / "source"
    out = staging / "out"

    shutil.rmtree(out, ignore_errors=True)
    verified, needed = _prepare_staging(spec, root)
    free = shutil.disk_usage(_existing_ancestor(model_dir)).free
    if free < needed:
        raise FetchFailed(
            f"not enough disk space — needs {_format_bytes(needed)}, {_format_bytes(free)} free"
        )

    host = _endpoint_host(endpoint)
    # trust_env keeps HTTP(S)_PROXY and SSL_CERT_*, while auth=httpx.Auth() blocks .netrc.
    with httpx.Client(
        follow_redirects=True,
        trust_env=True,
        auth=httpx.Auth(),
        timeout=httpx.Timeout(30.0, connect=10.0),
    ) as client:
        for f in spec.files:
            if f.dest in verified:
                continue
            _download_file(client, endpoint, host, f, root, spec)

    _checked_staging(root, spec)
    out.mkdir(parents=True)
    try:
        spec.finish(source, out)
    except Exception as exc:
        _checked_staging(root, spec)
        shutil.rmtree(out, ignore_errors=True)
        raise FetchFailed(f"conversion failed — {type(exc).__name__}") from exc

    _checked_staging(root, spec)
    try:
        os.replace(out, final)
    except OSError as exc:
        raise FetchFailed(f"could not install {spec.name} — {type(exc).__name__}") from exc

    _checked_staging(root, spec)
    _cleanup_other_entries(model_dir, final)
    return final


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="groundly_rag.models.fetch")
    parser.add_argument("--engine", choices=("mlx", "torch"), required=True)
    parser.add_argument("name")
    parser.add_argument("root", type=Path)
    args = parser.parse_args(argv)

    exit_at_eof(sys.stdin.buffer, grace=0)

    specs = catalog(mlx=(args.engine == "mlx"))
    spec = specs.get(args.name)
    if spec is None:
        print(f"unknown model {args.name!r}", file=sys.stderr)
        return 1

    endpoint = os.environ.get("HF_ENDPOINT") or "https://huggingface.co"
    try:
        fetch(spec, args.root, endpoint=endpoint)
    except FetchFailed as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)
