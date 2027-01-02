"""Local model store: serves verified model folders by path and deduplicates fetches."""

import contextlib
import contextvars
import os
import shutil
import signal
import stat
import subprocess
import sys
import threading
from collections.abc import Container, Iterable
from concurrent.futures import FIRST_EXCEPTION, Future, wait
from pathlib import Path
from uuid import uuid4

from groundly_contracts.api import ModelInfo, ModelList
from groundly_telemetry import traced

from groundly_rag.embedding.mlx_xlmr import mlx_available
from groundly_rag.models.catalog import ModelSpec, catalog
from groundly_rag.models.fetch import staging_dir
from groundly_rag.models.paths import check_directory, check_model, is_link

_FETCH_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "HOME",
    "USERPROFILE",
    "SYSTEMROOT",
    "TMPDIR",
    "TEMP",
    "TMP",
    "LANG",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "HF_ENDPOINT",
    "HTTP_PROXY",
    "http_proxy",
    "HTTPS_PROXY",
    "https_proxy",
    "ALL_PROXY",
    "all_proxy",
    "NO_PROXY",
    "no_proxy",
)


class ModelFetchError(RuntimeError):
    """A model fetch subprocess failed or exited abnormally."""

    def __init__(self, name: str, reason: str) -> None:
        self.name = name
        self.reason = reason
        super().__init__(f"could not install {name}: {reason}")


class ModelMissing(RuntimeError):
    """A model folder is not installed under Groundly's model root. `reason` says what is wrong
    with one that can't be used; None means it is simply not there. `engine_title` is that of an
    optional model, whose cause names no command: only the caller knows if it can be installed."""

    def __init__(self, name: str, reason: str | None = None, engine_title: str = "") -> None:
        self.name = name
        self.reason = reason
        if reason:
            cause = f"{name}: {reason}"
        elif engine_title:
            cause = f"{engine_title}'s model isn't installed"
        else:
            cause = f"{name} is not installed — run `groundly models install`"
        super().__init__(cause)


def _fetch_env() -> dict[str, str]:
    """Allow-listed environment for the fetch process: proxy and TLS certs, never tokens or home."""
    return {k: v for k in _FETCH_ENV_KEYS if (v := os.environ.get(k)) is not None}


def _tree_bytes(root: Path) -> int:
    if is_link(root) or not root.is_dir():
        return 0
    total = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(dirpath)
        dirnames[:] = [name for name in dirnames if not is_link(here / name)]
        for name in filenames:
            with contextlib.suppress(OSError):
                st = (here / name).lstat()
                if stat.S_ISREG(st.st_mode):
                    total += st.st_size
    return total


def _staged_bytes(root: Path, spec: ModelSpec) -> int:
    staging = staging_dir(root, spec)
    source = staging / "source"
    out = staging / "out"
    seen = 0
    for f in spec.files:
        for base in (source, out):
            p = base / f.dest
            with contextlib.suppress(OSError):
                st = p.lstat()
                if stat.S_ISREG(st.st_mode):
                    seen += st.st_size
                    break
    return min(seen, spec.total)


