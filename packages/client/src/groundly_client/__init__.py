"""Typed Python client for Core's HTTP API, found through start.json."""

import os
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import NamedTuple, TypeVar
from uuid import uuid4

import httpx
from groundly_contracts.api import (
    BackupBody,
    BackupReply,
    CacheClearBody,
    CacheClearResult,
    CacheListing,
    Empty,
    ExportInfo,
    ImportBody,
    ImportInfo,
    ImportInfoBody,
    IndexBody,
    IndexInfo,
    IndexList,
    JobDetail,
    JobInfo,
    JobList,
    ModelList,
    PageResult,
    Removed,
    RestoreBody,
    RestoreChoice,
    RestoreInfo,
    RestoreInfoBody,
    RestoreReply,
    SearchResult,
    Status,
    SubjectInfo,
    SubjectList,
    SubjectOutline,
    SubjectTree,
    TitleBody,
    Uninstalled,
    Unloaded,
)
from groundly_contracts.runtime import NOT_RUNNING, read_start
from pydantic import BaseModel, ValidationError

__all__ = ["Client", "GroundlyError", "NotRunning"]

M = TypeVar("M", bound=BaseModel)

# First search may download, convert, and load the reranker or embedder.
SEARCH_TIMEOUT = 600


class ExportCounts(NamedTuple):
    """The citations a bundle carries as changed, and those of files its index failed to read."""

    marked: int
    unread: int


class GroundlyError(Exception):
    """A failure the server named; the message is its `detail`."""


class NotRunning(GroundlyError):
    def __init__(self) -> None:
        super().__init__(NOT_RUNNING)


def _refusal(r: httpx.Response) -> GroundlyError:
    try:
        detail = r.json()["detail"]
    except (ValueError, KeyError, TypeError):
        detail = f"Groundly answered HTTP {r.status_code}"
    return GroundlyError(str(detail))