class ModelStore:
    """Owns Groundly's private model folder and coordinates concurrent per-model fetches."""

    def __init__(self, root: Path, specs: dict[str, ModelSpec], fetcher: list[str]) -> None:
        self._root = Path(root)
        self._specs = dict(specs)
        self._fetcher = list(fetcher)
        self._lock = threading.Lock()
        self._in_flight: dict[str, Future[Path]] = {}

    @property
    def root(self) -> Path:
        return self._root

    @property
    def specs(self) -> dict[str, ModelSpec]:
        return dict(self._specs)

    def _spec(self, name: str) -> ModelSpec:
        spec = self._specs.get(name)
        if spec is None:
            raise ValueError(f"unknown model {name!r}")
        return spec

    def _folder(self, name: str) -> Path:
        spec = self._spec(name)
        return self._root / spec.name / spec.folder

    def path(self, name: str) -> Path:
        """Return the installed folder for `name`, or raise ModelMissing."""
        folder = self._folder(name)
        try:
            check_model(self._root, name, folder.name)
        except OSError as exc:
            raise ModelMissing(name, str(exc)) from exc
        if not folder.is_dir():
            raise ModelMissing(name, engine_title=self._spec(name).engine_title)
        return folder

    def fetching(self) -> list[str]:
        """Return model names currently being fetched."""
        with self._lock:
            return list(self._in_flight)

    def listing(self, leave_out: Container[str] = ()) -> ModelList:
        """Return the state and byte counts of each catalog model not named in `leave_out`, plus
        total disk usage under root."""
        with self._lock:
            fetching = set(self._in_flight)
        models: list[ModelInfo] = []
        for spec in self._specs.values():
            if spec.name in leave_out:
                continue
            try:
                final = self.path(spec.name)
            except ModelMissing:
                final = None
            if final is not None:
                models.append(
                    ModelInfo(
                        name=spec.name,
                        revision=spec.revision,
                        state="installed",
                        size=_tree_bytes(final),
                        downloaded=spec.total,
                        total=spec.total,
                    )
                )
            elif spec.name in fetching:
                models.append(
                    ModelInfo(
                        name=spec.name,
                        revision=spec.revision,
                        state="downloading",
                        size=0,
                        downloaded=_staged_bytes(self._root, spec),
                        total=spec.total,
                    )
                )
            else:
                models.append(
                    ModelInfo(
                        name=spec.name,
                        revision=spec.revision,
                        state="optional" if spec.engine_title else "missing",
                        size=0,
                        downloaded=0,
                        total=spec.total,
                    )
                )
        return ModelList(models=models, disk=_tree_bytes(self._root))

    def uninstall(self) -> int:
        """Delete everything under `models/` and return bytes freed; refuses a symlinked root."""
        with self._lock:
            check_directory(self._root)
            if not self._root.exists():
                return 0
            if not self._root.is_dir():
                raise OSError(f"{self._root} is not a directory")
            freed = _tree_bytes(self._root)
            for entry in list(self._root.iterdir()):
                if not is_link(entry) and entry.is_dir():
                    # A published revision must disappear before its first file does.
                    retired = entry.rename(self._root / f".removing-{uuid4().hex}")
                    shutil.rmtree(retired)
                else:
                    entry.unlink()
            return freed

    def ensure(self, names: Iterable[str]) -> None:
        """Block until every model in `names` is installed; fetch missing ones concurrently."""
        unique = list(dict.fromkeys(names))
        for name in unique:
            self._spec(name)

        futures: list[Future[Path]] = []
        with self._lock:
            for name in unique:
                existing = self._in_flight.get(name)
                if existing is not None:
                    futures.append(existing)
                    continue
                folder = self._folder(name)
                try:
                    check_model(self._root, name, folder.name)
                except OSError as exc:
                    raise ModelFetchError(name, str(exc)) from exc
                if folder.is_dir():
                    continue
                fut: Future[Path] = Future()
                self._in_flight[name] = fut
                futures.append(fut)
                threading.Thread(
                    target=contextvars.copy_context().run,
                    args=(self._run_fetch, name, fut),
                    name=f"fetch-{name}",
                    daemon=True,
                ).start()

        if not futures:
            return
        done, _ = wait(futures, return_when=FIRST_EXCEPTION)
        for fut in done:
            fut.result()

    def _run_fetch(self, name: str, fut: Future[Path]) -> None:
        try:
            with traced("model fetch", model=name):
                path = self._fetch_one(name)
        except BaseException as exc:  # noqa: BLE001 - propagate every failure to waiting callers
            # Remove from _in_flight before waking waiters so retries never reuse a failed future.
            with self._lock:
                if self._in_flight.get(name) is fut:
                    del self._in_flight[name]
            fut.set_exception(exc)
        else:
            with self._lock:
                if self._in_flight.get(name) is fut:
                    del self._in_flight[name]
            fut.set_result(path)

    def _fetch_one(self, name: str) -> Path:
        folder = self._folder(name)
        try:
            proc = subprocess.Popen(
                [*self._fetcher, name, str(self._root)],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                env=_fetch_env(),
            )
        except OSError as exc:
            raise ModelFetchError(name, str(exc)) from exc

        try:
            assert proc.stderr is not None
            # Keep stdin open until exit so exit_at_eof only fires if this process dies.
            stderr_bytes = proc.stderr.read()
            rc = proc.wait()
        finally:
            if proc.stdin is not None:
                with contextlib.suppress(OSError):
                    proc.stdin.close()
            if proc.stderr is not None:
                with contextlib.suppress(OSError):
                    proc.stderr.close()

        if rc < 0:
            try:
                sig_name = signal.Signals(-rc).name
            except ValueError:
                sig_name = f"signal {-rc}"
            raise ModelFetchError(name, f"the download process ended ({sig_name})")
        if rc > 0:
            lines = [
                ln.strip()
                for ln in stderr_bytes.decode("utf-8", errors="replace").splitlines()
                if ln.strip()
            ]
            reason = lines[-1] if lines else f"exit code {rc}"
            raise ModelFetchError(name, reason)
        if not folder.is_dir():
            raise ModelFetchError(name, "the model folder was not created")
        return folder


def default_store(home: Path) -> ModelStore:
    """Build the ModelStore for `home`, selecting MLX or torch once."""
    use_mlx = mlx_available()
    specs = catalog(mlx=use_mlx)
    stub = os.environ.get("GROUNDLY_RAG_FETCHER")
    fetcher = (
        [sys.executable, stub]
        if stub
        else [
            sys.executable,
            "-P",
            "-m",
            "groundly_rag.models.fetch",
            "--engine",
            "mlx" if use_mlx else "torch",
        ]
    )
    return ModelStore(root=home / "models", specs=specs, fetcher=fetcher)