class Client:
    def __init__(
        self, base_url: str | None = None, transport: httpx.BaseTransport | None = None
    ) -> None:
        if base_url is None:
            info = read_start()
            base_url = info.url if info is not None else None
        self.base_url = base_url
        # Core is on loopback: a proxy from the environment must never see its traffic.
        self._http = (
            httpx.Client(base_url=base_url, transport=transport, trust_env=False)
            if base_url is not None
            else None
        )

    def _call(
        self,
        model: type[M],
        method: str,
        path: str,
        *,
        json: dict | None = None,
        params: dict | None = None,
        timeout: float | None = 60,
    ) -> M:
        if self._http is None:
            raise NotRunning()
        try:
            r = self._http.request(method, path, json=json, params=params, timeout=timeout)
        except httpx.TimeoutException as exc:
            # Running but slow (a model loading, say): never "isn't running".
            raise GroundlyError(f"Groundly did not answer within {timeout} s") from exc
        except httpx.TransportError as exc:
            raise NotRunning() from exc
        if r.status_code not in (200, 202):
            raise _refusal(r)
        return model.model_validate_json(r.content)

    def index(
        self,
        subject: str,
        path: Path | None = None,
        name: str | None = None,
        copy: bool = False,
        index: str | None = None,
    ) -> JobInfo:
        """Queue indexing of `path` (linked first if new, or copied into the subject with
        `copy`), or of every source when it is None, into `index` or the subject's own."""
        folder = str(path.resolve()) if path is not None else None
        body = IndexBody(path=folder, name=name, as_copy=copy, index=index).model_dump(
            by_alias=True
        )
        # Naming an index makes Core ask RAG for its presets first: starting it may take 60 s,
        # and so may the answer.
        timeout = 180 if index is not None else 60
        route = f"/api/subjects/{subject}/index"
        return self._call(JobInfo, "POST", route, json=body, timeout=timeout)

    def jobs(self, backups: bool = False) -> JobList:
        params = {"backups": "true"} if backups else None
        return self._call(JobList, "GET", "/api/jobs", params=params)

    # The three below wait as long as it takes: Core reads many courses and a slow drive, and
    # queues jobs whether or not the reply is still awaited.
    def back_up(self, folder: Path, confirmed: dict[str, str] | None = None) -> BackupReply:
        body = BackupBody(folder=str(folder.resolve()), confirmed=confirmed or {}).model_dump()
        return self._call(BackupReply, "POST", "/api/backup", json=body, timeout=None)

    def restore_info(self, folder: Path) -> RestoreInfo:
        body = RestoreInfoBody(folder=str(folder.resolve())).model_dump()
        return self._call(RestoreInfo, "POST", "/api/restore/info", json=body, timeout=None)

    def restore(self, folder: Path, courses: list[RestoreChoice]) -> RestoreReply:
        try:
            body = RestoreBody(folder=str(folder.resolve()), courses=courses).model_dump()
        except ValidationError as exc:
            raise GroundlyError("choose at least one course, each once") from exc
        return self._call(RestoreReply, "POST", "/api/restore", json=body, timeout=None)

    def job(self, job_id: int) -> JobDetail:
        return self._call(JobDetail, "GET", f"/api/jobs/{job_id}")

    def cancel_job(self, job_id: int) -> JobInfo:
        return self._call(JobInfo, "POST", f"/api/jobs/{job_id}/cancel", json=Empty().model_dump())

    def retry_job(self, job_id: int) -> JobInfo:
        return self._call(JobInfo, "POST", f"/api/jobs/{job_id}/retry", json=Empty().model_dump())

    def search(
        self,
        subject: str,
        query: str,
        k: int = 8,
        *,
        explain: bool = False,
        rerank: bool = True,
        profile: str | None = None,
    ) -> SearchResult:
        params: dict[str, object] = {"q": query, "k": k}
        if explain:
            params["explain"] = "true"
        if not rerank:
            params["rerank"] = "false"
        if profile is not None:
            params["profile"] = profile
        return self._call(
            SearchResult,
            "GET",
            f"/api/subjects/{subject}/search",
            params=params,
            timeout=SEARCH_TIMEOUT,
        )

    def page(self, uri: str) -> PageResult:
        return self._call(PageResult, "GET", "/api/page", params={"uri": uri})

    def status(self) -> Status:
        return self._call(Status, "GET", "/api/status")

    def models(self) -> ModelList:
        return self._call(ModelList, "GET", "/api/models")

    def install_models(self, name: str | None = None) -> ModelList:
        # Core alone judges a name, so one it can't read is refused there in words.
        body = {} if name is None else {"name": name}
        return self._call(ModelList, "POST", "/api/models/install", json=body, timeout=None)

    def uninstall_models(self) -> Uninstalled:
        return self._call(Uninstalled, "POST", "/api/models/uninstall", json=Empty().model_dump())

    def unload_models(self) -> Unloaded:
        return self._call(Unloaded, "POST", "/api/models/unload", json=Empty().model_dump())

    def subjects(self) -> SubjectList:
        return self._call(SubjectList, "GET", "/api/subjects")

    def indexes(self, subject: str) -> IndexList:
        return self._call(IndexList, "GET", f"/api/subjects/{subject}/indexes")

    def use_index(self, subject: str, index: str) -> IndexInfo:
        return self._call(
            IndexInfo,
            "POST",
            f"/api/subjects/{subject}/indexes/{index}/use",
            json=Empty().model_dump(),
            timeout=None,
        )

    def delete_index(self, subject: str, index: str) -> IndexList:
        return self._call(
            IndexList,
            "POST",
            f"/api/subjects/{subject}/indexes/{index}/delete",
            json=Empty().model_dump(),
            timeout=180,
        )

    def title(self, subject: str, title: str) -> SubjectInfo:
        try:
            body = TitleBody(title=title).model_dump()
        except ValidationError as exc:
            cause = "empty" if not title.strip() else "over 200 characters"
            raise GroundlyError(f"the title is {cause} — give 1 to 200 characters") from exc
        return self._call(SubjectInfo, "POST", f"/api/subjects/{subject}/title", json=body)

    def remove(self, subject: str) -> Removed:
        body = Empty().model_dump()
        return self._call(Removed, "POST", f"/api/subjects/{subject}/remove", json=body)

    def export_info(self, subject: str, parts: str | None = None) -> ExportInfo:
        params = None if parts is None else {"parts": parts}
        path = f"/api/subjects/{subject}/export/info"
        return self._call(ExportInfo, "GET", path, params=params, timeout=None)

    def export(
        self,
        subject: str,
        to: Path,
        parts: str | None = None,
        replace: bool = False,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> ExportCounts:
        """Write the subject's bundle to `to`, which gets it only once it is complete. Without
        `replace`, whatever is at `to` by then is left alone. `on_progress` takes the bytes
        received and in all, once Core has prepared the bundle."""
        if self._http is None:
            raise NotRunning()
        params = None if parts is None else {"parts": parts}
        path = f"/api/subjects/{subject}/export"
        temporary = to.parent / f".groundly-{uuid4().hex}.part"
        try:
            with self._http.stream("GET", path, params=params, timeout=None) as r:
                if r.status_code != 200:
                    r.read()
                    raise _refusal(r)
                total, received = int(r.headers.get("content-length", 0)), 0
                counts = ExportCounts(
                    int(r.headers.get("x-groundly-marked", 0)),
                    int(r.headers.get("x-groundly-unread", 0)),
                )
                try:
                    with temporary.open("xb") as out:
                        for chunk in r.iter_bytes():
                            out.write(chunk)
                            received += len(chunk)
                            if on_progress is not None and total:
                                on_progress(received, total)
                except httpx.TransportError as exc:
                    raise GroundlyError("the export was cut off — try again") from exc
            if replace:
                os.replace(temporary, to)
            elif os.name == "nt":
                os.rename(temporary, to)  # refuses a name that is taken
            else:
                # Creating the file takes a free name on every file system. exFAT and FAT32
                # have neither hard links nor an exclusive rename.
                to.open("xb").close()
                os.replace(temporary, to)
            return counts
        except httpx.TransportError as exc:
            raise NotRunning() from exc
        except FileExistsError as exc:
            raise GroundlyError(
                f"{to} appeared while the bundle was written, and was left alone — "
                "export again, or choose another place with --to"
            ) from exc
        except OSError as exc:
            raise GroundlyError(f"could not write {to}: {exc.strerror}") from exc
        finally:
            with suppress(OSError):
                temporary.unlink()

    def import_info(self, path: Path, name: str | None = None) -> ImportInfo:
        """What the bundle at `path` holds, as Core reads it; nothing is uploaded."""
        body = ImportInfoBody(path=str(path.resolve()), name=name).model_dump()
        return self._call(ImportInfo, "POST", "/api/import/info", json=body)

    def import_bundle(self, path: Path, name: str | None = None, replace: bool = False) -> JobInfo:
        """Queue the import of the bundle at `path` as `name`, or as its own subject."""
        body = ImportBody(path=str(path.resolve()), name=name, replace=replace).model_dump()
        return self._call(JobInfo, "POST", "/api/import", json=body)

    def outline(self, subject: str) -> SubjectOutline:
        return self._call(SubjectOutline, "GET", f"/api/subjects/{subject}/outline")

    def tree(self, subject: str) -> SubjectTree:
        return self._call(SubjectTree, "GET", f"/api/subjects/{subject}/tree")

    def cache(self, subject: str | None = None) -> CacheListing:
        params = {"subject": subject} if subject is not None else None
        return self._call(CacheListing, "GET", "/api/cache", params=params)

    def clear_cache(
        self, *, subject: str | None = None, all_subjects: bool = False
    ) -> CacheClearResult:
        try:
            body = CacheClearBody(subject=subject, all_subjects=all_subjects).model_dump()
        except ValidationError as exc:
            raise GroundlyError("pass either a subject or all_subjects=True, never both") from exc
        return self._call(CacheClearResult, "POST", "/api/cache/clear", json=body)
